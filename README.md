# AI Receipt-to-Voucher Automation

영수증·전자세금계산서의 OCR 텍스트를 구조화하고 계정과목 추천, 금액 검증, 전표 초안, Excel 마감 파일까지 만드는 **초대 기반 Private Beta** 서비스입니다.

현재 버전은 실제 OCR·LLM 대신 정규식 `MockExtractor`를 사용합니다. 실제 회계·세무 검증 또는 ERP 기표 시스템이 아니며, 소수 사용자가 전체 자동화 흐름과 운영 구조를 검증하는 베타입니다.

## 주요 기능

- 초대코드 가입, bcrypt 비밀번호 해시, 서명된 세션 쿠키 로그인
- 텍스트 입력 또는 UTF-8/CP949 `.txt` 업로드를 통한 동기 분석
- 추출 → 계정과목 추천 → 금액 검증 → 3라인 전표 초안 → Excel 변환
- 사용자별 Dashboard·상세·다운로드·삭제와 타인 리소스 404 격리
- 비공개 Local/S3 호환 Storage, Excel 최초 생성 후 캐시
- 일일 분석 한도와 관리자 계정 활성/비활성 관리
- SQLite/Supabase Postgres 전환, Alembic 마이그레이션, Cloud Run 컨테이너 배포

## 분석 파이프라인

```text
OCR 텍스트/.txt
    │
    ▼
MockExtractor ──▶ AccountRecommender ──▶ AmountValidator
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
       └─ 순수 Python 분석 서비스 (외부 네트워크 호출 없음)
```

## 로컬 실행

Python 3.12가 필요합니다.

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
# Copy .env.example to .env and configure SECRET_KEY and INVITE_CODE first.
alembic upgrade head
python run.py
```

브라우저에서 `http://127.0.0.1:8000`에 접속합니다. `.env.example`을 `.env`로 복사한 후 무작위로 생성한 `SECRET_KEY`(32자 이상)와 `INVITE_CODE`(12자 이상)를 설정해야 실행됩니다. 예를 들어 `python -c "import secrets; print(secrets.token_urlsafe(48))"`로 각각 별도 값을 생성하세요. SQLite(`app.db`) 및 LocalStorage(`storage/`)는 기본 설정입니다. `.env`는 커밋하지 마세요.

최초 관리자는 마이그레이션 후 생성합니다.

```bash
python scripts/create_admin.py admin@example.com change-this-password
```

## 테스트

```bash
pytest -q
```

테스트는 SQLite in-memory DB와 임시 LocalStorage를 사용하며 Postgres, S3, OCR 또는 LLM 네트워크를 호출하지 않습니다. 추출·추천·검증·전표·Excel 회귀 테스트와 인증·사용자 격리·사용량 제한·삭제 테스트를 함께 실행합니다.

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
- 기본 일일 한도는 20건, 업로드 제한은 1MB이며 환경변수로 조정합니다.

## 배포

Docker 및 Google Cloud Run 배포, Supabase Postgres와 S3 호환 Storage 준비, 환경변수, 롤백 절차는 [`docs/DEPLOYMENT_PLAN.md`](docs/DEPLOYMENT_PLAN.md)를 따릅니다.

```bash
docker build -t receipt-beta .
docker run --rm -p 8080:8080 -e PORT=8080 receipt-beta
```

## 단계별 범위

| 단계 | 상태 | 범위 |
|---|---|---|
| Phase 0 | 완료 | Mock 기반 로컬 분석 파이프라인 |
| Phase 1 | 완료 | 인증, DB, Storage, Dashboard, 관리자, 제한, Cloud Run 준비 |
| Phase 2 | 미구현 | 실제 OCR/LLM, 이미지·PDF |
| Phase 3 | 미구현 | 승인, ERP/SAP, RPA 연동 |

이 프로젝트는 RPA 개발 경험을 AI Automation/AX 엔지니어링으로 확장하는 포트폴리오입니다. 규칙 기반 AI 대체재의 한계를 숨기지 않으면서도, 분석 로직뿐 아니라 인증·데이터 격리·마이그레이션·Storage·테스트·배포·비용 통제까지 하나의 운영 가능한 흐름으로 설계한 데 의미가 있습니다.
