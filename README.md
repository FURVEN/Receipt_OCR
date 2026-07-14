# AI Receipt-to-Voucher Automation

영수증·전자세금계산서의 OCR 텍스트를 구조화하고 계정과목 추천, 금액 검증, 전표 초안, Excel 마감 파일까지 만드는 **초대 기반 Private Beta** 서비스입니다.

기본 설정은 API 키 없이 정규식 `MockExtractor`를 사용합니다. 운영 모드에서는 OCR과 LLM을 별도 Provider로 선택합니다. 현재 내장 후보는 CLOVA OCR과 한국어 경량 모델 HyperCLOVA X `HCX-DASH-002`이며, registry에 새 Provider를 등록해 어느 한쪽만 독립적으로 교체할 수 있습니다. 실제 회계·세무 검증 또는 ERP 기표 시스템이 아니며 사람의 검토가 필요한 Private Beta입니다.

## 주요 기능

- 초대코드 가입, bcrypt 비밀번호 해시, 서명된 세션 쿠키 로그인
- 텍스트 입력 또는 UTF-8/CP949 `.txt` 업로드를 통한 동기 분석
- CLOVA OCR 기반 PNG/JPEG/PDF 텍스트 인식(명시적 opt-in)
- HyperCLOVA X Function Calling 기반 회계 필드 구조화와 Pydantic 검증
- OCR/LLM 독립 Provider 설정·registry·Mock fallback
- 추출 → 계정과목 추천 → 금액 검증 → 3라인 전표 초안 → Excel 변환
- 사용자별 Dashboard·상세·다운로드·삭제와 타인 리소스 404 격리
- 비공개 Local/S3 호환 Storage, Excel 최초 생성 후 캐시
- 일일 분석 한도와 관리자 계정·승인자 역할 분리 관리
- 검증·fallback·Provider·원본 digest까지 묶은 불변 승인 Revision, 분리 승인/반려, 원문 없는 감사 이벤트
- 기본 비활성 ERP/RPA 어댑터와 네트워크 없는 앱 내부 dry-run·멱등 검증 기록
- durable 삭제 tombstone, 중단 분석/검증/삭제 안전 복구, Postgres 운영 게이트
- 삭제해도 줄지 않는 append-only 사용량 원장, 관리자 운영 Snapshot·안전한 감사 조회
- 기본 잠금된 미승인 데이터 보존 정리와 배포 전 DB/Storage deep preflight
- SQLite/Supabase Postgres 전환, Alembic 마이그레이션, Cloud Run 컨테이너 배포

## 분석 파이프라인

```text
텍스트/.txt ───────────────────────────────┐
이미지/PDF ──▶ OcrProvider ──▶ OCR 텍스트 ├─▶ LlmProvider ──▶ AccountRecommender ──▶ AmountValidator
                                           │
                         기본 Mock 모드 ───┘
                                                │
                                                ▼
                                  VoucherGenerator ──▶ ExcelExporter
```

서비스 구성은 다음과 같습니다.

```text
브라우저
  └─ FastAPI + Jinja2 (Cloud Run)
       ├─ SQLModel + Alembic ── SQLite / Supabase Postgres
       ├─ StorageBackend ────── LocalStorage / S3 호환 비공개 버킷
       └─ 순수 Python 분석 서비스
            ├─ OcrProvider: mock | clova | 추가 Provider
            ├─ LlmProvider: mock | hyperclova | 추가 Provider
            └─ ErpPostingAdapter: disabled | dry_run | 승인된 추가 Provider
```

## 로컬 실행

Python 3.12가 필요합니다.

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
alembic upgrade head
python run.py
```

브라우저에서 `http://127.0.0.1:8000`에 접속합니다. `.env`가 없어도 SQLite(`app.db`)와 LocalStorage(`storage/`)로 실행됩니다. 기본 초대코드는 개발용 `REDACTED_LEGACY_INVITE_CODE`이며 운영에서는 반드시 변경해야 합니다.

이미지/PDF와 한국어 LLM 구조화를 켜려면 `.env.example`을 `.env`로 복사해 Provider별 자격증명을 설정합니다. 두 Provider는 독립적이므로 OCR만 CLOVA로 사용하고 LLM은 Mock으로 두는 식의 조합도 가능합니다.

```dotenv
OCR_PROVIDER=clova
CLOVA_OCR_INVOKE_URL=https://your-domain.apigw.ntruss.com/.../infer
CLOVA_OCR_SECRET=your-ocr-secret
CLOVA_OCR_ALLOWED_HOSTS=your-domain.apigw.ntruss.com

LLM_PROVIDER=hyperclova
LLM_MODEL=HCX-DASH-002
CLOVA_STUDIO_API_KEY=your-studio-key
LLM_ALLOWED_HOSTS=clovastudio.stream.ntruss.com
```

LLM 호출이 실패하면 텍스트는 Mock 구조화기로 되돌아갑니다. 이미지/PDF는 OCR Provider가 없거나 실패하면 안전한 failed Job으로 남습니다. 새 구현은 `register_ocr_provider()` 또는 `register_llm_provider()`에 factory를 등록하고 환경변수의 Provider 이름을 바꾸는 방식으로 추가합니다. 확장 계약과 예시는 [`docs/PROVIDER_GUIDE.md`](docs/PROVIDER_GUIDE.md)에 정리했습니다.

승인·dry-run 흐름을 로컬에서 확인할 때만 `INTEGRATION_PROVIDER=dry_run`을 명시합니다. 기본값 `disabled`에서는 승인 후에도 외부 전송이 차단됩니다.

최초 관리자는 마이그레이션 후 생성합니다.

```bash
python scripts/create_admin.py admin@example.com
# 비밀번호는 getpass 프롬프트에서 입력합니다.
```

관리자와 업무 승인자는 기본적으로 분리됩니다. 관리자로 로그인해 사용자 관리 화면에서 별도의 활성 사용자에게 승인자 권한을 부여합니다.

마이그레이션 뒤 배포 의존성과 불변 트리거를 실제로 점검합니다. 출력은 component/status/code만 포함하며 설정 값이나 사용자 데이터를 표시하지 않습니다.

```bash
python scripts/preflight.py --json
```

관리자 화면의 `운영 현황`은 Runtime 종류, 누적 분석 시도, 현재 보관 건수, 최근 실패와 중단 상태를 분리해 보여줍니다. `보존 정리`는 기본적으로 미리보기만 가능하며, 승인 Revision이 없는 오래된 완료·실패 분석에만 적용됩니다. 실제 실행은 `RETENTION_PURGE_ENABLED=true`를 명시한 환경에서 관리자 확인 문구와 CSRF 검증을 모두 통과해야 합니다.

## 테스트

```bash
pytest -q
```

기본 테스트는 SQLite in-memory DB와 임시 LocalStorage, fake HTTP client를 사용하고 외부 socket 연결을 차단합니다. CI에서는 별도 Postgres service로 Alembic upgrade/downgrade, FK, row lock, append-only trigger도 확인합니다. Provider 요청 구조·교체·fallback과 추천·검증·전표·Excel 회귀 테스트, 인증·사용자 격리·사용량 제한·안전 삭제·승인/모의 검증 테스트를 함께 실행합니다.

## 샘플 결과

카페 영수증 샘플의 핵심 결과는 다음과 같습니다.

```text
입력: 스타벅스 강남점 / 커피, 샌드위치 / 공급가액 18,182 / 부가세 1,818 / 합계 20,000
추천: 복리후생비 (키워드 규칙)
검증: valid — 18,182 + 1,818 = 20,000
전표: 복리후생비 18,182 / 부가세대급금 1,818 / 미지급금 20,000
```

샘플 5종과 기대값의 단일 출처는 [`docs/SAMPLE_DATA_SPEC.md`](docs/SAMPLE_DATA_SPEC.md)입니다.

## 보안과 운영 원칙

- 모든 Job 조회·Excel·삭제 쿼리는 사용자 소유권을 확인하며 타인 리소스는 404로 응답합니다.
- Storage key는 서버가 생성하고 공개 URL이나 presigned URL을 발급하지 않습니다.
- 비밀번호는 bcrypt 해시만 저장하고, 운영 세션 쿠키는 `APP_ENV=prod`에서 Secure가 됩니다.
- 애플리케이션 로그에 영수증 원문이나 추출 결과 원문을 기록하지 않습니다.
- 기본 일일 한도는 20건(KST 자정 초기화)이며 Job을 삭제해도 append-only 사용량 원장은 줄지 않습니다. `.txt`는 1MB, 이미지/PDF는 10MB, 전체 요청은 12MB 제한이며 환경변수로 조정합니다.
- 외부 Provider 모드에서는 문서 또는 OCR 텍스트가 해당 서비스로 전송됩니다. 승인된 테스트 문서만 사용하고 개인정보·비용·보존 정책을 사전에 확인합니다.
- 승인 대상은 전표·검증·누락·fallback·Provider·원본 digest·검증 목적지를 SHA-256으로 함께 고정하고 요청자는 자신의 전표를 승인할 수 없습니다.
- ERP/RPA 전송은 기본적으로 비활성화되어 있으며, 현재 구현된 `dry_run`은 외부 네트워크를 사용하지 않습니다.
- 승인 이력이 생긴 Job은 삭제할 수 없고, 일반 삭제는 재시도 가능한 tombstone을 먼저 기록합니다. 중단 작업은 관리자 화면 또는 `python scripts/reconcile_stale.py`로 안전 상태에 수렴시킵니다.
- 보존 정리는 기본 90일·1회 50건·실행 비활성 상태입니다. 앱 정리는 현재 DB와 비공개 Storage에만 적용되며 클라우드 백업과 외부 OCR/LLM Provider 보존은 별도 정책으로 관리합니다.

## 배포

Docker 및 Google Cloud Run 배포, Supabase Postgres와 S3 호환 Storage 준비, 환경변수, 롤백 절차는 [`docs/DEPLOYMENT_PLAN.md`](docs/DEPLOYMENT_PLAN.md)를 따릅니다.

```bash
docker build -t receipt-beta .
docker volume create receipt-beta-data
docker run --rm -v receipt-beta-data:/app/data -e DATABASE_URL=sqlite:////app/data/app.db -e STORAGE_LOCAL_DIR=/app/data/storage receipt-beta alembic upgrade head
docker run --rm -p 8080:8080 -v receipt-beta-data:/app/data -e PORT=8080 -e DATABASE_URL=sqlite:////app/data/app.db -e STORAGE_LOCAL_DIR=/app/data/storage receipt-beta
```

## 단계별 범위

| 단계 | 상태 | 범위 |
|---|---|---|
| Phase 0 | 완료 | Mock 기반 로컬 분석 파이프라인 |
| Phase 1 | 완료 | 인증, DB, Storage, Dashboard, 관리자, 제한, Cloud Run 준비 |
| Phase 2 | 구현 | 교체형 OCR/LLM, CLOVA OCR, `HCX-DASH-002`, 이미지·PDF, Mock fallback |
| Phase 3 | 기반 구현 | 불변 전표 Revision, 승인/반려, 승인자 분리, 감사 이벤트 |
| Phase 4 | dry-run 구현 | 교체형 ERP/RPA 어댑터, 멱등 전송, reconciliation 경계 |
| Phase 5 | 구현 | 사용량 원장, 운영/감사 가시성, 보존 정리, deep preflight와 runtime CI |

Phase 3–4의 상세 범위는 [`docs/IMPLEMENTATION_TICKETS_PHASE3_4.md`](docs/IMPLEMENTATION_TICKETS_PHASE3_4.md), Phase 5는 [`docs/IMPLEMENTATION_TICKETS_PHASE5.md`](docs/IMPLEMENTATION_TICKETS_PHASE5.md), 실제 어댑터 확장 계약은 [`docs/INTEGRATION_GUIDE.md`](docs/INTEGRATION_GUIDE.md)에 있습니다. 실제 ERP/SAP/RPA 자격증명과 운영 네트워크 연결은 별도 보안 승인 전까지 포함하지 않습니다.

이 프로젝트는 RPA 개발 경험을 AI Automation/AX 엔지니어링으로 확장하는 포트폴리오입니다. 규칙 기반 AI 대체재의 한계를 숨기지 않으면서도, 분석 로직뿐 아니라 인증·데이터 격리·마이그레이션·Storage·테스트·배포·비용 통제까지 하나의 운영 가능한 흐름으로 설계한 데 의미가 있습니다.
