# IMPLEMENTATION_TICKETS_PHASE1.md — Private Beta 구현 티켓

> 전제: `docs/IMPLEMENTATION_TICKETS.md`(Phase 0, T0~T9)가 선행한다. P1-T1이 그 실행을 포함한다.
> 규칙: 순서대로 구현하고, 각 티켓의 Test command 통과 후 다음으로 진행한다. 충돌 시 우선순위는 AGENTS.md → ROADMAP.md → 본 문서.
> 기술 확정: SQLModel + Alembic, 로컬 SQLite / 프로덕션 Supabase Postgres, 자체 세션 인증(bcrypt + SessionMiddleware), StorageBackend(local/S3 호환), Cloud Run.

---

```text
Ticket ID: P1-T1
Goal: Phase 0 로컬 프로토타입을 완성하고 검토 반영 사항을 적용한다.

Files to create or modify:
- docs/IMPLEMENTATION_TICKETS.md의 T0~T9가 만드는 모든 파일

Detailed instructions:
1. docs/IMPLEMENTATION_TICKETS.md T0~T9를 순서대로 구현한다.
2. 단, 다음 검토 반영 사항을 함께 적용한다 (원 티켓 내용보다 우선):
   a. 대변 계정은 결제수단과 무관하게 항상 "미지급금"으로 고정한다.
      현금 분기와 test_credit_account_cash는 구현하지 않는다 (테스트 총 43개).
   b. index.html에서 JavaScript를 사용하지 않는다. 샘플 불러오기는
      GET /?sample={id} 쿼리 파라미터로 처리하고 서버가 textarea 초기값을 채운다.
   c. 모든 파일 입출력에 encoding="utf-8"을 명시한다.
   d. float 비교 테스트는 pytest.approx(기대값, abs=0.01)을 사용한다.
   e. POST /analyze 에러 경로에서 HTTPException을 던지지 않고
      TemplateResponse(status_code=400)로 재렌더한다.
   f. samples/sample_ocr_texts.json은 docs/SAMPLE_DATA_SPEC.md의 JSON 블록을
      문자 그대로 복사한다.
   g. vendor 추출 제외 규칙: 빈 줄, "["로 시작하는 줄, ":" 포함 줄.
   h. Excel 테스트는 export(result, output_dir=tmp_path)로 호출한다.

Acceptance criteria:
- pytest 43개 전체 통과 (10초 이내, 네트워크 0건).
- python run.py로 입력→분석→Excel 다운로드 완주.

Test command: pytest -q

Do not do:
- 이 시점에 DB/인증/Storage 코드를 미리 넣지 않는다. Phase 0은 순수 로컬로 완성한다.
```

---

```text
Ticket ID: P1-T2
Goal: DB 기반을 마련한다 — SQLModel 테이블, 세션 관리, Alembic 마이그레이션.

Files to create or modify:
- requirements.txt (추가: sqlmodel, alembic, passlib[bcrypt], itsdangerous, boto3, psycopg[binary])
- app/config.py (설정 확장)
- app/db.py
- app/db_models.py
- alembic.ini, alembic/ (init 산출물), alembic/versions/0001_*.py
- .env.example (키 추가)

Detailed instructions:
1. app/config.py Settings에 추가 (전부 기본값 있음 — .env 없이 로컬 동작):
   database_url: str = "sqlite:///./app.db"
   secret_key: str  # required environment variable
   invite_code: str  # required environment variable
   storage_backend: str = "local"        # "local" | "s3"
   storage_local_dir: str = "./storage"
   s3_endpoint_url / s3_bucket / s3_access_key_id / s3_secret_access_key: str | None = None
   job_daily_limit: int = 20
   max_upload_bytes: int = 1_000_000
2. app/db.py: create_engine(settings.database_url), get_session() 의존성
   (yield 방식). SQLite일 때만 connect_args={"check_same_thread": False}.
3. app/db_models.py — SQLModel 테이블 2개:
   - User: id int PK, email str (unique, index), password_hash str,
     is_admin bool = False, is_active bool = True, created_at datetime (UTC)
   - AnalysisJob: id int PK, user_id int FK(user.id, index),
     status str = "completed" — 허용값 4종("pending"|"processing"|"completed"|"failed")을
     타입으로 예약하되, Phase 1의 동기 처리에서는 "completed"/"failed"만 실제 기록한다
     (pending/processing은 Phase 2 비동기 도입 시 사용),
     source_type str ("text"|"file"), original_filename str | None,
     raw_text str (TEXT), result_json str (TEXT, VoucherAnalysisResult의
     model_dump_json 저장), error_message str | None,
     excel_object_key str | None, created_at datetime (UTC, index)
4. Alembic 초기화: alembic init alembic 후 env.py가 SQLModel.metadata를
   target_metadata로 사용하고 settings.database_url을 읽도록 수정.
   초기 마이그레이션 1개 생성 (두 테이블).
5. 기존 Pydantic 파이프라인 모델(app/models.py)은 건드리지 않는다 —
   DB 모델과 API 모델을 분리 유지한다.

Acceptance criteria:
- alembic upgrade head 실행 시 SQLite에 user, analysisjob 테이블 생성.
- python -c "from app.db_models import User, AnalysisJob" 성공.
- 기존 pytest 43개가 여전히 통과한다 (파이프라인 무영향).

Test command: alembic upgrade head && pytest -q

Do not do:
- 조직/팀/멀티테넌시 테이블 추가 금지.
- soft delete, 감사 로그 테이블 등 Phase 1 범위 밖 스키마 금지.
```

---

```text
Ticket ID: P1-T3
Goal: 초대코드 기반 가입과 세션 로그인을 구현한다.

Files to create or modify:
- app/auth.py
- app/main.py (SessionMiddleware 등록, 라우트 추가)
- app/templates/signup.html, app/templates/login.html
- app/templates/base.html (로그인 상태별 네비게이션: Dashboard / 새 분석 / 로그아웃)

Detailed instructions:
1. app/auth.py:
   - hash_password / verify_password: passlib CryptContext(schemes=["bcrypt"]).
   - get_current_user(request, session) -> User | None:
     request.session["user_id"]로 DB 조회. is_active=False면 None 취급.
   - require_user 의존성: 미로그인 시 RedirectResponse("/login", 303)을
     발생시키는 예외 처리 (커스텀 예외 + 핸들러 또는 의존성 내 처리).
   - require_admin 의존성: is_admin이 아니면 403.
2. main.py에 SessionMiddleware(secret_key=settings.secret_key,
   https_only는 프로덕션에서 True — 환경변수 APP_ENV=="prod"일 때) 등록.
3. 라우트:
   - GET/POST /signup: email, password(8자 이상), invite_code 폼.
     invite_code != settings.invite_code면 400 재렌더 "초대코드가 올바르지 않습니다".
     이메일 중복이면 400 재렌더. 성공 시 세션 로그인 후 /dashboard로 303.
   - GET/POST /login: 실패(없는 이메일/틀린 비밀번호/비활성 계정) 모두 동일 메시지
     "이메일 또는 비밀번호가 올바르지 않습니다"로 400 재렌더 (계정 존재 노출 금지).
   - POST /logout: 세션 클리어 후 /login으로 303.
   - GET /: 로그인 상태면 /dashboard로, 아니면 /login으로 303.
4. 최초 관리자: 환경변수가 아니라 CLI 스크립트 scripts/create_admin.py
   (email, password 인자로 받아 is_admin=True 사용자 생성)로 처리.

Acceptance criteria:
- 초대코드 불일치 가입 거부, 정상 가입 → 자동 로그인 → /dashboard 이동.
- 로그아웃 후 /dashboard 접근 시 /login 리다이렉트.
- 비밀번호가 DB에 평문으로 저장되지 않는다 (bcrypt 해시 확인).

Test command: pytest tests/test_auth.py -q  (P1-T11에서 작성 — 이 시점에는 수동 확인 + python -c "from app.auth import hash_password, verify_password; assert verify_password('x'*8, hash_password('x'*8))")

Do not do:
- 이메일 인증, 비밀번호 재설정, OAuth 소셜 로그인 구현 금지 (베타는 관리자 수동 대응).
- JWT 발급 금지 — 세션 쿠키만 사용한다.
```

---

```text
Ticket ID: P1-T4
Goal: 분석 Job을 생성·저장한다 (텍스트 입력, 동기 처리).

Files to create or modify:
- app/services/job_service.py
- app/main.py (라우트)
- app/templates/job_new.html (Phase 0 index.html 개편)

Detailed instructions:
1. app/services/job_service.py (FastAPI import 금지 — session과 값만 받는다):
   - create_job(session, user_id, raw_text, source_type="text",
     original_filename=None) -> AnalysisJob:
     analyzer.analyze(raw_text) 실행 → 성공 시 status="completed",
     result_json=result.model_dump_json() 저장.
     analyze가 ValueError 외 예외를 던지면 status="failed",
     error_message=str(exc) (원문 미포함, 예외 메시지만)로 저장하고 예외를 삼킨다.
     빈 raw_text는 ValueError 그대로 전파 (라우트에서 400 재렌더).
   - get_job_for_user(session, job_id, user) -> AnalysisJob | None:
     user.is_admin이면 id만으로, 아니면 id AND user_id로 조회. 없으면 None.
   - list_jobs(session, user_id, limit=50) -> list[AnalysisJob] (created_at 내림차순).
   - count_jobs_today(session, user_id) -> int (UTC 오늘 00:00 이후).
2. 라우트 (모두 require_user):
   - GET /jobs/new: textarea + 샘플 링크(GET /jobs/new?sample=id — Phase 0 방식 유지).
   - POST /jobs: form raw_text → create_job → GET /jobs/{id}로 303 리다이렉트
     (Post/Redirect/Get — 새로고침 중복 생성 방지). 빈 입력은 400 재렌더.
3. Phase 0의 익명 POST /analyze, POST /export 라우트는 제거한다
   (해당 test_app.py 테스트는 P1-T11에서 인증 버전으로 대체).

Acceptance criteria:
- 로그인 사용자가 샘플 1로 Job 생성 → DB에 행 저장, result_json에
  "복리후생비" 포함, 303 → /jobs/{id}.
- 의미 없는 텍스트도 Job이 completed로 저장된다 (미분류/검증불가 결과).

Test command: pytest -q  (Phase 0 로직 테스트 회귀 확인; 라우트 테스트는 P1-T11)

Do not do:
- 큐/백그라운드 태스크 도입 금지 — 요청 내 동기 실행.
- Job 수정(재분석) 기능 금지 — 생성/조회/삭제만.
```

---

```text
Ticket ID: P1-T5
Goal: Storage 추상화 계층과 .txt 파일 업로드를 구현한다.

Files to create or modify:
- app/storage.py
- app/main.py (POST /jobs 확장)
- app/templates/job_new.html (파일 input 추가)

Detailed instructions:
1. app/storage.py:
   - class StorageBackend(ABC): save(key: str, data: bytes) -> None,
     load(key: str) -> bytes, delete(key: str) -> None.
   - class LocalStorage(StorageBackend): settings.storage_local_dir 아래에
     key 경로로 저장. 디렉터리 자동 생성. key에 ".." 포함 시 ValueError.
   - class S3Storage(StorageBackend): boto3 client(endpoint_url=...,
     aws_access_key_id=..., aws_secret_access_key=...)로 put/get/delete_object.
     boto3 import는 클래스 내부에서 lazy import.
   - get_storage(settings) -> StorageBackend 팩토리.
2. POST /jobs 확장: multipart로 file 필드(선택) 수용.
   - 파일이 있으면: 확장자 .txt만 허용(아니면 400 재렌더 "txt 파일만 업로드 가능"),
     크기 > settings.max_upload_bytes면 400 재렌더.
     내용 디코딩: utf-8 시도 → 실패 시 cp949 시도 → 둘 다 실패면 400 재렌더.
     디코딩된 텍스트를 raw_text로 사용, source_type="file",
     original_filename 저장.
   - Job 생성 후 원본 파일을 storage key
     "users/{user_id}/jobs/{job_id}/source.txt"에 저장한다.
   - raw_text와 file이 둘 다 비어 있으면 400 재렌더.
3. 파일명은 storage key에 사용하지 않는다 (경로 조작 방지) —
   original_filename은 DB 표시용으로만.

Acceptance criteria:
- .txt 업로드로 Job 생성 성공, storage 디렉터리에 source.txt 존재.
- .png 업로드 시 400 + 안내 메시지, 서버 생존.
- STORAGE_BACKEND 기본값 local로 자격증명 없이 동작.

Test command: pytest -q

Do not do:
- 이미지/PDF 업로드 허용 금지 (OCR 없음 — Phase 2).
- 공개 URL, presigned URL 발급 금지 — 파일 접근은 항상 앱 경유.
- S3Storage에 대한 실 네트워크 테스트 작성 금지.
```

---

```text
Ticket ID: P1-T6
Goal: 사용자 Dashboard — 내 Job 목록 화면.

Files to create or modify:
- app/main.py (GET /dashboard)
- app/templates/dashboard.html

Detailed instructions:
1. GET /dashboard (require_user): list_jobs(user_id, limit=50) 결과를 표로 렌더.
   컬럼: 생성일시(YYYY-MM-DD HH:MM), 유형(텍스트/파일), 거래처
   (result_json에서 vendor_name — 파싱 실패/failed Job은 "-"),
   합계금액, 검증결과 배지(valid/mismatch/unverifiable), 상태, 상세 링크.
2. result_json 파싱은 템플릿이 아니라 라우트에서 수행해 표시용 dict 리스트로 넘긴다.
   json.loads 실패 시 해당 행은 "-" 처리 (예외 전파 금지).
3. Job이 0건이면 "아직 분석 이력이 없습니다" + 새 분석 버튼.
4. 상단에 "새 분석" 버튼 (GET /jobs/new).

Acceptance criteria:
- Job 3건 생성 후 /dashboard에 3행이 최신순으로 보인다.
- 다른 사용자의 Job은 보이지 않는다.

Test command: pytest -q

Do not do:
- 검색/필터/정렬 UI, 페이지네이션 위젯 금지 (최근 50건 고정).
```

---

```text
Ticket ID: P1-T7
Goal: Job Detail 화면 — 저장된 분석 결과 표시.

Files to create or modify:
- app/main.py (GET /jobs/{job_id})
- app/templates/job_detail.html (Phase 0 result.html 개편)

Detailed instructions:
1. GET /jobs/{job_id} (require_user): get_job_for_user로 조회, None이면 404
   (존재하지만 남의 것이어도 404 — 존재 여부 노출 금지).
2. result_json을 VoucherAnalysisResult로 복원해 Phase 0 result.html의
   6개 섹션(원본 텍스트, 추출 JSON, 추천 계정, 검증, 전표, Excel 버튼)을 렌더.
   status=="failed"면 error_message와 원본 텍스트만 표시.
3. Excel 버튼: GET /jobs/{job_id}/excel 링크 (P1-T8에서 구현).
4. 삭제 버튼: POST /jobs/{job_id}/delete 폼 (P1-T10에서 구현) —
   이 티켓에서는 버튼 자리만 만들어도 된다 (미구현 라우트 링크 금지,
   버튼은 P1-T10에서 추가해도 무방).

Acceptance criteria:
- 본인 Job 상세가 Phase 0 결과 화면과 동일한 정보로 표시된다.
- 존재하지 않는 id, 타인의 id 모두 404.

Test command: pytest -q

Do not do:
- 결과 수정/재실행 UI 금지.
```

---

```text
Ticket ID: P1-T8
Goal: Excel을 Storage에 저장하고 권한 검증 후 다운로드를 제공한다.

Files to create or modify:
- app/services/excel_exporter.py (리팩터)
- app/main.py (GET /jobs/{job_id}/excel)

Detailed instructions:
1. ExcelExporter 리팩터:
   - export_bytes(result: VoucherAnalysisResult) -> bytes (BytesIO 사용, 신규 핵심).
   - 기존 export(result, output_dir) -> str은 export_bytes를 호출해 파일로
     쓰는 얇은 래퍼로 유지 (Phase 0 테스트 호환).
2. GET /jobs/{job_id}/excel (require_user + 소유권 검증, 위반 시 404):
   - job.excel_object_key가 없으면: result_json 복원 → export_bytes →
     storage.save("users/{user_id}/jobs/{job_id}/voucher.xlsx", bytes) →
     excel_object_key 저장(커밋).
   - storage.load(key) 결과를 StreamingResponse로 반환.
     filename은 "voucher_result_{job_id}.xlsx"
     (타임스탬프 대신 job_id — 결정적이고 테스트 가능).
   - status=="failed" Job이면 400 "실패한 작업은 내보낼 수 없습니다".
3. storage.load 실패(키 유실) 시 재생성 1회 시도 후 그래도 실패면 500 JSON
   {"error": {"code": "EXPORT_FAILED", ...}}.

Acceptance criteria:
- 첫 다운로드 시 Storage에 파일 생성 + excel_object_key 기록,
  두 번째 다운로드는 재생성 없이 동일 파일 반환.
- 타인 Job의 /excel 접근 시 404.

Test command: pytest -q

Do not do:
- outputs/ 로컬 폴더를 프로덕션 경로로 사용 금지 (LocalStorage는 storage_local_dir 사용).
- presigned URL 방식 금지 — 앱이 직접 스트리밍한다.
```

---

```text
Ticket ID: P1-T9
Goal: 관리자 화면 — 사용자 관리.

Files to create or modify:
- app/main.py (GET /admin, POST /admin/users/{user_id}/toggle-active)
- app/templates/admin.html
- scripts/create_admin.py (P1-T3에서 미작성 시 여기서)

Detailed instructions:
1. GET /admin (require_admin): 사용자 목록 표 —
   email, 가입일, is_active, is_admin, Job 수(집계 쿼리), 활성/비활성 토글 버튼.
2. POST /admin/users/{user_id}/toggle-active (require_admin):
   is_active 반전 후 /admin으로 303. 자기 자신은 비활성화 불가 (400).
3. 비활성 사용자는 로그인 거부 + 기존 세션도 다음 요청에서 무효
   (get_current_user가 is_active 확인 — P1-T3에서 이미 구현됐는지 확인).
4. base.html 네비게이션에 관리자일 때만 "관리자" 링크 표시.

Acceptance criteria:
- 일반 사용자의 /admin 접근 403.
- 비활성화된 사용자는 로그인 불가, 기존 세션으로도 접근 불가.
- 관리자가 자신을 비활성화하려 하면 400.

Test command: pytest -q

Do not do:
- 사용자 삭제, 권한 편집(관리자 승격) UI 금지 — 활성/비활성 토글만.
- Job 내용 열람 기능을 관리자 화면에 추가하지 않는다 (개인정보 최소 접근 —
  필요 시 URL 직접 접근은 get_job_for_user의 admin 예외로 이미 가능).
```

---

```text
Ticket ID: P1-T10
Goal: 사용량 제한과 Job 삭제(파일 포함)를 구현한다.

Files to create or modify:
- app/main.py (POST /jobs 앞단 제한, POST /jobs/{job_id}/delete)
- app/services/job_service.py (delete_job)
- app/templates/job_new.html, job_detail.html, dashboard.html (버튼/안내)

Detailed instructions:
1. POST /jobs 처리 전: count_jobs_today(user_id) >= settings.job_daily_limit이면
   400 재렌더 "일일 분석 한도({limit}건)를 초과했습니다. 내일 다시 시도해 주세요."
2. delete_job(session, storage, job): DB 행 삭제 전에 관련 storage key 삭제 —
   excel_object_key와 source.txt("users/{uid}/jobs/{jid}/source.txt",
   source_type=="file"일 때). storage.delete가 없는 키로 실패해도 예외를 삼키고
   DB 삭제는 진행한다 (고아 파일보다 고아 행이 더 나쁨).
3. POST /jobs/{job_id}/delete (require_user + 소유권, 위반 404):
   delete_job 호출 후 /dashboard로 303. job_detail.html에 확인 문구가 있는
   삭제 폼 버튼 추가 (JS confirm 금지 — 단순 폼 제출).
4. job_new.html에 "오늘 사용량: n / limit" 표시.

Acceptance criteria:
- JOB_DAILY_LIMIT=2로 설정 시 3번째 생성이 400으로 거부된다.
- Job 삭제 후 dashboard에서 사라지고, storage의 excel/source 파일도 삭제된다.
- 타인 Job 삭제 시도 404.

Test command: pytest -q

Do not do:
- 시간당/월간 등 다중 윈도우 제한 금지 — 일일 1개 기준만.
- 휴지통/복구 기능 금지 — 즉시 하드 삭제.
```

---

```text
Ticket ID: P1-T11
Goal: Phase 1 전체에 대한 pytest 테스트를 작성한다.

Files to create or modify:
- tests/conftest.py (확장)
- tests/test_auth.py
- tests/test_jobs.py
- tests/test_access_control.py
- tests/test_limits_and_delete.py
- tests/test_admin.py
- tests/test_app.py (Phase 0의 익명 /analyze /export 테스트를 인증 버전으로 대체)

Detailed instructions:
1. conftest.py 픽스처:
   - 테스트 DB: sqlite in-memory + StaticPool, 테스트마다 테이블 생성/삭제.
     앱의 get_session 의존성을 오버라이드.
   - 테스트 Storage: LocalStorage(tmp_path)로 get_storage 오버라이드.
   - user_client / other_client / admin_client: 각각 가입+로그인된 TestClient
     (초대코드는 settings 기본값 사용).
2. 필수 테스트 (파일별):
   - test_auth.py: 초대코드 불일치 400 / 정상 가입 후 dashboard 접근 200 /
     틀린 비밀번호 400(동일 메시지) / 중복 이메일 400 / 로그아웃 후 리다이렉트 /
     비활성 계정 로그인 거부.
   - test_jobs.py: 텍스트 Job 생성→303→상세 200 / .txt 업로드 Job 생성 /
     .png 업로드 400 / 빈 입력 400 / 의미 없는 텍스트도 completed 저장 /
     dashboard에 본인 Job만 표시.
   - test_access_control.py: 미로그인 /dashboard·/jobs/new·/jobs/{id} →
     /login 리다이렉트 / A가 B의 Job 상세·excel·삭제 접근 → 404 /
     admin은 B의 Job 상세 접근 가능.
   - test_limits_and_delete.py: 한도 초과 400 / 삭제 후 목록·storage 정리 확인 /
     삭제 후 상세 404.
   - test_admin.py: 일반 사용자 /admin 403 / 토글 동작 / 자기 비활성화 400.
   - test_app.py: /health 200 유지, / 리다이렉트 분기.
3. Phase 0 로직 테스트(추출/추천/검증/전표/Excel)는 수정 없이 함께 통과해야 한다.
4. 외부 네트워크 0건, 전체 30초 이내.

Acceptance criteria:
- pytest 전체 통과 (Phase 0 로직 + Phase 1 신규).
- 권한 격리 테스트(test_access_control.py)가 모두 존재하고 통과한다.

Test command: pytest -q

Do not do:
- 실 Postgres/S3에 붙는 테스트 금지 — 전부 SQLite in-memory + LocalStorage.
- 테스트 통과를 위한 프로덕션 코드의 권한 검증 완화 금지.
```

---

```text
Ticket ID: P1-T12
Goal: 컨테이너 배포 설정과 배포 문서를 작성한다.

Files to create or modify:
- Dockerfile
- .dockerignore
- docs/DEPLOYMENT_PLAN.md
- .env.example (프로덕션 키 전체 반영)

Detailed instructions:
1. Dockerfile: python:3.12-slim 기반, requirements 설치, 앱 복사,
   CMD는 sh -c "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8080}"
   (Cloud Run이 PORT 환경변수 주입).
2. .dockerignore: .env, __pycache__, .pytest_cache, app.db, storage/, outputs/,
   tests/, docs/.
3. docs/DEPLOYMENT_PLAN.md 작성:
   - 환경변수 표 (이름/필수 여부/로컬 기본값/프로덕션 값 출처):
     DATABASE_URL(Supabase Postgres 연결 문자열), SECRET_KEY(무작위 생성),
     INVITE_CODE, STORAGE_BACKEND=s3, S3_ENDPOINT_URL/S3_BUCKET/키 2종(R2 또는
     Supabase Storage S3 모드), JOB_DAILY_LIMIT, APP_ENV=prod.
   - 사전 준비 체크리스트: Supabase 프로젝트 생성 → DATABASE_URL 확보,
     R2(또는 Supabase Storage) 비공개 버킷 생성 → S3 자격증명 확보.
   - 배포 절차: docker build → 로컬 컨테이너 스모크 테스트(/health) →
     gcloud run deploy 명령 예시 (env vars 지정, min-instances=0) →
     scripts/create_admin.py 실행 방법 (Cloud Run job 또는 로컬에서
     프로덕션 DATABASE_URL로 1회 실행).
   - 롤백: 이전 리비전으로 트래픽 전환 (gcloud run services update-traffic).
   - 로그 정책: raw_text·결과 원문을 로깅하지 않는다는 원칙 재명시.
4. https_only 세션 쿠키가 APP_ENV=prod에서 켜지는지 확인 (P1-T3 구현 검증).

Acceptance criteria:
- docker build 성공, docker run -e PORT=8080 로 /health 200 (SQLite+local storage
  기본값으로 컨테이너 단독 동작).
- DEPLOYMENT_PLAN.md만 보고 처음부터 배포 가능한 수준의 절차가 담겨 있다.

Test command: docker build -t receipt-beta . && docker run -d -p 8080:8080 receipt-beta && curl -f http://localhost:8080/health

Do not do:
- Kubernetes 매니페스트, Terraform, CI/CD 파이프라인 작성 금지.
- docker-compose로 Postgres/MinIO 로컬 스택 구성 금지 (SQLite+LocalStorage로 충분).
```

---

```text
Ticket ID: P1-T13
Goal: README와 문서를 Private Beta 기준으로 정리한다.

Files to create or modify:
- README.md
- docs/README_PORTFOLIO_MESSAGE.md (베타 서사 추가)

Detailed instructions:
1. README.md 재구성:
   - 서비스 소개 (Private Beta — 초대코드 필요) + Phase 로드맵 요약 표.
   - 아키텍처 다이어그램 (텍스트): 브라우저 → Cloud Run(FastAPI) →
     Supabase Postgres / S3 호환 Storage, 분석 파이프라인 5단계.
   - 로컬 개발 퀵스타트: pip install → alembic upgrade head → python run.py
     (SQLite + LocalStorage 기본값, API 키 불필요).
   - 테스트: pytest. 배포: docs/DEPLOYMENT_PLAN.md 링크.
   - 보안 요약: 사용자 격리, 비공개 Storage, bcrypt, 원문 미로깅.
   - 한계 명시: MockExtractor 기반(실 OCR/LLM은 Phase 2), 동기 처리, 소수 사용자 전제.
2. README_PORTFOLIO_MESSAGE.md에 "AX 엔지니어 전환" 서사 강화:
   설계→구현→테스트→클라우드 배포→운영(사용량 제한, 개인정보 고려)까지
   혼자 수행한 엔드투엔드 경험을 강조. 과장 금지 원칙 유지.

Acceptance criteria:
- README만 보고 신규 개발자가 로컬 실행과 테스트를 재현할 수 있다.
- README에 "실제 OCR/LLM 미연동(Mock 기반)" 한계가 명시돼 있다.

Test command: pytest -q

Do not do:
- 검증 불가한 성능/보안 인증 주장 금지.
- Phase 2·3 기능을 현재 기능처럼 서술 금지.
```
