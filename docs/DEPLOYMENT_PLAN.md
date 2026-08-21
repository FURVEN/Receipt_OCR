# Private Beta Deployment Plan

Google Cloud Run에 FastAPI 단일 컨테이너를 배포하고, Supabase Postgres와 S3 호환 비공개 Storage를 연결하는 절차다. 기본 배포는 동기 Mock 분석이며, Phase 2 OCR과 LLM Provider는 각각 환경변수로 명시적으로 활성화한다.

## 1. 환경변수

| 이름 | 운영 필수 | 로컬 기본값 | 운영 값 출처/설명 |
|---|---:|---|---|
| `APP_ENV` | 예 | `dev` | `prod`; Secure 세션 쿠키 활성화 |
| `DATABASE_URL` | 예 | `sqlite:///./app.db` | Supabase Postgres 직접 연결 문자열. `postgresql+psycopg://` 형식 권장 |
| `SECRET_KEY` | 예 | 개발용 문자열 | 32바이트 이상의 암호학적 난수. Secret Manager 사용 |
| `INVITE_CODE` | 예 | `REDACTED_LEGACY_INVITE_CODE` | 베타 사용자에게 별도 전달할 강한 값 |
| `STORAGE_BACKEND` | 예 | `local` | 운영은 `s3` |
| `STORAGE_LOCAL_DIR` | 아니요 | `./storage` | 로컬 전용 |
| `S3_ENDPOINT_URL` | 예 | 빈 값 | R2 또는 Supabase Storage S3 endpoint |
| `S3_BUCKET` | 예 | 빈 값 | 비공개 버킷 이름 |
| `S3_ACCESS_KEY_ID` | 예 | 빈 값 | Storage 자격증명 |
| `S3_SECRET_ACCESS_KEY` | 예 | 빈 값 | Storage 자격증명 |
| `JOB_DAILY_LIMIT` | 아니요 | `20` | 사용자당 UTC 일일 Job 한도 |
| `MAX_UPLOAD_BYTES` | 아니요 | `1000000` | `.txt` 업로드 최대 바이트 |
| `MAX_DOCUMENT_BYTES` | 아니요 | `10000000` | 이미지/PDF 업로드 최대 바이트 |
| `OCR_PROVIDER` | 아니요 | `mock` | `clova`일 때 CLOVA OCR 활성화 |
| `CLOVA_OCR_INVOKE_URL` | CLOVA OCR만 | 빈 값 | OCR Domain의 비공개 Invoke URL |
| `CLOVA_OCR_SECRET` | CLOVA OCR만 | 빈 값 | OCR Domain Secret Key |
| `OCR_TIMEOUT_SECONDS` | 아니요 | `45` | OCR 요청 제한 시간(초) |
| `LLM_PROVIDER` | 아니요 | `mock` | `hyperclova`일 때 CLOVA Studio 활성화 |
| `LLM_MODEL` | 아니요 | `HCX-DASH-002` | 한국어 경량 구조화 기본 모델 |
| `LLM_BASE_URL` | 아니요 | CLOVA Studio URL | Provider endpoint; 자체 호스팅 adapter 추가 시 별도 factory 권장 |
| `CLOVA_STUDIO_API_KEY` | HyperCLOVA만 | 빈 값 | CLOVA Studio API 키 |
| `LLM_TIMEOUT_SECONDS` | 아니요 | `30` | LLM 요청 제한 시간(초) |

`SECRET_KEY`, DB 비밀번호, 초대코드, S3 키, OCR/LLM 자격증명은 이미지나 저장소에 넣지 않는다. Cloud Run 환경변수 또는 Secret Manager 참조로 주입한다.

## 2. 사전 준비

1. Supabase 프로젝트를 만들고 Postgres 연결 문자열을 확보한다.
2. Cloud Run에서 접근 가능한 연결 방식과 TLS 요구사항을 확인한다. 무료 티어의 연결/저장 용량 한도와 사용량 알림을 설정한다.
3. Cloudflare R2 또는 Supabase Storage에서 비공개 버킷을 만든다. 공개 읽기 정책을 켜지 않는다.
4. S3 endpoint와 전용 access key/secret을 발급한다. 버킷 단위 최소 권한만 부여한다.
5. Google Cloud 프로젝트에서 Cloud Run과 Artifact Registry API를 활성화하고 `gcloud auth login`, `gcloud config set project PROJECT_ID`를 수행한다.

## 3. 로컬 컨테이너 스모크 테스트

```bash
docker build -t receipt-beta .
docker run --rm -p 8080:8080 -e PORT=8080 receipt-beta
curl -f http://localhost:8080/health
```

컨테이너 시작 명령은 Uvicorn만 실행한다. 스키마 변경은 서비스와 분리된 단일 migration Job으로 먼저 적용한다. 기본 환경변수에서는 컨테이너 내부 SQLite와 LocalStorage를 쓰므로 `/health` 확인용이며, 이 데이터는 컨테이너 종료 시 보존되지 않는다.

## 4. 이미지 게시

아래 값은 실제 프로젝트와 리전으로 바꾼다.

```bash
gcloud artifacts repositories create receipt-beta --repository-format=docker --location=asia-northeast3
gcloud auth configure-docker asia-northeast3-docker.pkg.dev
docker tag receipt-beta asia-northeast3-docker.pkg.dev/PROJECT_ID/receipt-beta/app:VERSION
docker push asia-northeast3-docker.pkg.dev/PROJECT_ID/receipt-beta/app:VERSION
```

## 5. Cloud Run 배포

시크릿 값은 가능하면 Secret Manager로 연결한다. 아래 명령은 구조 예시이며 값을 셸 히스토리에 직접 남기지 않는 방식으로 실행한다.

먼저 애플리케이션과 동일한 이미지로 단일 마이그레이션 Job을 배포하고 완료를 기다린다. 서비스 인스턴스는 기동할 때 마이그레이션을 실행하지 않는다.

```bash
gcloud run jobs deploy receipt-beta-migrate \
  --image asia-northeast3-docker.pkg.dev/PROJECT_ID/receipt-beta/app:VERSION \
  --region asia-northeast3 \
  --command alembic \
  --args upgrade,head \
  --tasks 1 \
  --max-retries 0 \
  --set-env-vars APP_ENV=prod,STORAGE_BACKEND=s3,ALLOWED_HOSTS=SERVICE_HOST \
  --set-secrets DATABASE_URL=receipt-database-url:latest,SECRET_KEY=receipt-secret-key:latest,INVITE_CODE=receipt-invite-code:latest,S3_BUCKET=receipt-s3-bucket:latest,S3_ACCESS_KEY_ID=receipt-s3-access-key:latest,S3_SECRET_ACCESS_KEY=receipt-s3-secret-key:latest

gcloud run jobs execute receipt-beta-migrate --region asia-northeast3 --wait
```

마이그레이션 Job이 성공한 경우에만 서비스 리비전을 배포한다.

```bash
gcloud run deploy receipt-beta \
  --image asia-northeast3-docker.pkg.dev/PROJECT_ID/receipt-beta/app:VERSION \
  --region asia-northeast3 \
  --platform managed \
  --allow-unauthenticated \
  --min-instances 0 \
  --max-instances 3 \
  --concurrency 4 \
  --timeout 120s \
  --set-env-vars APP_ENV=prod,STORAGE_BACKEND=s3,ALLOWED_HOSTS=SERVICE_HOST,JOB_DAILY_LIMIT=20,BUSINESS_TIMEZONE=Asia/Seoul,MAX_UPLOAD_BYTES=1000000,MAX_DOCUMENT_BYTES=10000000,MAX_REQUEST_BYTES=12000000,PROCESSING_STALE_MINUTES=15,OCR_PROVIDER=mock,LLM_PROVIDER=mock,INTEGRATION_PROVIDER=disabled \
  --set-secrets DATABASE_URL=receipt-database-url:latest,SECRET_KEY=receipt-secret-key:latest,INVITE_CODE=receipt-invite-code:latest,S3_ENDPOINT_URL=receipt-s3-endpoint:latest,S3_BUCKET=receipt-s3-bucket:latest,S3_ACCESS_KEY_ID=receipt-s3-access-key:latest,S3_SECRET_ACCESS_KEY=receipt-s3-secret-key:latest
```

CLOVA 조합을 승인한 배포에서 `OCR_PROVIDER=clova`, `LLM_PROVIDER=hyperclova`, `LLM_MODEL=HCX-DASH-002`, `CLOVA_OCR_ALLOWED_HOSTS=실제-invoke-host`, `LLM_ALLOWED_HOSTS=clovastudio.stream.ntruss.com`을 환경변수에 추가하고 `CLOVA_OCR_INVOKE_URL`, `CLOVA_OCR_SECRET`, `CLOVA_STUDIO_API_KEY`를 Secret Manager 참조로 주입한다. OCR 또는 LLM은 한쪽만 활성화할 수도 있다. OCR 자격증명이 없는 상태에서 이미지/PDF Job은 안전하게 실패하고, LLM 자격증명이 없거나 호출이 실패하면 Mock 구조화기로 되돌아간다.

Phase 4 기반은 기본 `INTEGRATION_PROVIDER=disabled`로 배포한다. 네트워크 없는 승인/멱등 흐름을 검증하는 환경에만 `dry_run`을 사용하며 실제 ERP/RPA Provider는 별도 보안 승인과 sandbox 검증 전에는 등록하지 않는다.

Cloud Run 인증을 공개로 두는 이유는 애플리케이션의 초대코드·세션 로그인을 사용하기 때문이다. `/health` 외 기능 라우트는 앱 인증을 요구한다. `min-instances=0`으로 유휴 과금을 줄인다.

배포 후 확인한다.

```bash
curl -f https://SERVICE_URL/health
curl -f https://SERVICE_URL/ready
```

가입 → 로그인 → 텍스트/.txt Job → Dashboard → 상세 → Excel → 삭제까지 별도의 베타 계정으로 스모크 테스트한다. 외부 Provider 모드에서는 개인정보가 제거된 승인 샘플 이미지와 PDF를 각각 1건만 추가 확인한다. 다른 계정에서 해당 Job URL이 404인지도 확인한다.

## 6. 최초 관리자

관리자 생성 스크립트는 프로덕션 `DATABASE_URL`을 사용해 1회 실행한다. 보안상 DB가 외부 연결을 허용하지 않으면 동일 이미지로 Cloud Run Job을 만들고 인자를 전달한다.

```bash
DATABASE_URL="postgresql+psycopg://..." python scripts/create_admin.py admin@example.com
# 비밀번호는 화면에 표시되지 않는 getpass 프롬프트에서 입력
```

Cloud Run Job을 쓸 때도 DB URL과 비밀번호를 셸 히스토리나 로그에 평문으로 남기지 말고 Secret Manager를 사용한다.

관리자 계정은 업무 승인자 권한을 자동으로 갖지 않는다. 최초 관리자로 로그인한 뒤 사용자 관리 화면에서 별도의 활성 사용자에게 승인자 권한을 부여한다. 권한 부여·회수는 감사 이벤트로 남는다.

## 7. 마이그레이션과 롤백

서비스 배포 전에 단일 Cloud Run migration Job이 Alembic을 최신 리비전으로 적용한다. 새 스키마 배포 전에는 Supabase 백업 상태를 확인하고 하위 호환 마이그레이션을 우선한다. 서비스 컨테이너와 프로덕션 시작 경로에서는 `create_all` 또는 자동 마이그레이션을 사용하지 않는다. `/ready`가 DB 연결, Alembic head 일치, Storage 접근을 모두 확인한 뒤에만 트래픽을 받게 한다.

문제가 생기면 이전 정상 리비전을 확인해 트래픽을 전환한다.

```bash
gcloud run revisions list --service receipt-beta --region asia-northeast3
gcloud run services update-traffic receipt-beta --region asia-northeast3 --to-revisions PREVIOUS_REVISION=100
```

스키마가 이미 변경되었다면 애플리케이션 롤백 호환성을 먼저 확인한다. 데이터 손실 가능성이 있는 Alembic downgrade는 자동 실행하지 않는다.

## 8. 운영 점검

- Cloud Run, Supabase, Storage의 무료 티어/사용량 알림을 활성화한다.
- 일일 Job 한도와 `.txt` 1MB·문서 10MB 제한을 임의로 완화하지 않는다.
- 버킷 공개 설정과 자격증명 권한을 정기 점검한다.
- Job 삭제 시 source와 Excel 객체가 함께 삭제되는지 확인한다.
- 승인 요청과 모의 검증 전에 원본 digest 불일치가 차단되는지 승인된 비식별 샘플로 확인한다.
- 관리자 화면의 `중단 작업 안전 점검` 또는 동일 이미지의 `python scripts/reconcile_stale.py`를 운영 절차에 포함한다. 이 작업은 외부 전송을 재시도하지 않는다.
- 로그에는 Job id, 상태, 처리 메타데이터만 남기고 `raw_text`와 추출 결과 원문을 기록하지 않는다.
- 실제 영수증에는 개인정보가 있을 수 있으므로 베타 사용자와 OCR 문서 전송, LLM 텍스트 전송, 보존·삭제 정책을 사전에 합의한다.
- CLOVA OCR 호출량과 HyperCLOVA X 토큰 비용 한도를 각각 설정한다. 예상치 못한 증가 시 `OCR_PROVIDER=mock`, `LLM_PROVIDER=mock`으로 새 리비전을 배포한다.
