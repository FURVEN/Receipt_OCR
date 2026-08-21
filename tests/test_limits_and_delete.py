from pathlib import Path

from sqlmodel import Session, select

from app.db_models import AnalysisJob
from app.main import app, settings


def test_daily_limit_rejects_third_job(user_client, samples, monkeypatch):
    monkeypatch.setattr(settings, "job_daily_limit", 2)
    for _ in range(2):
        assert user_client.post("/jobs", data={"raw_text": samples[0]["raw_text"]}, follow_redirects=False).status_code == 303
    response = user_client.post("/jobs", data={"raw_text": samples[0]["raw_text"]})
    assert response.status_code == 400
    assert "일일 분석 한도(2건)" in response.text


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
