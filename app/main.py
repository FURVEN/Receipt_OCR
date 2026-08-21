import hashlib
import json
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from alembic.config import Config as AlembicConfig
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import text as sql_text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select
from starlette.middleware.sessions import SessionMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.auth import (
    DUMMY_PASSWORD_HASH,
    get_current_user,
    hash_password,
    require_admin,
    require_approver,
    require_user,
    verify_password,
)
from app.config import Settings, get_settings
from app.db import get_session
from app.db_models import AnalysisJob, ApprovalRequest, User, VoucherRevision
from app.models import VoucherAnalysisResult
from app.security import get_csrf_token, require_csrf
from app.services.excel_exporter import ExcelExporter
from app.services.audit_service import decode_audit_cursor, list_audit_events
from app.services.retention_service import (
    RETENTION_CONFIRMATION_PHRASE,
    RetentionPurgeDisabled,
    build_retention_preview,
    purge_expired_unapproved_jobs,
)
from app.services.operations_service import (
    build_operations_snapshot,
    get_user_usage_counts,
)
from app.services.integration import ErpPostingAdapter, get_integration_adapter
from app.services.job_service import (
    DailyLimitExceeded,
    JobBusyError,
    JobDeleteFinalizeError,
    StorageDeleteError,
    WorkflowProtectedJobError,
    count_jobs_today,
    delete_job,
    fail_document_job,
    get_job_for_owner,
    get_job_for_user,
    list_jobs,
    process_document_job,
    recover_stale_deletions,
    recover_stale_jobs,
    reserve_document_job,
)
from app.services.user_service import (
    UserManagementError,
    toggle_approver_role,
    toggle_user_active,
)
from app.services.document_extractor import (
    DocumentExtractor,
    ExtractionRequest,
    get_document_extractor,
)
from app.services.workflow_service import (
    WorkflowError,
    decode_approval_cursor,
    decide_approval,
    dispatch_approved_revision,
    get_job_workflow,
    load_approval_review_records,
    load_revision_snapshot,
    list_pending_approvals,
    reconcile_stale_dispatches,
    request_approval,
)
from app.storage import StorageBackend, get_storage
from app.upload_validation import has_valid_document_signature


BASE_DIR = Path(__file__).resolve().parent.parent
ASSET_VERSION = hashlib.sha256(
    b"".join(
        (BASE_DIR / "app" / "static" / filename).read_bytes()
        for filename in ("style.css", "app.js")
    )
).hexdigest()[:12]
with (BASE_DIR / "samples" / "sample_ocr_texts.json").open(encoding="utf-8") as sample_file:
    SAMPLES = json.load(sample_file)

DOCUMENT_MEDIA_TYPES = {
    ".txt": "text/plain",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".pdf": "application/pdf",
}
JOB_STATUS_LABELS = {
    "pending": "대기",
    "processing": "처리 중",
    "completed": "완료",
    "failed": "처리 실패",
    "deleting": "삭제 마무리 필요",
}
VALIDATION_LABELS = {
    "valid": "금액 일치",
    "mismatch": "금액 불일치",
    "unverifiable": "확인 필요",
    "-": "미확인",
}
PROVIDER_LABELS = {
    "none": "직접 입력",
    "mock": "Mock · 외부 전송 없음",
    "clova": "NAVER CLOVA OCR",
    "hyperclova": "HyperCLOVA X",
}
SOURCE_TYPE_LABELS = {
    "text": "직접 입력",
    "file": "텍스트 파일",
    "image": "이미지",
    "pdf": "PDF",
}

settings = get_settings()
app = FastAPI(
    title="AI Receipt-to-Voucher Automation",
    docs_url=None if settings.app_env == "prod" else "/docs",
    redoc_url=None if settings.app_env == "prod" else "/redoc",
    openapi_url=None if settings.app_env == "prod" else "/openapi.json",
)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_hosts_list)
app.add_middleware(
    SessionMiddleware,
    secret_key=settings.secret_key,
    session_cookie="receipt_session",
    https_only=settings.app_env == "prod",
    same_site="lax",
    max_age=settings.session_max_age_seconds,
)
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "app" / "static")), name="static")
templates = Jinja2Templates(directory=str(BASE_DIR / "app" / "templates"))
app.state.storage = get_storage(settings)
app.state.document_extractor = get_document_extractor(settings)
app.state.integration_adapter = get_integration_adapter(settings)


def _format_local_datetime(value: datetime, format_string: str = "%Y-%m-%d %H:%M") -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(ZoneInfo(settings.business_timezone)).strftime(format_string)


def _provider_label(value: str | None) -> str:
    return PROVIDER_LABELS.get(value or "none", value or PROVIDER_LABELS["none"])


templates.env.filters["local_datetime"] = _format_local_datetime
templates.env.filters["provider_label"] = _provider_label


def get_storage_backend() -> StorageBackend:
    return app.state.storage


def get_document_extractor_backend() -> DocumentExtractor:
    return app.state.document_extractor


def get_integration_backend() -> ErpPostingAdapter:
    return app.state.integration_adapter


def _context(request: Request, user: User | None = None, **values: object) -> dict[str, object]:
    return {
        "request": request,
        "current_user": user,
        "csrf_token": get_csrf_token(request),
        "ocr_provider": settings.ocr_provider,
        "llm_provider": settings.llm_provider,
        "integration_provider": settings.integration_provider,
        "asset_version": ASSET_VERSION,
        "flash": request.session.pop("flash", None),
        **values,
    }


def _set_flash(request: Request, message: str, tone: str = "success") -> None:
    request.session["flash"] = {"message": message, "tone": tone}


def _safe_next_path(value: str | None) -> str:
    if not value:
        return "/dashboard"
    parsed = urlsplit(value)
    if parsed.scheme or parsed.netloc or not parsed.path.startswith("/") or parsed.path.startswith("//"):
        return "/dashboard"
    return parsed.path + (f"?{parsed.query}" if parsed.query else "")


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = None
    if request.method in {"POST", "PUT", "PATCH"}:
        content_length = request.headers.get("content-length")
        if content_length:
            try:
                request_size = int(content_length)
            except ValueError:
                response = JSONResponse(
                    {"error": {"code": "INVALID_CONTENT_LENGTH", "message": "요청 크기를 확인할 수 없습니다"}},
                    status_code=400,
                )
                request_size = 0
            if response is None and request_size > settings.max_request_bytes:
                response = JSONResponse(
                    {"error": {"code": "REQUEST_TOO_LARGE", "message": "요청 크기 제한을 초과했습니다"}},
                    status_code=413,
                )
        if response is None:
            buffered_messages = []
            received_body_bytes = 0
            while True:
                message = await request._receive()
                if message["type"] == "http.request":
                    received_body_bytes += len(message.get("body", b""))
                    if received_body_bytes > settings.max_request_bytes:
                        response = JSONResponse(
                            {
                                "error": {
                                    "code": "REQUEST_TOO_LARGE",
                                    "message": "요청 크기 제한을 초과했습니다",
                                }
                            },
                            status_code=413,
                        )
                        break
                buffered_messages.append(message)
                if message["type"] == "http.disconnect" or not message.get("more_body", False):
                    break
            if response is None:
                message_index = 0

                async def replay_receive():
                    nonlocal message_index
                    if message_index < len(buffered_messages):
                        replayed = buffered_messages[message_index]
                        message_index += 1
                        return replayed
                    return {"type": "http.request", "body": b"", "more_body": False}

                request._receive = replay_receive
    if response is None:
        response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'; "
        "img-src 'self' data:; style-src 'self'"
    )
    if request.url.path not in {"/health", "/ready"} and not request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-store"
    if settings.app_env == "prod":
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response


def _sample_text(sample_id: str | None) -> str:
    return next((sample["raw_text"] for sample in SAMPLES if sample["id"] == sample_id), "")


def _render_job_form(
    request: Request,
    user: User,
    session: Session,
    *,
    raw_text: str = "",
    error: str | None = None,
    status_code: int = 200,
) -> HTMLResponse:
    used = count_jobs_today(session, int(user.id), settings.business_timezone)
    return templates.TemplateResponse(
        request=request,
        name="job_new.html",
        context=_context(
            request,
            user,
            samples=SAMPLES,
            raw_text=raw_text,
            error=error,
            usage=used,
            limit=settings.job_daily_limit,
            remaining=max(settings.job_daily_limit - used, 0),
            max_text_mb=settings.max_upload_bytes / 1_000_000,
            max_document_mb=settings.max_document_bytes / 1_000_000,
        ),
        status_code=status_code,
    )


@app.exception_handler(HTTPException)
async def handle_http_exception(request: Request, exc: HTTPException):
    if exc.status_code == 401:
        return RedirectResponse(url=f"/login?next={request.url.path}", status_code=303)
    if "text/html" in request.headers.get("accept", ""):
        messages = {
            400: ("요청을 처리할 수 없습니다", "입력 내용을 확인한 뒤 다시 시도해 주세요."),
            403: ("접근 권한이 없습니다", "이 작업을 수행할 권한이 없습니다."),
            404: ("페이지를 찾을 수 없습니다", "주소가 잘못되었거나 접근할 수 없는 작업입니다."),
            500: ("일시적인 오류가 발생했습니다", "잠시 후 다시 시도해 주세요."),
        }
        title, message = messages.get(
            exc.status_code,
            ("요청을 완료하지 못했습니다", "잠시 후 다시 시도해 주세요."),
        )
        return templates.TemplateResponse(
            request=request,
            name="error.html",
            context=_context(
                request,
                title=title,
                message=message,
                action_url="/",
                action_label="안전한 화면으로 돌아가기",
            ),
            status_code=exc.status_code,
        )
    return await http_exception_handler(request, exc)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


def _schema_status(session: Session) -> str:
    migration_context = MigrationContext.configure(session.connection())
    current_revision = migration_context.get_current_revision()
    alembic_config = AlembicConfig(str(BASE_DIR / "alembic.ini"))
    expected_revision = ScriptDirectory.from_config(alembic_config).get_current_head()
    return "current" if current_revision == expected_revision else "outdated"


@app.get("/ready")
def ready(
    session: Session = Depends(get_session),
    storage: StorageBackend = Depends(get_storage_backend),
):
    try:
        session.exec(sql_text("SELECT 1")).one()
        schema_status = _schema_status(session)
    except Exception:
        session.rollback()
        return JSONResponse(
            {"status": "not_ready", "code": "DATABASE_UNAVAILABLE"},
            status_code=503,
        )
    session.rollback()
    if schema_status != "current" and settings.app_env == "prod":
        return JSONResponse(
            {"status": "not_ready", "code": "SCHEMA_OUTDATED"},
            status_code=503,
        )
    try:
        storage.check_ready()
    except Exception:
        return JSONResponse(
            {"status": "not_ready", "code": "STORAGE_UNAVAILABLE"},
            status_code=503,
        )
    return {"status": "ready"}


@app.get("/", response_class=HTMLResponse)
def root(request: Request, session: Session = Depends(get_session)):
    destination = "/dashboard" if get_current_user(request, session) else "/login"
    return RedirectResponse(destination, status_code=303)


@app.get("/privacy", response_class=HTMLResponse)
def privacy_page(request: Request, session: Session = Depends(get_session)):
    return templates.TemplateResponse(
        request=request,
        name="privacy.html",
        context=_context(request, get_current_user(request, session)),
    )


@app.get("/signup", response_class=HTMLResponse)
def signup_page(request: Request, session: Session = Depends(get_session)):
    if get_current_user(request, session):
        return RedirectResponse("/dashboard", status_code=303)
    return templates.TemplateResponse(request=request, name="signup.html", context=_context(request))


@app.post("/signup", response_class=HTMLResponse)
def signup(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    invite_code: str = Form(...),
    _csrf: None = Depends(require_csrf),
    session: Session = Depends(get_session),
):
    email = email.strip().lower()
    error = None
    if invite_code != settings.invite_code:
        error = "초대코드가 올바르지 않습니다"
    elif len(password) < 8:
        error = "비밀번호는 8자 이상이어야 합니다"
    elif len(password.encode("utf-8")) > 72:
        error = "비밀번호는 UTF-8 기준 72바이트 이하여야 합니다"
    elif not email or "@" not in email or len(email) > 254:
        error = "올바른 이메일을 입력해 주세요"
    elif session.exec(select(User).where(User.email == email)).first():
        error = "이미 가입된 이메일입니다"
    if error:
        return templates.TemplateResponse(
            request=request,
            name="signup.html",
            context=_context(request, error=error, email=email),
            status_code=400,
        )

    user = User(email=email, password_hash=hash_password(password))
    session.add(user)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        return templates.TemplateResponse(
            request=request,
            name="signup.html",
            context=_context(request, error="이미 가입된 이메일입니다", email=email),
            status_code=400,
        )
    session.refresh(user)
    request.session.clear()
    request.session["user_id"] = user.id
    _set_flash(request, "가입이 완료되었습니다. 첫 영수증 분석을 시작해 보세요.")
    return RedirectResponse("/dashboard", status_code=303)


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request, next: str = "", session: Session = Depends(get_session)):
    if get_current_user(request, session):
        return RedirectResponse("/dashboard", status_code=303)
    return templates.TemplateResponse(
        request=request,
        name="login.html",
        context=_context(request, next_path=_safe_next_path(next)),
    )


@app.post("/login", response_class=HTMLResponse)
def login(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    next: str = Form(""),
    _csrf: None = Depends(require_csrf),
    session: Session = Depends(get_session),
):
    email = email.strip().lower()
    user = session.exec(select(User).where(User.email == email)).first()
    password_in_range = len(password.encode("utf-8")) <= 72
    password_hash = user.password_hash if user is not None else DUMMY_PASSWORD_HASH
    password_matches = password_in_range and verify_password(password, password_hash)
    valid = bool(user and user.is_active and password_matches)
    if not valid:
        return templates.TemplateResponse(
            request=request,
            name="login.html",
            context=_context(
                request,
                error="이메일 또는 비밀번호가 올바르지 않습니다",
                email=email,
                next_path=_safe_next_path(next),
            ),
            status_code=400,
        )
    request.session.clear()
    request.session["user_id"] = user.id
    _set_flash(request, "로그인되었습니다.")
    return RedirectResponse(_safe_next_path(next), status_code=303)


@app.post("/logout")
def logout(request: Request, _csrf: None = Depends(require_csrf)):
    request.session.clear()
    return RedirectResponse("/login", status_code=303)


@app.get("/dashboard", response_class=HTMLResponse)
def dashboard(
    request: Request,
    user: User = Depends(require_user),
    session: Session = Depends(get_session),
):
    rows = []
    for job in list_jobs(session, int(user.id)):
        row = {
            "job": job,
            "vendor": "-",
            "total": "-",
            "validation": "-",
            "validation_label": VALIDATION_LABELS["-"],
            "status_label": JOB_STATUS_LABELS.get(job.status, job.status),
        }
        if job.status == "completed" and job.result_json:
            try:
                result = json.loads(job.result_json)
                row.update(
                    vendor=result["extracted"].get("vendor_name") or "-",
                    total=result["extracted"].get("total_amount"),
                    validation=result["validation"].get("status", "-"),
                    validation_label=VALIDATION_LABELS.get(
                        result["validation"].get("status", "-"), "미확인"
                    ),
                )
            except (json.JSONDecodeError, KeyError, TypeError):
                pass
        rows.append(row)
    return templates.TemplateResponse(
        request=request,
        name="dashboard.html",
        context=_context(request, user, rows=rows),
    )


@app.get("/jobs/new", response_class=HTMLResponse)
def new_job(
    request: Request,
    sample: str | None = None,
    user: User = Depends(require_user),
    session: Session = Depends(get_session),
):
    return _render_job_form(request, user, session, raw_text=_sample_text(sample))


@app.post("/jobs", response_class=HTMLResponse)
def create_job_route(
    request: Request,
    raw_text: str = Form(""),
    file: UploadFile | None = File(None),
    user: User = Depends(require_user),
    session: Session = Depends(get_session),
    storage: StorageBackend = Depends(get_storage_backend),
    extractor: DocumentExtractor = Depends(get_document_extractor_backend),
    _csrf: None = Depends(require_csrf),
):
    source_type = "text"
    original_filename = None
    source_bytes: bytes | None = None
    extraction_request = ExtractionRequest(raw_text=raw_text)
    source_extension = ""
    if file is not None and file.filename:
        if raw_text.strip():
            return _render_job_form(
                request,
                user,
                session,
                raw_text=raw_text,
                error="OCR 텍스트와 문서 파일 중 하나만 선택해 주세요",
                status_code=400,
            )
        if len(file.filename) > settings.max_filename_chars:
            return _render_job_form(
                request,
                user,
                session,
                raw_text=raw_text,
                error="파일 이름이 너무 깁니다",
                status_code=400,
            )
        original_filename = file.filename
        source_extension = Path(file.filename).suffix.lower()
        media_type = DOCUMENT_MEDIA_TYPES.get(source_extension)
        if media_type is None:
            return _render_job_form(
                request,
                user,
                session,
                raw_text=raw_text,
                error="txt, PNG, JPEG, PDF 파일만 업로드할 수 있습니다",
                status_code=400,
            )
        size_limit = settings.max_upload_bytes if source_extension == ".txt" else settings.max_document_bytes
        source_bytes = file.file.read(size_limit + 1)
        if len(source_bytes) > size_limit:
            return _render_job_form(request, user, session, raw_text=raw_text, error="업로드 파일 크기 제한을 초과했습니다", status_code=400)
        if not has_valid_document_signature(source_extension, source_bytes):
            return _render_job_form(request, user, session, raw_text=raw_text, error="파일 내용이 확장자와 일치하지 않습니다", status_code=400)
        if source_extension == ".txt":
            decoded = None
            for encoding in ("utf-8", "cp949"):
                try:
                    decoded = source_bytes.decode(encoding)
                    break
                except UnicodeDecodeError:
                    continue
            if decoded is None:
                return _render_job_form(request, user, session, raw_text=raw_text, error="파일 인코딩을 읽을 수 없습니다", status_code=400)
            raw_text = decoded
            source_type = "file"
            # Keep the exact uploaded bytes as the integrity evidence even when
            # CP949 text is decoded for analysis.
            extraction_request = ExtractionRequest(
                raw_text=raw_text,
                file_data=source_bytes,
                media_type=media_type,
                filename=original_filename,
            )
        else:
            source_type = "pdf" if source_extension == ".pdf" else "image"
            extraction_request = ExtractionRequest(
                file_data=source_bytes,
                media_type=media_type,
                filename=original_filename,
            )
    elif len(raw_text.encode("utf-8")) > settings.max_upload_bytes:
        return _render_job_form(request, user, session, raw_text="", error="입력 텍스트 크기 제한을 초과했습니다", status_code=400)

    try:
        job = reserve_document_job(
            session,
            int(user.id),
            extraction_request,
            source_type=source_type,
            original_filename=original_filename,
            daily_limit=settings.job_daily_limit,
            ocr_provider=settings.ocr_provider,
            llm_provider=settings.llm_provider,
            business_timezone=settings.business_timezone,
        )
    except DailyLimitExceeded:
        message = f"일일 분석 한도({settings.job_daily_limit}건)를 초과했습니다. 내일 다시 시도해 주세요."
        return _render_job_form(request, user, session, raw_text=raw_text, error=message, status_code=400)
    except ValueError:
        return _render_job_form(request, user, session, raw_text=raw_text, error="분석할 텍스트 또는 문서 파일을 입력해 주세요", status_code=400)

    if source_bytes is not None:
        key = f"users/{user.id}/jobs/{job.id}/source{source_extension}"
        job.source_object_key = key
        session.add(job)
        session.commit()
        try:
            storage.save(key, source_bytes)
        except Exception:
            fail_document_job(
                session,
                job,
                error_code="STORAGE_SAVE_FAILED",
                message="원본 파일을 안전하게 저장하지 못했습니다",
            )
            return _render_job_form(
                request,
                user,
                session,
                raw_text=raw_text,
                error="파일 저장 중 오류가 발생했습니다. 분석은 실행되지 않았으며 실패 이력에서 확인할 수 있습니다.",
                status_code=503,
            )
    job = process_document_job(session, job, extraction_request, extractor)
    return RedirectResponse(f"/jobs/{job.id}", status_code=303)


@app.get("/jobs/{job_id}", response_class=HTMLResponse)
def job_detail(
    job_id: int,
    request: Request,
    user: User = Depends(require_user),
    session: Session = Depends(get_session),
):
    job = get_job_for_user(session, job_id, user)
    if job is None:
        raise HTTPException(status_code=404, detail="job not found")
    result = None
    if job.status == "completed":
        try:
            result = VoucherAnalysisResult.model_validate_json(job.result_json)
        except Exception:
            raise HTTPException(status_code=500, detail="stored result is invalid")
    revision, approval, dispatch = get_job_workflow(session, int(job.id))
    reviewer = session.get(User, approval.reviewed_by_id) if approval and approval.reviewed_by_id else None
    approval_snapshot = None
    revision_error = None
    if revision is not None:
        try:
            approval_snapshot = load_revision_snapshot(revision)
        except WorkflowError as exc:
            revision_error = exc.message
    return templates.TemplateResponse(
        request=request,
        name="job_detail.html",
        context=_context(
            request,
            user,
            job=job,
            result=result,
            revision=revision,
            approval=approval,
            dispatch=dispatch,
            reviewer=reviewer,
            approval_snapshot=approval_snapshot,
            revision_error=revision_error,
            is_review_context=bool(user.is_approver and job.user_id != user.id),
        ),
    )


@app.post("/jobs/{job_id}/approval-request")
def create_approval_request(
    job_id: int,
    request: Request,
    confirm_review: str = Form(""),
    user: User = Depends(require_user),
    session: Session = Depends(get_session),
    storage: StorageBackend = Depends(get_storage_backend),
    _csrf: None = Depends(require_csrf),
):
    if confirm_review != "yes":
        raise HTTPException(status_code=400, detail="manual review confirmation required")
    job = get_job_for_user(session, job_id, user)
    if job is None or job.user_id != user.id:
        raise HTTPException(status_code=404, detail="job not found")
    try:
        approval = request_approval(
            session,
            job,
            user,
            destination_provider="dry_run",
            storage=storage,
        )
    except WorkflowError as exc:
        raise HTTPException(status_code=400, detail=exc.code)
    _set_flash(request, f"승인 요청 #{approval.id}을 등록했습니다.")
    return RedirectResponse(f"/jobs/{job_id}", status_code=303)


def _render_approvals(
    request: Request,
    approver: User,
    session: Session,
    *,
    before_id: int | None = None,
    has_cursor: bool = False,
    error: str | None = None,
    status_code: int = 200,
) -> HTMLResponse:
    rows = []
    page = list_pending_approvals(session, approver, before_id=before_id)
    for record in load_approval_review_records(session, page.rows):
        approval = record.approval
        revision = record.revision
        job = record.job
        requester = record.requester
        snapshot = None
        integrity_error = None
        try:
            snapshot = load_revision_snapshot(revision)
        except WorkflowError as exc:
            integrity_error = exc.message
        blockers: list[str] = []
        if integrity_error:
            blockers.append(integrity_error)
        elif snapshot is not None:
            if snapshot.fallback_used:
                blockers.append("규칙 기반 대체 결과")
            if snapshot.validation.status != "valid":
                blockers.append("금액 검증 미통과")
            if snapshot.missing_fields:
                blockers.append("필수 필드 누락")
        rows.append(
            {
                "approval": approval,
                "revision": revision,
                "job": job,
                "requester": requester,
                "snapshot": snapshot,
                "integrity_error": integrity_error,
                "dispatch_blockers": blockers,
                "dispatch": record.dispatch,
            }
        )
    return templates.TemplateResponse(
        request=request,
        name="approvals.html",
        context=_context(
            request,
            approver,
            rows=rows,
            page_error=error,
            next_cursor=page.next_cursor,
            has_cursor=has_cursor,
        ),
        status_code=status_code,
    )


@app.get("/approvals", response_class=HTMLResponse)
def approvals_page(
    request: Request,
    cursor: str | None = None,
    approver: User = Depends(require_approver),
    session: Session = Depends(get_session),
):
    try:
        before_id = decode_approval_cursor(cursor)
    except ValueError:
        raise HTTPException(status_code=400, detail="invalid approval cursor")
    return _render_approvals(
        request,
        approver,
        session,
        before_id=before_id,
        has_cursor=before_id is not None,
    )


@app.post("/approvals/{approval_id}/decision")
def approval_decision_route(
    approval_id: int,
    request: Request,
    decision: str = Form(...),
    comment: str = Form(""),
    confirm_decision: str = Form(""),
    approver: User = Depends(require_approver),
    session: Session = Depends(get_session),
    storage: StorageBackend = Depends(get_storage_backend),
    _csrf: None = Depends(require_csrf),
):
    if decision not in {"approved", "rejected"}:
        raise HTTPException(status_code=400, detail="invalid approval decision")
    if confirm_decision != "yes":
        raise HTTPException(status_code=400, detail="approval decision confirmation required")
    try:
        approval = decide_approval(
            session,
            approval_id,
            approver,
            decision,
            comment,
            storage,
        )
    except WorkflowError as exc:
        if exc.code == "APPROVAL_NOT_FOUND":
            raise HTTPException(status_code=404, detail="approval not found")
        return _render_approvals(
            request,
            approver,
            session,
            error=exc.message,
            status_code=400,
        )
    label = "승인" if approval.status == "approved" else "반려"
    _set_flash(request, f"승인 요청 #{approval.id}을 {label}했습니다.")
    return RedirectResponse("/approvals", status_code=303)


@app.post("/approvals/{approval_id}/dispatch")
def dispatch_approval_route(
    approval_id: int,
    request: Request,
    confirm_dispatch: str = Form(""),
    approver: User = Depends(require_approver),
    session: Session = Depends(get_session),
    adapter: ErpPostingAdapter = Depends(get_integration_backend),
    storage: StorageBackend = Depends(get_storage_backend),
    _csrf: None = Depends(require_csrf),
):
    if confirm_dispatch != "yes":
        raise HTTPException(status_code=400, detail="dispatch confirmation required")
    try:
        attempt = dispatch_approved_revision(
            session,
            approval_id,
            approver,
            adapter,
            storage,
        )
    except WorkflowError as exc:
        if exc.code == "APPROVAL_NOT_FOUND":
            raise HTTPException(status_code=404, detail="approval not found")
        return _render_approvals(
            request,
            approver,
            session,
            error=exc.message,
            status_code=400,
        )
    if attempt.status == "dry_run":
        _set_flash(request, f"앱 내부 모의 검증 #{attempt.id}을 완료했습니다. 외부 시스템에는 전송되지 않았습니다.")
    else:
        _set_flash(request, f"모의 검증 기록 #{attempt.id}: {attempt.status}", tone="warning")
    return RedirectResponse("/approvals", status_code=303)


@app.get("/jobs/{job_id}/excel")
def download_excel(
    job_id: int,
    request: Request,
    user: User = Depends(require_user),
    session: Session = Depends(get_session),
    storage: StorageBackend = Depends(get_storage_backend),
):
    job = get_job_for_owner(session, job_id, user, for_update=True)
    if job is None:
        raise HTTPException(status_code=404, detail="job not found")
    if job.status != "completed":
        raise HTTPException(status_code=400, detail="완료된 작업만 내보낼 수 있습니다")
    try:
        result = VoucherAnalysisResult.model_validate_json(job.result_json)
        key = job.excel_object_key or f"users/{job.user_id}/jobs/{job.id}/voucher.xlsx"
        if job.excel_object_key:
            try:
                data = storage.load(key)
            except Exception:
                data = ExcelExporter().export_bytes(result)
                storage.save(key, data)
        else:
            data = ExcelExporter().export_bytes(result)
            job.excel_object_key = key
            session.add(job)
            storage.save(key, data)
        session.commit()
    except Exception:
        session.rollback()
        return templates.TemplateResponse(
            request=request,
            name="error.html",
            context=_context(
                request,
                user,
                title="Excel을 준비하지 못했습니다",
                message="파일 생성 또는 저장 중 오류가 발생했습니다. 잠시 후 다시 시도해 주세요.",
                action_url=f"/jobs/{job_id}",
                action_label="분석 결과로 돌아가기",
            ),
            status_code=500,
        )
    filename = f"voucher_result_{job.id}.xlsx"
    return StreamingResponse(
        BytesIO(data),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/jobs/{job_id}/source")
def download_source(
    job_id: int,
    user: User = Depends(require_user),
    session: Session = Depends(get_session),
    storage: StorageBackend = Depends(get_storage_backend),
):
    job = get_job_for_user(session, job_id, user)
    if job is None or not job.source_object_key:
        raise HTTPException(status_code=404, detail="source not found")
    if not job.source_digest:
        raise HTTPException(status_code=409, detail="source integrity unavailable")
    try:
        data = storage.load(job.source_object_key)
    except Exception:
        raise HTTPException(status_code=503, detail="source unavailable")
    if hashlib.sha256(data).hexdigest() != job.source_digest:
        raise HTTPException(status_code=409, detail="source integrity check failed")
    suffix = Path(job.source_object_key).suffix.lower()
    media_type = DOCUMENT_MEDIA_TYPES.get(suffix, "application/octet-stream")
    disposition = "inline" if media_type.startswith("image/") else "attachment"
    filename = f"source_{job.id}{suffix}"
    return StreamingResponse(
        BytesIO(data),
        media_type=media_type,
        headers={"Content-Disposition": f'{disposition}; filename="{filename}"'},
    )


@app.post("/jobs/{job_id}/delete")
def delete_job_route(
    job_id: int,
    request: Request,
    confirm_delete: str = Form(""),
    user: User = Depends(require_user),
    session: Session = Depends(get_session),
    storage: StorageBackend = Depends(get_storage_backend),
    _csrf: None = Depends(require_csrf),
):
    if confirm_delete != "yes":
        raise HTTPException(status_code=400, detail="delete confirmation required")
    job = get_job_for_owner(session, job_id, user)
    if job is None:
        raise HTTPException(status_code=404, detail="job not found")
    try:
        delete_job(session, storage, job, int(user.id))
    except JobBusyError:
        return templates.TemplateResponse(
            request=request,
            name="error.html",
            context=_context(
                request,
                user,
                title="처리 중에는 삭제할 수 없습니다",
                message="문서 또는 파일 생성 작업이 끝난 뒤 다시 삭제해 주세요. 중단된 작업은 관리자 안전 점검으로 종료할 수 있습니다.",
                action_url=f"/jobs/{job_id}",
                action_label="분석 상태 확인",
            ),
            status_code=409,
        )
    except WorkflowProtectedJobError:
        return templates.TemplateResponse(
            request=request,
            name="error.html",
            context=_context(
                request,
                user,
                title="승인 이력을 보호하고 있습니다",
                message="승인 절차가 시작된 분석은 감사 이력 보호를 위해 삭제할 수 없습니다.",
                action_url=f"/jobs/{job_id}",
                action_label="분석 결과로 돌아가기",
            ),
            status_code=409,
        )
    except (StorageDeleteError, JobDeleteFinalizeError):
        return templates.TemplateResponse(
            request=request,
            name="error.html",
            context=_context(
                request,
                user,
                title="삭제 마무리가 필요합니다",
                message="삭제 요청을 안전하게 기록했습니다. 일부 정리가 완료되지 않아 분석 기록을 보존했습니다. 잠시 후 분석 상세에서 삭제를 다시 시도해 주세요.",
                action_url=f"/jobs/{job_id}",
                action_label="분석 상세로 돌아가기",
            ),
            status_code=503,
        )
    _set_flash(request, f"분석 #{job_id}과 저장 파일을 삭제했습니다.")
    return RedirectResponse("/dashboard", status_code=303)


@app.get("/admin", response_class=HTMLResponse)
def admin_page(
    request: Request,
    admin: User = Depends(require_admin),
    session: Session = Depends(get_session),
):
    users = list(session.exec(select(User).order_by(User.created_at)).all())
    usage_by_user = get_user_usage_counts(session, settings.business_timezone)
    rows = []
    for listed_user in users:
        usage = usage_by_user.get(int(listed_user.id))
        rows.append(
            {
                "user": listed_user,
                "stored_job_count": usage.stored_jobs if usage else 0,
                "total_attempts": usage.total_attempts if usage else 0,
                "today_attempts": usage.today_attempts if usage else 0,
            }
        )
    return templates.TemplateResponse(
        request=request,
        name="admin.html",
        context=_context(
            request,
            admin,
            rows=rows,
        ),
    )


@app.get("/admin/operations", response_class=HTMLResponse)
def admin_operations_page(
    request: Request,
    admin: User = Depends(require_admin),
    session: Session = Depends(get_session),
):
    snapshot = build_operations_snapshot(
        session,
        window_days=settings.operations_window_days,
        stale_minutes=settings.processing_stale_minutes,
    )
    try:
        schema_status = _schema_status(session)
        database_kind = session.connection().dialect.name
    except Exception:
        schema_status = "unavailable"
        database_kind = "unavailable"
    runtime = {
        "environment": settings.app_env,
        "database": database_kind,
        "storage": settings.storage_backend,
        "schema": schema_status,
        "ocr": settings.ocr_provider,
        "llm": settings.llm_provider,
        "integration": settings.integration_provider,
    }
    runtime_blockers = []
    if settings.app_env != "prod":
        runtime_blockers.append("APP_ENV가 prod가 아니므로 운영 보안 설정이 강제되지 않습니다.")
    if database_kind != "postgresql":
        runtime_blockers.append("DB가 Postgres가 아니므로 다중 인스턴스 실사용을 허용할 수 없습니다.")
    if settings.storage_backend != "s3":
        runtime_blockers.append("Storage가 S3 호환 비공개 저장소가 아니므로 영속성을 보장할 수 없습니다.")
    if schema_status != "current":
        runtime_blockers.append("Alembic 스키마가 현재 애플리케이션 버전과 일치하지 않습니다.")
    runtime_warnings = []
    if settings.ocr_provider == "mock" or settings.llm_provider == "mock":
        runtime_warnings.append(
            "Mock Provider가 포함되어 분석 결과가 실제 AI 처리 결과가 아닐 수 있습니다."
        )
    if settings.integration_provider in {"disabled", "dry_run"}:
        runtime_warnings.append(
            "외부 전표 전송은 비활성 또는 dry-run이며 실제 ERP로 전송되지 않습니다."
        )
    if snapshot.active_approvers == 0:
        runtime_warnings.append("활성 승인자가 없어 승인 요청을 처리할 수 없습니다.")
    return templates.TemplateResponse(
        request=request,
        name="admin_operations.html",
        context=_context(
            request,
            admin,
            snapshot=snapshot,
            runtime=runtime,
            runtime_blockers=runtime_blockers,
            runtime_warnings=runtime_warnings,
            status_labels=JOB_STATUS_LABELS,
        ),
    )


@app.get("/admin/audit", response_class=HTMLResponse)
def admin_audit_page(
    request: Request,
    cursor: str | None = None,
    admin: User = Depends(require_admin),
    session: Session = Depends(get_session),
):
    try:
        before_id = decode_audit_cursor(cursor)
    except ValueError:
        raise HTTPException(status_code=400, detail="invalid audit cursor")
    page = list_audit_events(session, before_id=before_id)
    return templates.TemplateResponse(
        request=request,
        name="admin_audit.html",
        context=_context(request, admin, page=page, has_cursor=before_id is not None),
    )


@app.get("/admin/retention", response_class=HTMLResponse)
def admin_retention_page(
    request: Request,
    admin: User = Depends(require_admin),
    session: Session = Depends(get_session),
):
    preview = build_retention_preview(
        session,
        retention_days=settings.data_retention_days,
    )
    return templates.TemplateResponse(
        request=request,
        name="admin_retention.html",
        context=_context(
            request,
            admin,
            preview=preview,
            retention_days=settings.data_retention_days,
            batch_size=settings.retention_batch_size,
            purge_enabled=settings.retention_purge_enabled,
            confirmation_phrase=RETENTION_CONFIRMATION_PHRASE,
            status_labels=JOB_STATUS_LABELS,
            source_type_labels=SOURCE_TYPE_LABELS,
        ),
    )


@app.post("/admin/retention/purge")
def purge_retained_jobs(
    request: Request,
    confirmation: str = Form(""),
    admin: User = Depends(require_admin),
    session: Session = Depends(get_session),
    storage: StorageBackend = Depends(get_storage_backend),
    _csrf: None = Depends(require_csrf),
):
    if confirmation != RETENTION_CONFIRMATION_PHRASE:
        raise HTTPException(status_code=400, detail="retention confirmation required")
    try:
        result = purge_expired_unapproved_jobs(
            session,
            storage,
            int(admin.id),
            retention_days=settings.data_retention_days,
            batch_size=settings.retention_batch_size,
            enabled=settings.retention_purge_enabled,
        )
    except RetentionPurgeDisabled:
        raise HTTPException(status_code=409, detail="retention purge is disabled")
    skipped = result.skipped_missing + result.skipped_ineligible + result.skipped_protected
    failures = result.storage_failed + result.finalize_failed + result.unexpected_failed
    _set_flash(
        request,
        (
            f"보존 정리 완료: 삭제 {result.deleted}건, 제외 {skipped}건, "
            f"실패 {failures}건, 미처리 {result.not_attempted}건. "
            "삭제 대기 항목은 운영 복구에서 다시 확인하세요."
        ),
        "warning" if failures else "success",
    )
    return RedirectResponse("/admin/retention", status_code=303)


@app.post("/admin/maintenance/reconcile")
def reconcile_maintenance(
    request: Request,
    confirm_reconcile: str = Form(""),
    admin: User = Depends(require_admin),
    session: Session = Depends(get_session),
    storage: StorageBackend = Depends(get_storage_backend),
    _csrf: None = Depends(require_csrf),
):
    if confirm_reconcile != "yes":
        raise HTTPException(status_code=400, detail="maintenance confirmation required")
    jobs = recover_stale_jobs(session, None, settings.processing_stale_minutes)
    dispatches = reconcile_stale_dispatches(
        session,
        admin,
        settings.processing_stale_minutes,
    )
    deletions = recover_stale_deletions(
        session,
        storage,
        settings.processing_stale_minutes,
    )
    _set_flash(
        request,
        f"중단 작업 점검 완료: 분석 {jobs}건, 모의 검증 {dispatches}건, 삭제 {deletions}건을 안전 상태로 전환했습니다.",
    )
    return RedirectResponse("/admin/operations", status_code=303)


@app.post("/admin/users/{user_id}/toggle-active")
def toggle_user(
    user_id: int,
    request: Request,
    confirm_toggle: str = Form(""),
    admin: User = Depends(require_admin),
    session: Session = Depends(get_session),
    _csrf: None = Depends(require_csrf),
):
    target = session.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="user not found")
    if target.is_active and confirm_toggle != "yes":
        raise HTTPException(status_code=400, detail="account deactivation confirmation required")
    try:
        user = toggle_user_active(session, user_id, admin)
    except UserManagementError as exc:
        raise HTTPException(status_code=400, detail=exc.message)
    state = "활성화" if user.is_active else "비활성화"
    _set_flash(request, f"{user.email} 계정을 {state}했습니다.")
    return RedirectResponse("/admin", status_code=303)


@app.post("/admin/users/{user_id}/toggle-approver")
def toggle_approver(
    user_id: int,
    request: Request,
    confirm_role: str = Form(""),
    admin: User = Depends(require_admin),
    session: Session = Depends(get_session),
    _csrf: None = Depends(require_csrf),
):
    if confirm_role != "yes":
        raise HTTPException(status_code=400, detail="role change confirmation required")
    try:
        user = toggle_approver_role(session, user_id, admin)
    except UserManagementError as exc:
        status_code = 404 if exc.code == "USER_NOT_FOUND" else 400
        raise HTTPException(status_code=status_code, detail=exc.message)
    state = "부여" if user.is_approver else "회수"
    _set_flash(request, f"{user.email} 계정의 승인자 권한을 {state}했습니다.")
    return RedirectResponse("/admin", status_code=303)
