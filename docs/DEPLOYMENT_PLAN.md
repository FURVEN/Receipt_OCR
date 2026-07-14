# Private Beta Deployment Plan

Google Cloud Run에 FastAPI 단일 컨테이너를 배포하고, Supabase Postgres와 S3 호환 비공개 Storage를 연결하는 절차다. 기본 배포는 동기 Mock 분석이며, Phase 2 OpenAI 문서 추출은 환경변수로 명시적으로 활성화한다.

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
| `EXTRACTOR_MODE` | 아니요 | `mock` | `openai`일 때만 외부 추출 활성화 |
| `OPENAI_API_KEY` | OpenAI 모드만 | 빈 값 | Secret Manager로 주입하는 OpenAI API 키 |
| `OPENAI_MODEL` | 아니요 | `gpt-5.6-sol` | Phase 2 승인 모델 |
| `OPENAI_TIMEOUT_SECONDS` | 아니요 | `45` | 동기 추출 요청 제한 시간(초) |

`SECRET_KEY`, DB 비밀번호, 초대코드, S3 키, `OPENAI_API_KEY`는 이미지나 저장소에 넣지 않는다. Cloud Run 환경변수 또는 Secret Manager 참조로 주입한다.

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

컨테이너 시작 명령은 먼저 `alembic upgrade head`를 실행한 뒤 Uvicorn을 시작한다. 기본 환경변수에서는 컨테이너 내부 SQLite와 LocalStorage를 쓰므로 `/health` 확인용이다. 이 데이터는 컨테이너 종료 시 보존되지 않는다.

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

```bash
gcloud run deploy receipt-beta \
  --image asia-northeast3-docker.pkg.dev/PROJECT_ID/receipt-beta/app:VERSION \
  --region asia-northeast3 \
  --platform managed \
  --allow-unauthenticated \
  --min-instances 0 \
  --max-instances 3 \
  --set-env-vars APP_ENV=prod,STORAGE_BACKEND=s3,JOB_DAILY_LIMIT=20,MAX_UPLOAD_BYTES=1000000,MAX_DOCUMENT_BYTES=10000000,EXTRACTOR_MODE=mock \
  --set-secrets DATABASE_URL=receipt-database-url:latest,SECRET_KEY=receipt-secret-key:latest,INVITE_CODE=receipt-invite-code:latest,S3_ENDPOINT_URL=receipt-s3-endpoint:latest,S3_BUCKET=receipt-s3-bucket:latest,S3_ACCESS_KEY_ID=receipt-s3-access-key:latest,S3_SECRET_ACCESS_KEY=receipt-s3-secret-key:latest
```

OpenAI 모드를 승인한 배포에서만 `EXTRACTOR_MODE=openai`, `OPENAI_MODEL=gpt-5.6-sol`을 환경변수에 추가하고 `OPENAI_API_KEY=receipt-openai-api-key:latest`를 Secret Manager 참조에 추가한다. 키가 없는 상태에서 모드만 켜도 서버는 시작되지만 이미지/PDF Job은 안전하게 실패한다.

Cloud Run 인증을 공개로 두는 이유는 애플리케이션의 초대코드·세션 로그인을 사용하기 때문이다. `/health` 외 기능 라우트는 앱 인증을 요구한다. `min-instances=0`으로 유휴 과금을 줄인다.

배포 후 확인한다.

```bash
curl -f https://SERVICE_URL/health
```

가입 → 로그인 → 텍스트/.txt Job → Dashboard → 상세 → Excel → 삭제까지 별도의 베타 계정으로 스모크 테스트한다. OpenAI 모드에서는 개인정보가 제거된 승인 샘플 이미지와 PDF를 각각 1건만 추가 확인한다. 다른 계정에서 해당 Job URL이 404인지도 확인한다.

## 6. 최초 관리자

관리자 생성 스크립트는 프로덕션 `DATABASE_URL`을 사용해 1회 실행한다. 보안상 DB가 외부 연결을 허용하지 않으면 동일 이미지로 Cloud Run Job을 만들고 인자를 전달한다.

```bash
DATABASE_URL="postgresql+psycopg://..." python scripts/create_admin.py admin@example.com STRONG_PASSWORD
```

Cloud Run Job을 쓸 때도 DB URL과 비밀번호를 셸 히스토리나 로그에 평문으로 남기지 말고 Secret Manager를 사용한다.

## 7. 마이그레이션과 롤백

컨테이너 시작 시 Alembic이 최신 마이그레이션을 적용한다. 새 스키마 배포 전에는 Supabase 백업 상태를 확인하고 하위 호환 마이그레이션을 우선한다. Phase 1에서는 `create_all`을 프로덕션 시작 경로에 사용하지 않는다.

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
- 로그에는 Job id, 상태, 처리 메타데이터만 남기고 `raw_text`와 추출 결과 원문을 기록하지 않는다.
- 실제 영수증에는 개인정보가 있을 수 있으므로 베타 사용자와 OpenAI 전송, 보존·삭제 정책을 사전에 합의한다.
- OpenAI 사용량과 비용 한도를 설정하고, 예상치 못한 증가 시 `EXTRACTOR_MODE=mock`으로 새 리비전을 배포한다.
