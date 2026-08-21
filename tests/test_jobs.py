import hashlib
from pathlib import Path

from sqlmodel import Session, select

from app.db_models import AnalysisJob, ApprovalRequest, VoucherRevision
from app.main import app, get_document_extractor_backend, settings
from app.models import ApprovalSnapshot, ExtractedDocument
from app.services.document_extractor import (
    ExtractionRequest,
    ExtractionUnavailableError,
    FallbackLlmProvider,
    MockLlmProvider,
    ProviderDocumentExtractor,
    UnavailableOcrProvider,
)
from tests.conftest import create_user


def test_create_text_job_redirects_to_detail(user_client, samples):
    response = user_client.post("/jobs", data={"raw_text": samples[0]["raw_text"]}, follow_redirects=False)
    assert response.status_code == 303
    detail = user_client.get(response.headers["location"])
    assert detail.status_code == 200
    assert "복리후생비" in detail.text


def test_processing_job_exists_before_extractor_runs(user_client, samples, test_engine):
    class InspectingExtractor:
        def extract(self, request: ExtractionRequest) -> ExtractedDocument:
            with Session(test_engine) as session:
                job = session.exec(select(AnalysisJob)).one()
                assert job.status == "processing"
                assert job.result_json == ""
            return ExtractedDocument(
                document_type="receipt",
                transaction_date="2026-07-14",
                vendor_name="예약 확인 상점",
                item_name="테스트",
                supply_amount=1000,
                vat_amount=100,
                total_amount=1100,
                payment_method="카드",
                confidence_score=0.9,
                missing_fields=[],
                raw_text=request.raw_text or "",
            )

    app.dependency_overrides[get_document_extractor_backend] = lambda: InspectingExtractor()
    response = user_client.post(
        "/jobs",
        data={"raw_text": samples[0]["raw_text"]},
        follow_redirects=False,
    )
    assert response.status_code == 303
    with Session(test_engine) as session:
        job = session.exec(select(AnalysisJob)).one()
        assert job.status == "completed"
        assert job.processing_ms is not None


def test_fallback_provenance_is_persisted_and_visible(user_client, samples, test_engine):
    class UnavailableLlm:
        def structure(self, raw_text: str) -> ExtractedDocument:
            raise ExtractionUnavailableError("temporary provider error")

    extractor = ProviderDocumentExtractor(
        UnavailableOcrProvider(),
        FallbackLlmProvider(UnavailableLlm(), MockLlmProvider(), primary_name="primary-test"),
    )
    app.dependency_overrides[get_document_extractor_backend] = lambda: extractor
    response = user_client.post(
        "/jobs",
        data={"raw_text": samples[0]["raw_text"]},
        follow_redirects=False,
    )
    detail = user_client.get(response.headers["location"])
    assert "규칙 기반 대체 결과" in detail.text
    with Session(test_engine) as session:
        job = session.exec(select(AnalysisJob)).one()
        assert job.fallback_used is True
        assert job.llm_provider == "mock"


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


def test_owner_can_download_private_source(user_client, samples):
    created = user_client.post(
        "/jobs",
        files={"file": ("receipt.txt", samples[0]["raw_text"].encode("utf-8"), "text/plain")},
        follow_redirects=False,
    )
    job_id = int(created.headers["location"].rsplit("/", 1)[-1])
    response = user_client.get(f"/jobs/{job_id}/source")
    assert response.status_code == 200
    assert response.content == samples[0]["raw_text"].encode("utf-8")
    assert f"source_{job_id}.txt" in response.headers["content-disposition"]


def test_cp949_source_integrity_survives_download_and_approval(
    user_client,
    samples,
    test_engine,
):
    source_bytes = samples[0]["raw_text"].encode("cp949")
    created = user_client.post(
        "/jobs",
        files={"file": ("receipt-cp949.txt", source_bytes, "text/plain")},
        follow_redirects=False,
    )
    assert created.status_code == 303
    job_id = int(created.headers["location"].rsplit("/", 1)[-1])

    downloaded = user_client.get(f"/jobs/{job_id}/source")
    assert downloaded.status_code == 200
    assert downloaded.content == source_bytes
    requested = user_client.post(f"/jobs/{job_id}/approval-request")
    assert requested.status_code == 200

    with Session(test_engine) as session:
        job = session.get(AnalysisJob, job_id)
        revision = session.exec(
            select(VoucherRevision).where(VoucherRevision.job_id == job_id)
        ).one()
        snapshot = ApprovalSnapshot.model_validate_json(revision.payload_json)
        expected_digest = hashlib.sha256(source_bytes).hexdigest()
        assert job.source_digest == expected_digest
        assert snapshot.source_digest == expected_digest
        assert snapshot.source_digest_kind == "original_binary"


def test_upload_png_creates_completed_job_with_extractor(user_client, test_engine):
    class StubExtractor:
        def extract(self, request: ExtractionRequest) -> ExtractedDocument:
            assert request.media_type == "image/png"
            assert request.file_data == b"\x89PNG\r\n\x1a\nimage"
            return ExtractedDocument(
                document_type="receipt",
                transaction_date="2026-07-14",
                vendor_name="이미지 상점",
                item_name="테스트",
                supply_amount=1000,
                vat_amount=100,
                total_amount=1100,
                payment_method="카드",
                confidence_score=0.9,
                missing_fields=[],
                raw_text="이미지 상점\n합계금액: 1,100",
            )

    app.dependency_overrides[get_document_extractor_backend] = lambda: StubExtractor()
    image_bytes = b"\x89PNG\r\n\x1a\nimage"
    response = user_client.post("/jobs", files={"file": ("receipt.png", image_bytes, "image/png")})
    assert response.status_code == 200
    with Session(test_engine) as session:
        job = session.exec(select(AnalysisJob)).one()
        assert job.status == "completed"
        assert job.source_type == "image"
        assert job.source_object_key == f"users/1/jobs/{job.id}/source.png"
        assert job.raw_text.startswith("이미지 상점")
        assert job.source_digest == hashlib.sha256(image_bytes).hexdigest()
        assert app.state.storage.load(job.source_object_key) == image_bytes


def test_upload_unsupported_extension_rejected(user_client):
    response = user_client.post("/jobs", files={"file": ("receipt.exe", b"data", "application/octet-stream")})
    assert response.status_code == 400
    assert "PDF 파일만" in response.text


def test_upload_rejects_excessive_filename(user_client, monkeypatch):
    monkeypatch.setattr(settings, "max_filename_chars", 12)
    response = user_client.post(
        "/jobs",
        files={"file": ("very-long-receipt-name.txt", b"receipt", "text/plain")},
    )
    assert response.status_code == 400
    assert "파일 이름이 너무 깁니다" in response.text


def test_upload_rejects_mismatched_file_signature(user_client, test_engine):
    response = user_client.post("/jobs", files={"file": ("receipt.png", b"not-a-png", "image/png")})
    assert response.status_code == 400
    assert "확장자와 일치하지 않습니다" in response.text
    with Session(test_engine) as session:
        assert session.exec(select(AnalysisJob)).first() is None


def test_upload_pdf_creates_failed_job_in_default_mock_mode(user_client, test_engine):
    response = user_client.post(
        "/jobs",
        files={"file": ("invoice.pdf", b"%PDF-test", "application/pdf")},
        follow_redirects=False,
    )
    assert response.status_code == 303
    with Session(test_engine) as session:
        job = session.exec(select(AnalysisJob)).one()
        assert job.status == "failed"
        assert job.source_type == "pdf"
        assert job.error_message == "문서에서 회계 정보를 추출하지 못했습니다"
        assert job.source_object_key == f"users/1/jobs/{job.id}/source.pdf"
        assert app.state.storage.load(job.source_object_key) == b"%PDF-test"
        source_path = app.state.storage.root / job.source_object_key
        job_id = int(job.id)
    assert user_client.post(f"/jobs/{job_id}/delete", follow_redirects=False).status_code == 303
    assert not source_path.exists()


def test_upload_document_size_limit(user_client, test_engine, monkeypatch):
    monkeypatch.setattr(settings, "max_document_bytes", 4)
    response = user_client.post("/jobs", files={"file": ("receipt.png", b"12345", "image/png")})
    assert response.status_code == 400
    assert "파일 크기 제한" in response.text
    with Session(test_engine) as session:
        assert session.exec(select(AnalysisJob)).first() is None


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
    other = create_user(test_engine, "dashboard-other@example.com")
    with Session(test_engine) as session:
        session.add(AnalysisJob(user_id=int(other.id), raw_text="secret-vendor", result_json="{}"))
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


def test_approver_cannot_delete_requesters_job(
    user_client,
    samples,
    test_engine,
):
    created = user_client.post(
        "/jobs",
        files={"file": ("receipt.txt", samples[0]["raw_text"].encode("utf-8"), "text/plain")},
        follow_redirects=False,
    )
    job_id = int(created.headers["location"].rsplit("/", 1)[-1])
    requested = user_client.post(
        f"/jobs/{job_id}/approval-request",
        follow_redirects=False,
    )
    assert requested.status_code == 303

    with Session(test_engine) as session:
        job = session.get(AnalysisJob, job_id)
        source_path = app.state.storage.root / job.source_object_key
        assert source_path.exists()

    create_user(test_engine, "reviewer-delete@example.com", is_approver=True)
    user_client.post("/logout")
    user_client.post(
        "/login",
        data={"email": "reviewer-delete@example.com", "password": "password123"},
    )
    response = user_client.post(f"/jobs/{job_id}/delete", follow_redirects=False)

    assert response.status_code == 404
    assert source_path.exists()
    with Session(test_engine) as session:
        assert session.get(AnalysisJob, job_id) is not None
        revision = session.exec(
            select(VoucherRevision).where(VoucherRevision.job_id == job_id)
        ).one()
        assert session.exec(
            select(ApprovalRequest).where(ApprovalRequest.revision_id == revision.id)
        ).one()


def test_owner_cannot_delete_job_after_approval_request(
    user_client,
    samples,
    test_engine,
):
    created = user_client.post(
        "/jobs",
        files={"file": ("receipt.txt", samples[0]["raw_text"].encode("utf-8"), "text/plain")},
        follow_redirects=False,
    )
    job_id = int(created.headers["location"].rsplit("/", 1)[-1])
    assert user_client.get(f"/jobs/{job_id}/excel").status_code == 200
    requested = user_client.post(
        f"/jobs/{job_id}/approval-request",
        follow_redirects=False,
    )
    assert requested.status_code == 303

    with Session(test_engine) as session:
        job = session.get(AnalysisJob, job_id)
        source_path = app.state.storage.root / job.source_object_key
        excel_path = app.state.storage.root / job.excel_object_key
        revision = session.exec(
            select(VoucherRevision).where(VoucherRevision.job_id == job_id)
        ).one()
        approval_id = session.exec(
            select(ApprovalRequest.id).where(ApprovalRequest.revision_id == revision.id)
        ).one()
        assert source_path.exists() and excel_path.exists()

    response = user_client.post(f"/jobs/{job_id}/delete", follow_redirects=False)

    assert response.status_code == 409
    assert "승인 절차가 시작된 분석은 감사 이력 보호를 위해 삭제할 수 없습니다" in response.text
    assert source_path.exists() and excel_path.exists()
    with Session(test_engine) as session:
        assert session.get(AnalysisJob, job_id) is not None
        assert session.get(VoucherRevision, revision.id) is not None
        assert session.get(ApprovalRequest, approval_id) is not None


def test_tampered_source_is_blocked_from_download_and_approval(
    user_client,
    samples,
    test_engine,
):
    created = user_client.post(
        "/jobs",
        files={"file": ("receipt.txt", samples[0]["raw_text"].encode("utf-8"), "text/plain")},
        follow_redirects=False,
    )
    job_id = int(created.headers["location"].rsplit("/", 1)[-1])
    with Session(test_engine) as session:
        key = session.get(AnalysisJob, job_id).source_object_key
    app.state.storage.save(key, b"tampered evidence")

    assert user_client.get(f"/jobs/{job_id}/source").status_code == 409
    approval = user_client.post(
        f"/jobs/{job_id}/approval-request",
        follow_redirects=False,
    )
    assert approval.status_code == 400
    with Session(test_engine) as session:
        assert session.exec(select(VoucherRevision)).first() is None
