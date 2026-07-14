import json
from io import BytesIO
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import text as sql_text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, func, select
from starlette.middleware.sessions import SessionMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.auth import get_current_user, hash_password, require_admin, require_user, verify_password
from app.config import Settings, get_settings
from app.db import get_session
from app.db_models import AnalysisJob, User
from app.models import VoucherAnalysisResult
from app.security import get_csrf_token, require_csrf
from app.services.excel_exporter import ExcelExporter
from app.services.job_service import count_jobs_today, create_document_job, delete_job, get_job_for_user, list_jobs
from app.services.document_extractor import (
    DocumentExtractor,
    ExtractionRequest,
    get_document_extractor,
)
from app.storage import StorageBackend, get_storage
from app.upload_validation import has_valid_document_signature


BASE_DIR = Path(__file__).resolve().parent.parent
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
}
VALIDATION_LABELS = {
    "valid": "금액 일치",
    "mismatch": "금액 불일치",
    "unverifiable": "확인 필요",
    "-": "미확인",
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


def get_storage_backend() -> StorageBackend:
    return app.state.storage


def get_document_extractor_backend() -> DocumentExtractor:
    return app.state.document_extractor


def _context(request: Request, user: User | None = None, **values: object) -> dict[str, object]:
    return {
        "request": request,
        "current_user": user,
        "csrf_token": get_csrf_token(request),
        "ocr_provider": settings.ocr_provider,
        "llm_provider": settings.llm_provider,
        **values,
    }


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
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
    used = count_jobs_today(session, int(user.id))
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
    return await http_exception_handler(request, exc)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/ready")
def ready(session: Session = Depends(get_session)):
    try:
        session.exec(sql_text("SELECT 1")).one()
    except Exception:
        return JSONResponse(
            {"status": "not_ready", "database": "unavailable"},
            status_code=503,
        )
    return {
        "status": "ready",
        "database": "ok",
        "ocr_provider": settings.ocr_provider,
        "llm_provider": settings.llm_provider,
    }


@app.get("/", response_class=HTMLResponse)
def root(request: Request, session: Session = Depends(get_session)):
    destination = "/dashboard" if get_current_user(request, session) else "/login"
    return RedirectResponse(destination, status_code=303)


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
    elif not email or "@" not in email:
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
    return RedirectResponse("/dashboard", status_code=303)


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request, session: Session = Depends(get_session)):
    if get_current_user(request, session):
        return RedirectResponse("/dashboard", status_code=303)
    return templates.TemplateResponse(request=request, name="login.html", context=_context(request))


@app.post("/login", response_class=HTMLResponse)
def login(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    _csrf: None = Depends(require_csrf),
    session: Session = Depends(get_session),
):
    email = email.strip().lower()
    user = session.exec(select(User).where(User.email == email)).first()
    valid = bool(
        len(password.encode("utf-8")) <= 72
        and user
        and user.is_active
        and verify_password(password, user.password_hash)
    )
    if not valid:
        return templates.TemplateResponse(
            request=request,
            name="login.html",
            context=_context(request, error="이메일 또는 비밀번호가 올바르지 않습니다", email=email),
            status_code=400,
        )
    request.session.clear()
    request.session["user_id"] = user.id
    return RedirectResponse("/dashboard", status_code=303)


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
    if count_jobs_today(session, int(user.id)) >= settings.job_daily_limit:
        message = f"일일 분석 한도({settings.job_daily_limit}건)를 초과했습니다. 내일 다시 시도해 주세요."
        return _render_job_form(request, user, session, raw_text=raw_text, error=message, status_code=400)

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
            extraction_request = ExtractionRequest(raw_text=raw_text, filename=original_filename)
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
        job = create_document_job(
            session,
            int(user.id),
            extraction_request,
            extractor,
            source_type,
            original_filename,
        )
    except ValueError:
        return _render_job_form(request, user, session, raw_text=raw_text, error="분석할 텍스트 또는 문서 파일을 입력해 주세요", status_code=400)

    if source_bytes is not None:
        key = f"users/{user.id}/jobs/{job.id}/source{source_extension}"
        try:
            storage.save(key, source_bytes)
            job.source_object_key = key
            session.add(job)
            session.commit()
        except Exception:
            session.delete(job)
            session.commit()
            return _render_job_form(request, user, session, raw_text=raw_text, error="파일 저장 중 오류가 발생했습니다", status_code=500)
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
    return templates.TemplateResponse(
        request=request,
        name="job_detail.html",
        context=_context(request, user, job=job, result=result),
    )


@app.get("/jobs/{job_id}/excel")
def download_excel(
    job_id: int,
    user: User = Depends(require_user),
    session: Session = Depends(get_session),
    storage: StorageBackend = Depends(get_storage_backend),
):
    job = get_job_for_user(session, job_id, user)
    if job is None:
        raise HTTPException(status_code=404, detail="job not found")
    if job.status == "failed":
        raise HTTPException(status_code=400, detail="실패한 작업은 내보낼 수 없습니다")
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
            storage.save(key, data)
            job.excel_object_key = key
            session.add(job)
            session.commit()
    except Exception:
        return JSONResponse(
            {"error": {"code": "EXPORT_FAILED", "message": "Excel 생성 또는 저장에 실패했습니다"}},
            status_code=500,
        )
    filename = f"voucher_result_{job.id}.xlsx"
    return StreamingResponse(
        BytesIO(data),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.post("/jobs/{job_id}/delete")
def delete_job_route(
    job_id: int,
    confirm_delete: str = Form(""),
    user: User = Depends(require_user),
    session: Session = Depends(get_session),
    storage: StorageBackend = Depends(get_storage_backend),
    _csrf: None = Depends(require_csrf),
):
    if confirm_delete != "yes":
        raise HTTPException(status_code=400, detail="delete confirmation required")
    job = get_job_for_user(session, job_id, user)
    if job is None:
        raise HTTPException(status_code=404, detail="job not found")
    delete_job(session, storage, job)
    return RedirectResponse("/dashboard", status_code=303)


@app.get("/admin", response_class=HTMLResponse)
def admin_page(
    request: Request,
    admin: User = Depends(require_admin),
    session: Session = Depends(get_session),
):
    users = list(session.exec(select(User).order_by(User.created_at)).all())
    rows = []
    for listed_user in users:
        count = session.exec(
            select(func.count()).select_from(AnalysisJob).where(AnalysisJob.user_id == listed_user.id)
        ).one()
        rows.append({"user": listed_user, "job_count": int(count)})
    return templates.TemplateResponse(
        request=request,
        name="admin.html",
        context=_context(request, admin, rows=rows),
    )


@app.post("/admin/users/{user_id}/toggle-active")
def toggle_user(
    user_id: int,
    admin: User = Depends(require_admin),
    session: Session = Depends(get_session),
    _csrf: None = Depends(require_csrf),
):
    if user_id == admin.id:
        raise HTTPException(status_code=400, detail="자기 자신은 비활성화할 수 없습니다")
    user = session.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="user not found")
    user.is_active = not user.is_active
    session.add(user)
    session.commit()
    return RedirectResponse("/admin", status_code=303)
