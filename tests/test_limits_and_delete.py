from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlmodel import Session, select

from app.db_models import AnalysisJob, AuditEvent, UsageEvent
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
            UsageEvent(
                user_id=1,
                job_id=1001,
                source_type="text",
                created_at=datetime(2026, 7, 14, 14, 59, tzinfo=timezone.utc),
            )
        )
        session.add(
            UsageEvent(
                user_id=1,
                job_id=1002,
                source_type="image",
                created_at=datetime(2026, 7, 14, 15, 1, tzinfo=timezone.utc),
            )
        )
        session.commit()
        assert count_jobs_today(session, 1, "Asia/Seoul") == 1


def test_delete_does_not_restore_daily_quota_or_reuse_job_id(
    user_client,
    samples,
    test_engine,
    monkeypatch,
):
    monkeypatch.setattr(settings, "job_daily_limit", 2)
    first = user_client.post(
        "/jobs",
        data={"raw_text": samples[0]["raw_text"]},
        follow_redirects=False,
    )
    assert first.status_code == 303
    first_job_id = int(first.headers["location"].rsplit("/", 1)[-1])

    assert user_client.post(f"/jobs/{first_job_id}/delete", follow_redirects=False).status_code == 303

    second = user_client.post(
        "/jobs",
        data={"raw_text": samples[0]["raw_text"]},
        follow_redirects=False,
    )
    assert second.status_code == 303
    second_job_id = int(second.headers["location"].rsplit("/", 1)[-1])
    assert second_job_id > first_job_id

    limited = user_client.post("/jobs", data={"raw_text": samples[0]["raw_text"]})
    assert limited.status_code == 400
    with Session(test_engine) as session:
        events = list(session.exec(select(UsageEvent).order_by(UsageEvent.id)).all())
        assert [event.job_id for event in events] == [first_job_id, second_job_id]
        assert count_jobs_today(session, 1, "Asia/Seoul") == 2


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
    original_storage = app.state.storage
    with Session(test_engine) as session:
        source_key = session.get(AnalysisJob, job_id).source_object_key
    source_path = original_storage.root / source_key
    assert source_path.exists()

    class FailingDeleteStorage(LocalStorage):
        def delete(self, key: str) -> None:
            raise OSError("delete unavailable")

    app.state.storage = FailingDeleteStorage(original_storage.root)
    response = user_client.post(f"/jobs/{job_id}/delete")
    assert response.status_code == 503
    assert "분석 기록을 보존했습니다" in response.text
    with Session(test_engine) as session:
        job = session.get(AnalysisJob, job_id)
        assert job.status == "deleting"
        assert job.deletion_started_at is not None
        assert session.exec(
            select(AuditEvent).where(
                AuditEvent.action == "job.deletion_started",
                AuditEvent.subject_id == job_id,
            )
        ).one()

    detail = user_client.get(f"/jobs/{job_id}")
    assert detail.status_code == 200
    assert "삭제 마무리 필요" in detail.text
    app.state.storage = original_storage
    retried = user_client.post(f"/jobs/{job_id}/delete", follow_redirects=False)
    assert retried.status_code == 303
    assert not source_path.exists()
    with Session(test_engine) as session:
        assert session.get(AnalysisJob, job_id) is None
        assert session.exec(
            select(AuditEvent).where(
                AuditEvent.action == "job.deleted",
                AuditEvent.subject_id == job_id,
            )
        ).one()


def test_dashboard_get_does_not_mutate_stale_processing_jobs(user_client, test_engine):
    with Session(test_engine) as session:
        user_id = session.exec(select(AnalysisJob.user_id)).first()
        if user_id is None:
            from app.db_models import User

            user_id = session.exec(select(User.id).where(User.email == "user@example.com")).one()
        old = AnalysisJob(
            user_id=int(user_id),
            status="processing",
            raw_text="old",
            processing_started_at=datetime.now(timezone.utc) - timedelta(minutes=30),
        )
        recent = AnalysisJob(
            user_id=int(user_id),
            status="processing",
            raw_text="recent",
            processing_started_at=datetime.now(timezone.utc) - timedelta(minutes=1),
        )
        session.add(old)
        session.add(recent)
        session.commit()
        old_id, recent_id = int(old.id), int(recent.id)

    response = user_client.get("/dashboard")
    assert response.status_code == 200
    with Session(test_engine) as session:
        old = session.get(AnalysisJob, old_id)
        recent = session.get(AnalysisJob, recent_id)
        assert old.status == "processing"
        assert old.error_code is None
        assert recent.status == "processing"


def test_processing_job_cannot_be_deleted_while_producer_is_active(
    user_client,
    test_engine,
):
    from app.db_models import User

    with Session(test_engine) as session:
        user_id = session.exec(select(User.id).where(User.email == "user@example.com")).one()
        job = AnalysisJob(
            user_id=int(user_id),
            status="processing",
            raw_text="in flight",
            processing_started_at=datetime.now(timezone.utc),
        )
        session.add(job)
        session.commit()
        job_id = int(job.id)

    response = user_client.post(f"/jobs/{job_id}/delete", follow_redirects=False)
    assert response.status_code == 409
    with Session(test_engine) as session:
        assert session.get(AnalysisJob, job_id).status == "processing"


def test_delete_cleans_deterministic_excel_key_even_if_db_key_was_not_committed(
    user_client,
    samples,
    test_engine,
):
    created = user_client.post(
        "/jobs",
        data={"raw_text": samples[0]["raw_text"]},
        follow_redirects=False,
    )
    job_id = int(created.headers["location"].rsplit("/", 1)[-1])
    with Session(test_engine) as session:
        job = session.get(AnalysisJob, job_id)
        assert job.excel_object_key is None
        excel_key = f"users/{job.user_id}/jobs/{job_id}/voucher.xlsx"
    app.state.storage.save(excel_key, b"orphan candidate")

    response = user_client.post(f"/jobs/{job_id}/delete", follow_redirects=False)
    assert response.status_code == 303
    assert not (app.state.storage.root / excel_key).exists()
