from pathlib import Path

from sqlmodel import Session, select

from app.db_models import AnalysisJob


def test_create_text_job_redirects_to_detail(user_client, samples):
    response = user_client.post("/jobs", data={"raw_text": samples[0]["raw_text"]}, follow_redirects=False)
    assert response.status_code == 303
    detail = user_client.get(response.headers["location"])
    assert detail.status_code == 200
    assert "복리후생비" in detail.text


def test_upload_txt_creates_job(user_client, samples, test_engine):
    response = user_client.post(
        "/jobs",
        data={"raw_text": ""},
        files={"file": ("receipt.txt", samples[0]["raw_text"].encode("utf-8"), "text/plain")},
        follow_redirects=False,
    )
    assert response.status_code == 303
    with Session(test_engine) as session:
        job = session.exec(select(AnalysisJob)).one()
        assert job.source_type == "file"
        assert job.original_filename == "receipt.txt"


def test_upload_png_rejected(user_client):
    response = user_client.post("/jobs", files={"file": ("receipt.png", b"image", "image/png")})
    assert response.status_code == 400
    assert "txt 파일만" in response.text


def test_empty_job_rejected(user_client):
    response = user_client.post("/jobs", data={"raw_text": "   "})
    assert response.status_code == 400
    assert "분석할 텍스트" in response.text


def test_garbage_text_is_completed(user_client, test_engine):
    response = user_client.post("/jobs", data={"raw_text": "asdf qwer !!!! 1234"}, follow_redirects=False)
    assert response.status_code == 303
    with Session(test_engine) as session:
        job = session.exec(select(AnalysisJob)).one()
        assert job.status == "completed"
        assert "미분류" in job.result_json


def test_no_amount_text_no_crash(user_client):
    raw_text = "[영수증]\n어딘가 가게\n거래일자: 2026-07-01\n품목: 뭔가"
    response = user_client.post("/jobs", data={"raw_text": raw_text}, follow_redirects=False)
    detail = user_client.get(response.headers["location"])
    assert detail.status_code == 200
    assert "unverifiable" in detail.text


def test_no_date_text_no_crash(user_client):
    raw_text = "[영수증]\n가게\n공급가액: 1,000\n부가세: 100\n합계금액: 1,100"
    response = user_client.post("/jobs", data={"raw_text": raw_text}, follow_redirects=False)
    assert user_client.get(response.headers["location"]).status_code == 200


def test_dashboard_shows_only_owner_jobs(user_client, test_engine, samples):
    user_client.post("/jobs", data={"raw_text": samples[0]["raw_text"]})
    with Session(test_engine) as session:
        other_id = session.exec(select(AnalysisJob.user_id)).first()
        session.add(AnalysisJob(user_id=int(other_id) + 100, raw_text="secret-vendor", result_json="{}"))
        session.commit()
    dashboard = user_client.get("/dashboard")
    assert "스타벅스 강남점" in dashboard.text
    assert "secret-vendor" not in dashboard.text


def test_excel_download_and_cache(user_client, samples, test_engine):
    created = user_client.post("/jobs", data={"raw_text": samples[0]["raw_text"]}, follow_redirects=False)
    job_id = int(created.headers["location"].rsplit("/", 1)[-1])
    first = user_client.get(f"/jobs/{job_id}/excel")
    assert first.status_code == 200
    assert "spreadsheetml" in first.headers["content-type"]
    assert f"voucher_result_{job_id}.xlsx" in first.headers["content-disposition"]
    with Session(test_engine) as session:
        key = session.get(AnalysisJob, job_id).excel_object_key
        assert key == f"users/1/jobs/{job_id}/voucher.xlsx"
    second = user_client.get(f"/jobs/{job_id}/excel")
    assert second.content == first.content
