from datetime import datetime, timezone
from pathlib import Path

from sqlmodel import Session, select

from app.db_models import AnalysisJob
from app.main import app, get_document_extractor_backend, settings
from app.models import ExtractedDocument
from app.services.document_extractor import ExtractionRequest
from app.services import job_service
from app.services.job_service import count_jobs_today
from app.storage import LocalStorage


def test_daily_limit_rejects_third_job(user_client, samples, monkeypatch):
    monkeypatch.setattr(settings, "job_daily_limit", 2)
    for _ in range(2):
        assert user_client.post("/jobs", data={"raw_text": samples[0]["raw_text"]}, follow_redirects=False).status_code == 303
    response = user_client.post("/jobs", data={"raw_text": samples[0]["raw_text"]})
    assert response.status_code == 400
    assert "일일 분석 한도(2건)" in response.text


def test_daily_usage_resets_at_korean_midnight(user_client, test_engine, monkeypatch):
    fixed_now = datetime(2026, 7, 14, 15, 30, tzinfo=timezone.utc)

    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed_now.astimezone(tz) if tz else fixed_now.replace(tzinfo=None)

    monkeypatch.setattr(job_service, "datetime", FixedDateTime)
    with Session(test_engine) as session:
        session.add(
            AnalysisJob(
                user_id=1,
                raw_text="before",
                result_json="{}",
                created_at=datetime(2026, 7, 14, 14, 59, tzinfo=timezone.utc),
            )
        )
        session.add(
            AnalysisJob(
                user_id=1,
                raw_text="after",
                result_json="{}",
                created_at=datetime(2026, 7, 14, 15, 1, tzinfo=timezone.utc),
            )
        )
        session.commit()
        assert count_jobs_today(session, 1, "Asia/Seoul") == 1


def test_delete_removes_database_and_storage(user_client, samples, test_engine):
    created = user_client.post(
        "/jobs",
        files={"file": ("receipt.txt", samples[0]["raw_text"].encode("utf-8"), "text/plain")},
        follow_redirects=False,
    )
    job_id = int(created.headers["location"].rsplit("/", 1)[-1])
    user_client.get(f"/jobs/{job_id}/excel")
    storage_root = app.state.storage.root
    source = storage_root / f"users/1/jobs/{job_id}/source.txt"
    excel = storage_root / f"users/1/jobs/{job_id}/voucher.xlsx"
    assert source.exists() and excel.exists()
    response = user_client.post(f"/jobs/{job_id}/delete", follow_redirects=False)
    assert response.status_code == 303
    assert not source.exists() and not excel.exists()
    with Session(test_engine) as session:
        assert session.get(AnalysisJob, job_id) is None
    assert user_client.get(f"/jobs/{job_id}").status_code == 404


def test_storage_save_failure_stops_provider_and_keeps_failed_job(
    user_client, test_engine, tmp_path
):
    class FailingStorage(LocalStorage):
        def save(self, key: str, data: bytes) -> None:
            raise OSError("storage unavailable")

    class CountingExtractor:
        calls = 0

        def extract(self, request: ExtractionRequest) -> ExtractedDocument:
            self.calls += 1
            raise AssertionError("provider must not run before source storage succeeds")

    extractor = CountingExtractor()
    app.state.storage = FailingStorage(tmp_path / "failed-storage")
    app.dependency_overrides[get_document_extractor_backend] = lambda: extractor
    response = user_client.post(
        "/jobs",
        files={"file": ("receipt.png", b"\x89PNG\r\n\x1a\nimage", "image/png")},
    )
    assert response.status_code == 503
    assert extractor.calls == 0
    with Session(test_engine) as session:
        job = session.exec(select(AnalysisJob)).one()
        assert job.status == "failed"
        assert job.error_code == "STORAGE_SAVE_FAILED"


def test_storage_delete_failure_preserves_database_record(
    user_client, samples, test_engine, tmp_path
):
    created = user_client.post(
        "/jobs",
        files={"file": ("receipt.txt", samples[0]["raw_text"].encode("utf-8"), "text/plain")},
        follow_redirects=False,
    )
    job_id = int(created.headers["location"].rsplit("/", 1)[-1])

    class FailingDeleteStorage(LocalStorage):
        def delete(self, key: str) -> None:
            raise OSError("delete unavailable")

    app.state.storage = FailingDeleteStorage(tmp_path / "storage")
    response = user_client.post(f"/jobs/{job_id}/delete")
    assert response.status_code == 503
    assert "분석 기록을 보존했습니다" in response.text
    with Session(test_engine) as session:
        assert session.get(AnalysisJob, job_id) is not None
