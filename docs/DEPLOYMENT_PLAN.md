# Private Beta Deployment Plan

Google Cloud Run에 FastAPI 단일 컨테이너를 배포하고, Supabase Postgres와 S3 호환 비공개 Storage를 연결하는 절차다. 기본 배포는 동기 Mock 분석이며, Phase 2 OCR과 LLM Provider는 각각 환경변수로 명시적으로 활성화한다.

## 1. 환경변수

| 이름 | 운영 필수 | 로컬 기본값 | 운영 값 출처/설명 |
|---|---:|---|---|
| `APP_ENV` | 예 | `dev` | `prod`; Secure 세션 쿠키 활성화 |
| `DATABASE_URL` | 예 | `sqlite:///./app.db` | Supabase Postgres 직접 연결 문자열. `postgresql+psycopg://` 형식 권장 |
| `DB_POOL_SIZE` / `DB_MAX_OVERFLOW` | 아니요 | `5` / `5` | Postgres 인스턴스당 연결 풀 상한. Cloud Run 최대 인스턴스와 함께 DB 한도 이하로 계산 |
| `DB_POOL_TIMEOUT_SECONDS` / `DB_POOL_RECYCLE_SECONDS` | 아니요 | `10` / `300` | 풀 연결 대기 및 재사용 수명 제한 |
| `DB_CONNECT_TIMEOUT_SECONDS` | 아니요 | `5` | 새 Postgres TCP 연결 제한 시간(초, 최대 30) |
| `SECRET_KEY` | 예 | 개발용 문자열 | 32바이트 이상의 암호학적 난수. Secret Manager 사용 |
| `INVITE_CODE` | 예 | `REDACTED_LEGACY_INVITE_CODE` | 베타 사용자에게 별도 전달할 강한 값 |
| `STORAGE_BACKEND` | 예 | `local` | 운영은 `s3` |
| `STORAGE_LOCAL_DIR` | 아니요 | `./storage` | 로컬 전용 |
| `S3_ENDPOINT_URL` | 예 | 빈 값 | R2 또는 Supabase Storage S3 endpoint |
| `S3_BUCKET` | 예 | 빈 값 | 비공개 버킷 이름 |
| `S3_ACCESS_KEY_ID` | 예 | 빈 값 | Storage 자격증명 |
| `S3_SECRET_ACCESS_KEY` | 예 | 빈 값 | Storage 자격증명 |
| `S3_CONNECT_TIMEOUT_SECONDS` / `S3_READ_TIMEOUT_SECONDS` | 아니요 | `3` / `10` | Storage 연결·응답 제한 시간 |
| `S3_RETRY_MAX_ATTEMPTS` | 아니요 | `3` | standard retry 총 시도 횟수 |
| `JOB_DAILY_LIMIT` | 아니요 | `20` | 사용자당 `BUSINESS_TIMEZONE` 자정 기준 분석 시도 한도. 삭제해도 복원되지 않음 |
| `DATA_RETENTION_DAYS` | 아니요 | `90` | 승인 Revision 없는 완료·실패 분석의 보존 미리보기 기준 |
| `RETENTION_BATCH_SIZE` | 아니요 | `50` | 관리자 1회 정리 상한(최대 100) |
| `RETENTION_PURGE_ENABLED` | 아니요 | `false` | 보존 정리 실행 잠금. 운영 검토 전에는 false 유지 |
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

S3 한 작업의 `(connect timeout + read timeout) × 총 시도 횟수`는 설정 검증에서 45초 이하로 제한된다. deep preflight의 Head/Put/Get/Delete 전체가 5분 Job 제한 안에 끝나도록 기본값 `3 + 10`, 3회를 유지하고 임의로 동시에 늘리지 않는다.

## 2. 사전 준비

1. Supabase 프로젝트를 만들고 Postgres 연결 문자열을 확보한다.
2. Cloud Run에서 접근 가능한 연결 방식과 TLS 요구사항을 확인한다. 무료 티어의 연결/저장 용량 한도와 사용량 알림을 설정한다.
3. Cloudflare R2 또는 Supabase Storage에서 비공개 버킷을 만든다. 공개 읽기 정책을 켜지 않는다.
4. S3 endpoint와 전용 access key/secret을 발급한다. readiness의 bucket 확인을 위한 `ListBucket`(HeadBucket)과 전용 객체 prefix의 `GetObject`·`PutObject`·`DeleteObject`만 부여하고 공개 권한은 주지 않는다.
5. Google Cloud 프로젝트에서 Cloud Run, Artifact Registry, Secret Manager API를 활성화하고 `gcloud auth login`, `gcloud config set project PROJECT_ID`를 수행한다.
6. 전용 서비스 계정을 만들고 각 Secret에만 `Secret Manager Secret Accessor`를 부여한다. 기본 Compute 서비스 계정을 재사용하거나 프로젝트 전체 Secret 권한을 주지 않는다.

```bash
gcloud services enable run.googleapis.com artifactregistry.googleapis.com secretmanager.googleapis.com
gcloud iam service-accounts create receipt-beta-runtime \
  --display-name "Receipt Beta Cloud Run runtime"

RUNTIME_SA="receipt-beta-runtime@PROJECT_ID.iam.gserviceaccount.com"
for SECRET in receipt-database-url receipt-secret-key receipt-invite-code receipt-s3-endpoint receipt-s3-bucket receipt-s3-access-key receipt-s3-secret-key; do
  gcloud secrets add-iam-policy-binding "$SECRET" \
    --member "serviceAccount:$RUNTIME_SA" \
    --role roles/secretmanager.secretAccessor
done
```

Secret은 콘솔 또는 표준입력 기반 절차로 먼저 만들고 값을 셸 인자에 직접 넣지 않는다. 아래 `SECRET_VERSION`은 검증한 숫자 버전으로 바꾼다. 환경변수형 Secret에 `latest`를 쓰면 실행 시점에 서로 다른 값이 섞일 수 있으므로 배포 리비전마다 같은 숫자 버전을 고정한다. CLOVA를 활성화할 때는 OCR/LLM Secret에도 같은 방식으로 권한을 추가한다.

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

push가 끝나면 Artifact Registry에 기록된 digest를 확인하고 이후 모든 Job과 서비스에 같은 digest를 사용한다. `IMAGE_REF`는 tag가 아니라 `@sha256:` 형식이어야 한다.

```bash
IMAGE_REF="asia-northeast3-docker.pkg.dev/PROJECT_ID/receipt-beta/app@sha256:IMAGE_DIGEST"
RUNTIME_SA="receipt-beta-runtime@PROJECT_ID.iam.gserviceaccount.com"
```

## 5. Cloud Run 배포

시크릿은 Secret Manager로 연결한다. 아래 명령은 `IMAGE_REF`, `RUNTIME_SA`, `SECRET_VERSION`, `SERVICE_HOST`를 검증한 값으로 설정한 상태를 전제로 한다. `CANDIDATE_HOST`는 `candidate` traffic tag URL의 hostname이며 후보 서비스의 `ALLOWED_HOSTS`에는 `SERVICE_HOST,CANDIDATE_HOST` 둘 다 정확히 넣는다.

Phase 5 사용량 원장 마이그레이션은 기존 Job을 backfill하지만 구버전 애플리케이션은 이후 `UsageEvent`를 만들지 못한다. Phase 5 최초 전환은 짧은 점검 창을 공지하고 새 Job 유입을 중단한 뒤 migration → preflight → candidate 검증 → traffic 전환을 연속 수행한다. 기존 서비스가 공개 상태라면 migration 직전에 `allUsers` Invoker를 임시 회수하고, 새 리비전 검증이 끝난 뒤에만 복구한다. Phase 5 이후에도 0005 이전 애플리케이션으로 롤백하지 않는다.

```bash
gcloud run services remove-iam-policy-binding receipt-beta \
  --region asia-northeast3 \
  --member allUsers \
  --role roles/run.invoker
```

첫 배포라 서비스가 아직 없으면 위 명령만 생략한다.

먼저 애플리케이션과 동일한 이미지로 단일 마이그레이션 Job을 배포하고 완료를 기다린다. 서비스 인스턴스는 기동할 때 마이그레이션을 실행하지 않는다.

```bash
gcloud run jobs deploy receipt-beta-migrate \
  --image "$IMAGE_REF" \
  --region asia-northeast3 \
  --service-account "$RUNTIME_SA" \
  --command alembic \
  --args upgrade,head \
  --tasks 1 \
  --max-retries 0 \
  --task-timeout 5m \
  --set-env-vars APP_ENV=prod,STORAGE_BACKEND=s3,ALLOWED_HOSTS=SERVICE_HOST \
  --set-secrets DATABASE_URL=receipt-database-url:SECRET_VERSION,SECRET_KEY=receipt-secret-key:SECRET_VERSION,INVITE_CODE=receipt-invite-code:SECRET_VERSION,S3_BUCKET=receipt-s3-bucket:SECRET_VERSION,S3_ACCESS_KEY_ID=receipt-s3-access-key:SECRET_VERSION,S3_SECRET_ACCESS_KEY=receipt-s3-secret-key:SECRET_VERSION

gcloud run jobs execute receipt-beta-migrate --region asia-northeast3 --wait
```

마이그레이션 Job이 성공한 경우에만 다음 단계로 진행한다. 이 시점부터 새 Job 유입을 다시 열기 전까지 구버전 서비스에 트래픽을 보내지 않는다.

같은 이미지와 같은 DB/Storage 설정으로 deep preflight를 실행한다. 이 검사는 DB 연결, Alembic exact head, append-only trigger, Storage 읽기·쓰기·삭제, 역할 분리와 중단 상태를 확인하며 사용자 문서나 OCR/LLM/ERP 호출을 사용하지 않는다. JSON에 `fail`이 있거나 프로세스가 non-zero이면 배포를 중단한다.

```bash
gcloud run jobs deploy receipt-beta-preflight \
  --image "$IMAGE_REF" \
  --region asia-northeast3 \
  --service-account "$RUNTIME_SA" \
  --command python \
  --args scripts/preflight.py,--json \
  --tasks 1 \
  --max-retries 0 \
  --task-timeout 5m \
  --set-env-vars APP_ENV=prod,STORAGE_BACKEND=s3,ALLOWED_HOSTS=SERVICE_HOST,OCR_PROVIDER=mock,LLM_PROVIDER=mock,INTEGRATION_PROVIDER=disabled \
  --set-secrets DATABASE_URL=receipt-database-url:SECRET_VERSION,SECRET_KEY=receipt-secret-key:SECRET_VERSION,INVITE_CODE=receipt-invite-code:SECRET_VERSION,S3_ENDPOINT_URL=receipt-s3-endpoint:SECRET_VERSION,S3_BUCKET=receipt-s3-bucket:SECRET_VERSION,S3_ACCESS_KEY_ID=receipt-s3-access-key:SECRET_VERSION,S3_SECRET_ACCESS_KEY=receipt-s3-secret-key:SECRET_VERSION
```

Mock Provider 배포라면 그대로 실행한다.

```bash
gcloud run jobs execute receipt-beta-preflight --region asia-northeast3 --wait
```

CLOVA OCR/LLM을 활성화할 배포에서는 실행 전에 preflight Job에도 후보 서비스와 같은 Provider 설정과 같은 숫자 Secret 버전을 넣는다. preflight는 `Settings`의 URL·allowlist·자격증명 조합만 검증하고 실제 OCR/LLM 요청은 보내지 않는다.

```bash
gcloud run jobs update receipt-beta-preflight \
  --region asia-northeast3 \
  --update-env-vars OCR_PROVIDER=clova,LLM_PROVIDER=hyperclova,LLM_MODEL=HCX-DASH-002,CLOVA_OCR_ALLOWED_HOSTS=OCR_INVOKE_HOST,LLM_ALLOWED_HOSTS=clovastudio.stream.ntruss.com \
  --update-secrets CLOVA_OCR_INVOKE_URL=receipt-clova-ocr-url:SECRET_VERSION,CLOVA_OCR_SECRET=receipt-clova-ocr-secret:SECRET_VERSION,CLOVA_STUDIO_API_KEY=receipt-clova-studio-key:SECRET_VERSION

gcloud run jobs execute receipt-beta-preflight --region asia-northeast3 --wait
```

로컬 `python scripts/preflight.py --json`은 로컬 설정만 검사하므로 운영 배포 게이트를 대신하지 않는다. 운영 preflight Job은 서비스와 동일한 이미지 digest, DB, Storage, Provider 설정과 Secret Manager 버전을 사용해야 한다. Preflight가 성공한 경우에만 서비스 candidate 리비전을 배포한다.

```bash
gcloud run deploy receipt-beta \
  --image "$IMAGE_REF" \
  --region asia-northeast3 \
  --platform managed \
  --service-account "$RUNTIME_SA" \
  --no-allow-unauthenticated \
  --no-traffic \
  --tag candidate \
  --min-instances 0 \
  --max-instances 3 \
  --concurrency 4 \
  --timeout 120s \
  --set-env-vars "^@^APP_ENV=prod@STORAGE_BACKEND=s3@ALLOWED_HOSTS=SERVICE_HOST,CANDIDATE_HOST@JOB_DAILY_LIMIT=20@BUSINESS_TIMEZONE=Asia/Seoul@MAX_UPLOAD_BYTES=1000000@MAX_DOCUMENT_BYTES=10000000@MAX_REQUEST_BYTES=12000000@PROCESSING_STALE_MINUTES=15@OCR_PROVIDER=mock@LLM_PROVIDER=mock@INTEGRATION_PROVIDER=disabled@DATA_RETENTION_DAYS=90@RETENTION_BATCH_SIZE=50@RETENTION_PURGE_ENABLED=false" \
  --set-secrets DATABASE_URL=receipt-database-url:SECRET_VERSION,SECRET_KEY=receipt-secret-key:SECRET_VERSION,INVITE_CODE=receipt-invite-code:SECRET_VERSION,S3_ENDPOINT_URL=receipt-s3-endpoint:SECRET_VERSION,S3_BUCKET=receipt-s3-bucket:SECRET_VERSION,S3_ACCESS_KEY_ID=receipt-s3-access-key:SECRET_VERSION,S3_SECRET_ACCESS_KEY=receipt-s3-secret-key:SECRET_VERSION
```

CLOVA 조합을 승인한 배포에서는 위 서비스 명령에도 preflight와 동일한 `OCR_PROVIDER=clova`, `LLM_PROVIDER=hyperclova`, `LLM_MODEL`, allowlist와 세 가지 Secret 참조를 추가한다. OCR 또는 LLM은 한쪽만 활성화할 수 있지만 preflight와 candidate의 선택은 반드시 같아야 한다. OCR 자격증명이 없는 이미지/PDF Job은 안전하게 실패하고, LLM 호출 실패는 Mock 구조화기로 되돌아간다.

Phase 4 기반은 기본 `INTEGRATION_PROVIDER=disabled`로 배포한다. 네트워크 없는 승인/멱등 흐름을 검증하는 환경에만 `dry_run`을 사용하며 실제 ERP/RPA Provider는 별도 보안 승인과 sandbox 검증 전에는 등록하지 않는다.

candidate는 아직 트래픽과 공개 Invoker를 받지 않는다. 배포 출력에 표시된 tag URL을 `CANDIDATE_URL`로 지정하고 배포자 인증으로 `/health`와 `/ready`를 먼저 확인한다. 둘 다 성공한 경우에만 tag에 100% 트래픽을 보낸 뒤 공개 Invoker를 복구한다.

```bash
CANDIDATE_URL="https://CANDIDATE_HOST"
TOKEN="$(gcloud auth print-identity-token)"
curl -f -H "Authorization: Bearer $TOKEN" "$CANDIDATE_URL/health"
curl -f -H "Authorization: Bearer $TOKEN" "$CANDIDATE_URL/ready"

gcloud run services update-traffic receipt-beta \
  --region asia-northeast3 \
  --to-tags candidate=100
gcloud run services add-iam-policy-binding receipt-beta \
  --region asia-northeast3 \
  --member allUsers \
  --role roles/run.invoker

curl -f https://SERVICE_URL/health
curl -f https://SERVICE_URL/ready
```

Cloud Run을 최종 공개하는 이유는 애플리케이션의 초대코드·세션 로그인을 사용하기 때문이다. `/health` 외 기능 라우트는 앱 인증을 요구한다. `min-instances=0`으로 유휴 과금을 줄인다.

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

서비스 배포 전에 단일 Cloud Run migration Job이 Alembic을 최신 리비전으로 적용하고 deep preflight가 통과해야 한다. preflight의 `usage_ledger_complete`는 모든 Job에 append-only 사용량 이벤트가 있는지도 확인한다. 새 스키마 배포 전에는 Supabase 백업 상태를 확인하고 하위 호환 마이그레이션을 우선한다. 서비스 컨테이너와 프로덕션 시작 경로에서는 `create_all` 또는 자동 마이그레이션을 사용하지 않는다. 공개 `/ready` 응답은 내부 구성을 노출하지 않고 준비 여부와 안전 코드만 반환하며, 상세 Runtime·스키마 상태는 관리자 `운영 현황`과 preflight에서 확인한다.

문제가 생기면 이전 정상 리비전을 확인해 트래픽을 전환한다.

```bash
gcloud run revisions list --service receipt-beta --region asia-northeast3
gcloud run services update-traffic receipt-beta --region asia-northeast3 --to-revisions PREVIOUS_REVISION=100
```

스키마가 이미 변경되었다면 애플리케이션 롤백 호환성을 먼저 확인한다. 특히 0005 적용 후에는 `UsageEvent`를 기록하지 않는 Phase 4 이전 리비전으로 트래픽을 되돌리지 않는다. 호환 리비전이 없으면 candidate를 비공개 상태로 유지하고 수정 리비전을 배포한다. 데이터 손실 가능성이 있는 Alembic downgrade는 자동 실행하지 않는다.

## 8. 운영 점검

- Cloud Run, Supabase, Storage의 무료 티어/사용량 알림을 활성화한다.
- 일일 Job 한도와 `.txt` 1MB·문서 10MB 제한을 임의로 완화하지 않는다.
- 버킷 공개 설정과 자격증명 권한을 정기 점검한다.
- Job 삭제 시 source와 Excel 객체가 함께 삭제되는지 확인한다.
- 승인 요청과 모의 검증 전에 원본 digest 불일치가 차단되는지 승인된 비식별 샘플로 확인한다.
- 관리자 화면의 `중단 작업 안전 점검` 또는 동일 이미지의 `python scripts/reconcile_stale.py`를 운영 절차에 포함한다. 이 작업은 외부 전송을 재시도하지 않는다.
- 관리자 `운영 현황`에서 현재 보관 Job과 append-only 누적 시도, 최근 실패, 승인 대기, stale 상태를 확인한다. 원문·파일명·검토 의견은 이 화면에 표시되지 않는다.
- 보존 정리는 먼저 `RETENTION_PURGE_ENABLED=false`에서 미리보기와 백업 정책을 검토한다. 실행을 승인한 기간에만 true로 배포하고 관리자 화면에서 명시적으로 실행한 뒤 즉시 false로 되돌린다.
- 앱의 보존 정리는 현재 운영 DB와 비공개 Storage만 다룬다. Supabase/R2/Cloud Run 백업 및 로그, CLOVA OCR·LLM Provider의 사본과 보존 기간은 각 공급자 정책에서 별도로 확인한다.
- 로그에는 Job id, 상태, 처리 메타데이터만 남기고 `raw_text`와 추출 결과 원문을 기록하지 않는다.
- 실제 영수증에는 개인정보가 있을 수 있으므로 베타 사용자와 OCR 문서 전송, LLM 텍스트 전송, 보존·삭제 정책을 사전에 합의한다.
- CLOVA OCR 호출량과 HyperCLOVA X 토큰 비용 한도를 각각 설정한다. 예상치 못한 증가 시 `OCR_PROVIDER=mock`, `LLM_PROVIDER=mock`으로 새 리비전을 배포한다.
