# FINAL_HANDOVER.md — Codex 구현 전 최종 인계 문서

> 작성일: 2026-07-06. 본 문서는 지금까지의 모든 설계 프롬프트(로컬 MVP → Private Beta 전환)를 통합한 **최종 인계 문서**다.
> **이 문서와 다른 문서가 충돌하면 이 문서가 이긴다.** 세부 구현 명세는 각 절에서 지정한 참조 문서를 따른다.
> 이전의 "P1-T1 검토 반영 사항" 같은 보정 레이어는 본 문서의 티켓 정의에 병합되어 더 이상 별도로 존재하지 않는다.
>
> **2026-07-14 확장 주석:** 이 문서는 Phase 0~1 인계 기준으로 유지한다. 이후 사용자가 승인한 Phase 2~5 범위는 최신 `AGENTS.md`, `IMPLEMENTATION_TICKETS_PHASE2.md`, `IMPLEMENTATION_TICKETS_PHASE3_4.md`, `IMPLEMENTATION_TICKETS_PHASE5.md`가 본 문서의 "이번 구현 제외" 및 초기 Phase 1 티켓의 추가 스키마 금지 문구보다 우선한다.
> **2026-07-15 운영 보정:** B11의 시작 시 migration·CI 제외 지시는 폐기한다. 프로덕션 서비스 CMD는 Uvicorn만 실행하고, 동일 image digest의 단일 migration Job → 실제 설정 preflight Job → no-traffic candidate smoke → traffic 전환 순서를 사용한다. SQLite/Postgres/컨테이너 GitHub Actions gate는 Phase 5 완료 조건이다. 세부 명령은 `DEPLOYMENT_PLAN.md`가 기준이다.

---

## 1. 최종 결정사항

### 최종 프로젝트 목표

영수증·세금계산서 OCR 텍스트를 **구조화 → 계정과목 추천 → 금액 검증 → 전표 초안 → Excel 마감 파일**로 변환하는 서비스를, **소수 사용자 대상 클라우드 Private Beta**로 제공한다. Phase 0(로컬 프로토타입) → Phase 1(Private Beta) 순으로 구현하고, Phase 2(OCR/LLM)·Phase 3(RPA/ERP)은 이번 구현에서 제외한다. 성격은 RPA 개발자의 AI Automation/AX 전환 포트폴리오를 겸한다.

### 이번 구현(Phase 0 + 1)에 반드시 포함할 기능

1. 분석 파이프라인 5단계: MockExtractor(정규식) → AccountRecommender(키워드 룰 6종+미분류) → AmountValidator(공급가액+부가세=합계) → VoucherGenerator(3라인 분개) → ExcelExporter
2. 초대코드 기반 가입, 이메일+비밀번호 세션 로그인, 로그아웃
3. 분석 Job 생성(텍스트 입력 / .txt 업로드) — **동기 처리**, 결과 DB 저장
4. 사용자별 Dashboard(이력), Job 상세, Job 삭제(Storage 파일 포함)
5. Excel 생성 → 비공개 Storage 저장 → 권한 검증 후 다운로드
6. 관리자 화면(사용자 목록·Job 수·활성/비활성 토글), 일일 사용량 제한
7. pytest(로직 43개 + 인증/격리/제한), Dockerfile + Cloud Run 배포 절차

### 이번 구현에서 제외할 기능

실제 OCR/LLM API 호출, 이미지·PDF 업로드, 비동기 큐/워커, 이메일 인증·비밀번호 재설정·OAuth·JWT, 팀/조직 권한, ERP/SAP/RPA 연동, 승인 워크플로우, React/Vue/Next.js·HTMX, Kubernetes·마이크로서비스, 결제, CI/CD, 검색·필터·페이지네이션 UI, Job 재실행.

### 기존 로컬 MVP 설계에서 유지할 요소

- `app/services/` 5종 + `analyzer.py` 파이프라인 (변경 없이 Phase 1에 이식)
- `app/models.py` Pydantic 파이프라인 모델 7종 (DB 모델과 분리 유지)
- 샘플 5종(`docs/SAMPLE_DATA_SPEC.md` = 기대값 단일 출처)과 로직 테스트 43개
- "MockExtractor 기본, API 키 없이 전체 개발·테스트 가능" 원칙
- 서비스 계층에서 fastapi import 금지, 금액 전 구간 int, form+서버 렌더링 UI

### 기존 설계에서 폐기하거나 격하할 요소

- **폐기**: 익명 즉시 분석 흐름(`POST /analyze`, `POST /export` 익명 라우트 — Phase 1에서 제거), "하루 완성" 제약, `outputs/` 로컬 저장의 프로덕션 사용, 대변 계정의 현금 분기, index.html의 샘플 로딩 JavaScript
- **격하(Phase 0 한정으로만 유효)**: "DB 없음·무저장·로그인 없음" 원칙
- **격하(배경 참고용)**: 1차 설계 문서(PROJECT_BRIEF, DATA_MODEL, API_SPEC, FOLDER_STRUCTURE, TEST_PLAN 등 v1)

### Private Beta 설계에서 새로 추가된 요소

SQLModel+Alembic(User, AnalysisJob 테이블), 자체 세션 인증+초대코드, StorageBackend 인터페이스(LocalStorage/S3Storage), job_service(생성·조회·삭제·일일 집계), Dashboard/Job 상세/관리자 템플릿, 사용량 제한, Dockerfile+Cloud Run 배포, 보안 원칙(사용자 격리·404 정책·원문 미로깅).

---

## 2. 충돌 제거 — 최종 채택안

| # | 충돌 | 최종 채택안 |
|---|------|------------|
| 1 | "DB 없음" vs "작업 이력 저장 필요" | **DB 사용.** SQLModel+Alembic, 로컬 SQLite / 프로덕션 Supabase Postgres. "DB 없음"은 Phase 0 개발 단계의 임시 제약으로만 유효하며 최종 목표가 아니다. |
| 2 | "로그인 없음" vs "소수 사용자 로그인 필요" | **로그인 필수.** 초대코드 가입 + bcrypt + 세션 쿠키. Phase 1부터 `/health` 외 모든 기능 라우트는 인증 필요. 익명 분석 라우트는 Phase 1에서 제거한다. |
| 3 | "파일 저장 없음" vs "업로드/Excel 저장 필요" | **저장한다.** 업로드 원본(.txt)과 Excel을 비공개 Storage(`users/{uid}/jobs/{jid}/...`)에 저장. Phase 0의 `outputs/`는 로컬 개발 편의용으로만 남고 프로덕션 경로가 아니다. |
| 4 | "로컬 MVP" vs "클라우드 Private Beta" | **클라우드 Private Beta가 최종 목표.** 로컬 MVP는 Phase 0으로 격하 — 분석 로직 검증 단계이며 산출물(서비스 계층)은 그대로 Phase 1에 이식된다. 로컬 실행성 자체는 유지한다(SQLite+LocalStorage 기본값으로 `.env` 없이 개발 가능). |
| 5 | "하루 안에 완성" vs "단계별 확장 베타" | **단계별 확장 채택.** "하루 완성"은 Phase 0의 규모 감각으로만 계승(파이프라인 로직은 실제로 하루 분량). Phase 1은 주 단위 마일스톤. |
| 6 | (부수) 대변 계정 "법인카드 또는 미지급금" vs 단순화 | **항상 "미지급금" 고정.** 현금 분기 제거, 테스트 총 43개. |
| 7 | (부수) 샘플 로딩 방식: 인라인 JS vs 서버 렌더 | **JS 전면 금지.** `GET /jobs/new?sample={id}`(Phase 0에서는 `GET /?sample={id}`) 쿼리 파라미터로 서버가 textarea를 채운다. |
| 8 | (부수) v1 문서의 계정 룰(8계정·점수식) vs v2 룰(6계정+미분류·0.7/0.9) | **v2 채택.** `docs/SAMPLE_DATA_SPEC.md`와 T3 티켓 정의가 기준. v1 DATA_MODEL.md의 룰 표는 폐기. |

---

## 3. Phase별 구현 범위 확정

### Phase 0: Local Prototype

- **목적**: 분석 파이프라인 5단계 로직을 로컬에서 검증한다. API 비용 0원, 외부 의존 0개.
- **포함 기능**: 텍스트 입력 화면(샘플 5종 쿼리 파라미터 로딩), MockExtractor, AccountRecommender, AmountValidator, VoucherGenerator, ExcelExporter(outputs/), pytest 43개, 기본 README.
- **제외 기능**: DB, 인증, 파일 업로드, Storage, 관리자, 배포. (이 단계에 한해 무저장 허용)
- **완료 기준**: `.env` 없이 `python run.py` → 샘플 선택 → 분석 → Excel 다운로드 완주. `pytest -q` 43개 통과(10초 이내, 네트워크 0건). 금액 없는/의미 없는/빈 입력에도 서버 생존.
- **Codex 구현 티켓**: 본 문서 §5의 T0~T9.

### Phase 1: Private Beta

- **목적**: 초대받은 소수 사용자가 로그인해 분석을 실행하고 이력을 보관·조회·다운로드하는 클라우드 서비스.
- **포함 기능**: §1 "반드시 포함" 2~7번 전체 + 로컬(SQLite+LocalStorage) ↔ 프로덕션(Supabase Postgres+S3 호환) 전환 구성.
- **제외 기능**: §1 "제외할 기능" 전체. 특히 이미지 업로드(OCR이 없으므로 .txt만), 비동기 처리, 이메일 인증.
- **완료 기준**: 가입→로그인→Job 생성(텍스트/.txt)→Dashboard→상세→Excel 다운로드→삭제 완주 / 미로그인 리다이렉트·타인 리소스 404 / 일일 한도·계정 비활성화 동작 / pytest 전체 통과(네트워크 0건) / `docker build`+`/health` 성공 / DEPLOYMENT_PLAN.md만으로 Cloud Run 배포 재현 / 로그에 원문 미기록.
- **Codex 구현 티켓**: 본 문서 §5의 B1~B12.

### Phase 2: OCR/LLM Enhancement (이번 구현 제외)

- **목적**: Mock을 실제 AI로 교체해 추출 품질을 실사용 수준으로 올린다.
- **포함 기능**: Claude/OpenAI Vision 연동(추출기 인터페이스 뒤로), 실제 OCR API, 이미지·PDF 업로드, 세금계산서 PDF 파싱, 문서 유형별 프롬프트 분리, 추출 정확도 평가 하네스, 계정과목 추천 고도화, LLM 비용 계측·상한, (처리 시간 증가 시) 비동기 Job.
- **제외 기능**: ERP/RPA 연동, 조직 권한.
- **완료 기준(개요)**: 실제 영수증 이미지 → 구조화 성공, LLM 실패 시 Mock 폴백, 사용자별 API 비용 상한 동작.

### Phase 3: RPA/ERP Integration (장기)

- **목적**: 승인된 전표를 실제 시스템에 기표한다 — "AI가 판단하고 RPA가 실행한다".
- **포함 기능**: 승인 워크플로우, ERP/SAP 전표 입력 API 또는 RPA Bot 연동, 조직/팀 권한, 운영 모니터링·감사 로그.
- **제외 기능**: 그 외 전부 (그때 재설계).
- **완료 기준(개요)**: 승인된 전표가 대상 시스템에 자동 기표되고 결과가 Job에 기록된다.

---

## 4. 최종 폴더 구조 (Phase 0 + 1 통합)

FastAPI 단일 백엔드. `(P1)` 표기는 Phase 1에서 추가 — Phase 0에서는 만들지 않는다.

```
D:\AI_Native_Project\
├── app/
│   ├── main.py              # 앱 조립, 라우트, 미들웨어(P1: Session), 예외 핸들러
│   ├── config.py            # Settings — 환경변수 단일 진입점, 전 키 기본값 보유
│   ├── models.py            # 파이프라인 Pydantic 모델 7종
│   ├── db.py                # (P1) engine + get_session 의존성
│   ├── db_models.py         # (P1) SQLModel: User, AnalysisJob
│   ├── auth.py              # (P1) bcrypt, 세션, require_user / require_admin
│   ├── storage.py           # (P1) StorageBackend: LocalStorage / S3Storage
│   ├── services/            # 순수 Python — fastapi/starlette import 금지
│   │   ├── mock_extractor.py
│   │   ├── account_recommender.py
│   │   ├── amount_validator.py
│   │   ├── voucher_generator.py
│   │   ├── excel_exporter.py
│   │   ├── analyzer.py      # 파이프라인 오케스트레이터
│   │   └── job_service.py   # (P1) Job 생성·조회·삭제·일일 집계
│   ├── templates/           # base, index(→P1: job_new), result(→P1: job_detail)
│   │                        # (P1) login, signup, dashboard, admin
│   └── static/style.css
├── samples/sample_ocr_texts.json   # SAMPLE_DATA_SPEC.md와 문자 단위 일치
├── outputs/                 # Phase 0 로컬 Excel (gitignore)
├── storage/                 # (P1) LocalStorage 루트 (gitignore)
├── alembic/ + alembic.ini   # (P1) 마이그레이션
├── scripts/create_admin.py  # (P1) 최초 관리자 생성
├── tests/
├── docs/
├── Dockerfile               # (P1)
├── run.py / requirements.txt / .env.example / .gitignore / README.md
└── AGENTS.md
```

---

## 5. Codex 구현 순서 (최종 티켓)

Phase 0 = T0~T9 (세부 명세: `docs/IMPLEMENTATION_TICKETS.md` — 단, 본 표의 수정 사항이 우선).
Phase 1 = B1~B12 (세부 명세: `docs/IMPLEMENTATION_TICKETS_PHASE1.md`의 P1-T2~P1-T13과 동일 — ID만 재부여).
공통 규칙: 순서대로 구현, 각 티켓의 Test command 통과 전 다음 진행 금지, 모든 파일 I/O `encoding="utf-8"`.

### Phase 0

```text
Ticket ID: T0
Goal: FastAPI 프로젝트 골격 — API 키 없이 뜨는 서버.
Files to create or modify: app/(main.py, config.py, models.py, services/, templates/, static/), samples/sample_ocr_texts.json, outputs/.gitkeep, requirements.txt, .env.example, .gitignore, run.py, README.md
Detailed instructions: docs/IMPLEMENTATION_TICKETS.md T0을 따른다. samples JSON은 docs/SAMPLE_DATA_SPEC.md의 5개 블록을 문자 그대로 복사한다(재작성 금지).
Acceptance criteria: python run.py 기동(.env 없이), GET /health == {"status":"ok"}, 샘플 5건 로드.
Test command: python -c "from app.main import app, SAMPLES; assert len(SAMPLES) == 5"
Do not do: DB/인증/Storage 선구현 금지. 이후 티켓 로직 선구현 금지.
```

```text
Ticket ID: T1
Goal: 파이프라인 Pydantic 모델 7종 정의.
Files to create or modify: app/models.py
Detailed instructions: docs/IMPLEMENTATION_TICKETS.md T1을 따른다. 금액은 int, 모델에 로직 금지.
Acceptance criteria: 7종 import 성공, 잘못된 Literal 값에 ValidationError.
Test command: python -c "from app.models import OcrInput, ExtractedDocument, AccountRecommendation, AmountValidationResult, VoucherLine, VoucherDraft, VoucherAnalysisResult"
Do not do: DB/ORM 필드 추가 금지.
```

```text
Ticket ID: T2
Goal: MockExtractor — 정규식·키워드 기반 필드 추출.
Files to create or modify: app/services/mock_extractor.py
Detailed instructions: docs/IMPLEMENTATION_TICKETS.md T2를 따른다. vendor 제외 규칙 확정판: 빈 줄, "["로 시작하는 줄, ":"을 포함한 줄을 제외한 첫 줄 ("공급자:" 라벨이 있으면 그 값이 우선). 금액 파싱 실패는 None(0 아님).
Acceptance criteria: 샘플 5종의 expected와 일치, extract("")가 예외 없이 unknown/confidence 0.0.
Test command: python -c "from app.services.mock_extractor import MockExtractor, parse_amount, classify_document_type; assert parse_amount('₩20,000') == 20000"
Do not do: 외부 API 호출 금지. 추출 실패 시 예외 금지.
```

```text
Ticket ID: T3
Goal: 계정과목 추천기 — 키워드 룰 6종 + 미분류.
Files to create or modify: app/services/account_recommender.py
Detailed instructions: docs/IMPLEMENTATION_TICKETS.md T3을 따른다 (룰 테이블·0.7/0.9/0.3 점수·동률 시 정의 순서).
Acceptance criteria: 스타벅스→복리후생비, 택시→여비교통비, SaaS→지급수수료, 무매칭→미분류 0.3, None 필드 무예외.
Test command: python -c "from app.services.account_recommender import AccountRecommender, ACCOUNT_RULES; assert len(ACCOUNT_RULES) == 6"
Do not do: 룰 테이블 확장, ML/LLM 추론 금지.
```

```text
Ticket ID: T4
Goal: 금액 검증기 — valid / mismatch / unverifiable 3분기.
Files to create or modify: app/services/amount_validator.py
Detailed instructions: docs/IMPLEMENTATION_TICKETS.md T4를 따른다 (정확 일치, 오차 허용 없음).
Acceptance criteria: 18182+1818=20000→valid, 10000+1000 vs 12000→mismatch(차이 1000), vat None→unverifiable.
Test command: python -c "from app.services.amount_validator import AmountValidator"
Do not do: 부가세율 검증 등 추가 회계 규칙 금지.
```

```text
Ticket ID: T5
Goal: 전표 초안 생성기 — 3라인 분개.
Files to create or modify: app/services/voucher_generator.py
Detailed instructions: docs/IMPLEMENTATION_TICKETS.md T5를 따르되 수정 1건: 대변 계정은 결제수단과 무관하게 항상 "미지급금"으로 고정한다. 현금 분기를 구현하지 않는다.
Acceptance criteria: 샘플 1 → 3라인(복리후생비 18182/부가세대급금 1818/미지급금 20000), 차대 합계 일치. vat=0이면 2라인.
Test command: python -c "from app.services.voucher_generator import VoucherGenerator"
Do not do: 현금/카드 분기, 계정코드 체계, 금액 임의 보정 금지.
```

```text
Ticket ID: T6
Goal: 입력·결과 화면 + analyzer 파이프라인 연결.
Files to create or modify: app/services/analyzer.py, app/main.py, app/templates/(index.html, result.html), app/static/style.css
Detailed instructions: docs/IMPLEMENTATION_TICKETS.md T6을 따르되 수정 2건: ① JavaScript 전면 금지 — 샘플 불러오기는 GET /?sample={id} 쿼리 파라미터로 서버가 textarea 초기값을 채운다. ② 에러 경로는 HTTPException 금지, TemplateResponse(status_code=400) 재렌더.
Acceptance criteria: 샘플 선택→분석→6개 섹션 결과 완주. 빈 입력 400 재렌더, "asdf" 입력도 200 렌더.
Test command: python -c "from app.services.analyzer import analyze; assert analyze('[영수증]\n스타벅스 강남점\n거래일자: 2026-07-01\n품목: 커피\n공급가액: 18,182\n부가세: 1,818\n합계금액: 20,000\n결제수단: 법인카드').validation.status == 'valid'"
Do not do: JS·외부 프레임워크(CDN 포함) 금지.
```

```text
Ticket ID: T7
Goal: Excel 내보내기 + 다운로드 라우트.
Files to create or modify: app/services/excel_exporter.py, app/main.py
Detailed instructions: docs/IMPLEMENTATION_TICKETS.md T7을 따른다 ("전표마감" 시트, 헤더 11열, voucher_result_YYYYMMDD_HHMMSS.xlsx, outputs/).
Acceptance criteria: 다운로드 동작, outputs/에 파일 생성, 재로딩 시 헤더 11개+데이터 1행.
Test command: python -c "from app.services.excel_exporter import ExcelExporter"
Do not do: outputs/ 외 경로 쓰기, 차트/서식 확장 금지.
```

```text
Ticket ID: T8
Goal: pytest 43개 작성.
Files to create or modify: tests/ 전체
Detailed instructions: docs/TEST_CASES.md의 테스트를 이름 그대로 구현하되 수정 2건: ① test_credit_account_cash는 제외한다(총 43개). ② float 비교는 전부 pytest.approx(기대값, abs=0.01). Excel 테스트는 export(result, output_dir=tmp_path).
Acceptance criteria: pytest 43개 통과, 10초 이내, 네트워크 0건.
Test command: pytest -q
Do not do: 테스트 통과를 위한 규칙 변경 금지(충돌 시 SAMPLE_DATA_SPEC 기준으로 수정).
```

```text
Ticket ID: T9
Goal: Phase 0 README.
Files to create or modify: README.md
Detailed instructions: docs/IMPLEMENTATION_TICKETS.md T9 + docs/README_PORTFOLIO_MESSAGE.md를 따른다. "Mock 기반, 실제 OCR/ERP 미연동" 명시.
Acceptance criteria: README만으로 설치→실행→테스트 재현 가능.
Test command: pytest -q
Do not do: 과장 서술, 배포 안내(Phase 1에서) 금지.
```

### Phase 1

```text
Ticket ID: B1
Goal: DB 기반 — SQLModel(User, AnalysisJob) + Alembic.
Files to create or modify: requirements.txt(sqlmodel, alembic, passlib[bcrypt], itsdangerous, boto3, psycopg[binary] 추가), app/config.py, app/db.py, app/db_models.py, alembic/, .env.example
Detailed instructions: docs/IMPLEMENTATION_TICKETS_PHASE1.md P1-T2를 따른다. 전 설정 키 기본값 보유(.env 없이 SQLite 동작).
Acceptance criteria: alembic upgrade head로 테이블 2개 생성, 기존 43개 테스트 무영향 통과.
Test command: alembic upgrade head && pytest -q
Do not do: 조직/감사로그 등 추가 스키마, create_all 프로덕션 사용 금지.
```

```text
Ticket ID: B2
Goal: 인증 — 초대코드 가입, 세션 로그인/로그아웃.
Files to create or modify: app/auth.py, app/main.py, app/templates/(signup.html, login.html, base.html), scripts/create_admin.py
Detailed instructions: P1-T3을 따른다. 로그인 실패 사유 불문 동일 메시지, 비활성 계정 차단, 최초 관리자는 스크립트로.
Acceptance criteria: 초대코드 불일치 거부, 가입→자동 로그인→/dashboard, 비밀번호 bcrypt 해시 저장.
Test command: python -c "from app.auth import hash_password, verify_password; assert verify_password('x'*8, hash_password('x'*8))"
Do not do: 이메일 인증, 비밀번호 재설정, OAuth, JWT 금지.
```

```text
Ticket ID: B3
Goal: 분석 Job 생성·저장 (텍스트, 동기 처리).
Files to create or modify: app/services/job_service.py, app/main.py, app/templates/job_new.html
Detailed instructions: P1-T4를 따른다. POST /jobs → 303 → GET /jobs/{id} (PRG 패턴). 익명 /analyze·/export 라우트 제거.
Acceptance criteria: 샘플 1로 Job 생성 → DB 저장(result_json에 "복리후생비"), 실패 입력도 Job으로 기록.
Test command: pytest -q
Do not do: 큐/백그라운드 태스크, Job 재실행 금지.
```

```text
Ticket ID: B4
Goal: Storage 추상화 + .txt 업로드.
Files to create or modify: app/storage.py, app/main.py, app/templates/job_new.html
Detailed instructions: P1-T5를 따른다. .txt만, max_upload_bytes 제한, utf-8→cp949 디코딩 순서, 원본을 users/{uid}/jobs/{jid}/source.txt에 저장, 파일명은 key에 사용 금지.
Acceptance criteria: .txt 업로드 성공, .png 400 재렌더, 자격증명 없이 local 백엔드 동작.
Test command: pytest -q
Do not do: 이미지/PDF 허용, 공개·presigned URL, S3 실네트워크 테스트 금지.
```

```text
Ticket ID: B5
Goal: Dashboard — 내 Job 목록.
Files to create or modify: app/main.py, app/templates/dashboard.html
Detailed instructions: P1-T6을 따른다. 최근 50건 고정, result_json 파싱은 라우트에서, 파싱 실패 행은 "-".
Acceptance criteria: 본인 Job만 최신순 표시, 0건 안내 문구.
Test command: pytest -q
Do not do: 검색/필터/페이지네이션 금지.
```

```text
Ticket ID: B6
Goal: Job 상세 화면.
Files to create or modify: app/main.py, app/templates/job_detail.html
Detailed instructions: P1-T7을 따른다. 소유권 위반·부재 모두 404. failed Job은 error_message만.
Acceptance criteria: 본인 Job 상세 6개 섹션 렌더, 타인/부재 id 404.
Test command: pytest -q
Do not do: 결과 수정/재실행 UI 금지.
```

```text
Ticket ID: B7
Goal: Excel Storage 저장 + 권한 다운로드.
Files to create or modify: app/services/excel_exporter.py, app/main.py
Detailed instructions: P1-T8을 따른다. export_bytes 신설(기존 export는 래퍼로 유지), 최초 요청 시 생성·저장 후 excel_object_key 기록, 파일명 voucher_result_{job_id}.xlsx.
Acceptance criteria: 1회차 생성+저장, 2회차 재생성 없이 반환, 타인 접근 404.
Test command: pytest -q
Do not do: presigned URL, outputs/ 프로덕션 사용 금지.
```

```text
Ticket ID: B8
Goal: 관리자 화면.
Files to create or modify: app/main.py, app/templates/admin.html
Detailed instructions: P1-T9를 따른다. 활성/비활성 토글만, 자기 자신 비활성화 400.
Acceptance criteria: 일반 사용자 /admin 403, 비활성 계정 로그인·세션 차단.
Test command: pytest -q
Do not do: 사용자 삭제·권한 편집 UI, 관리자용 Job 내용 열람 화면 금지.
```

```text
Ticket ID: B9
Goal: 사용량 제한 + Job 삭제(파일 포함).
Files to create or modify: app/main.py, app/services/job_service.py, 관련 템플릿
Detailed instructions: P1-T10을 따른다. 일일 한도(UTC) 초과 시 400 재렌더, 삭제는 Storage 파일 먼저(실패 무시) → DB 행.
Acceptance criteria: JOB_DAILY_LIMIT=2에서 3번째 거부, 삭제 후 목록·Storage 정리, 타인 삭제 404.
Test command: pytest -q
Do not do: 다중 윈도우 제한, 휴지통/복구 금지.
```

```text
Ticket ID: B10
Goal: Phase 1 테스트 일괄.
Files to create or modify: tests/(conftest.py 확장, test_auth.py, test_jobs.py, test_access_control.py, test_limits_and_delete.py, test_admin.py, test_app.py 개편)
Detailed instructions: P1-T11을 따른다. SQLite in-memory + StaticPool, LocalStorage(tmp_path), user/other/admin 클라이언트 픽스처.
Acceptance criteria: Phase 0 로직 43개 + Phase 1 신규 전체 통과, 30초 이내, 네트워크 0건.
Test command: pytest -q
Do not do: 실 Postgres/S3 테스트, 권한 검증 완화 금지.
```

```text
Ticket ID: B11
Goal: 배포 — Dockerfile + Cloud Run 절차 문서.
Files to create or modify: Dockerfile, .dockerignore, docs/DEPLOYMENT_PLAN.md, .env.example
Detailed instructions: 최신 운영 보정과 P1-T12를 함께 따른다. CMD는 uvicorn(PORT 환경변수)만 실행하고 migration·preflight는 서비스와 분리된 단일 Cloud Run Job으로 수행한다. 환경변수 표·Supabase/R2 준비 체크리스트·gcloud 명령·롤백 포함.
Acceptance criteria: docker build + docker run으로 /health 200(기본값 SQLite+local), 문서만으로 배포 재현 가능.
Test command: docker build -t receipt-beta . && docker run -d -p 8080:8080 receipt-beta && curl -f http://localhost:8080/health
Do not do: Kubernetes, Terraform, docker-compose 스택 금지. CI는 Phase 5 품질 게이트 범위만 유지한다.
```

```text
Ticket ID: B12
Goal: README·문서 최종 정리.
Files to create or modify: README.md, docs/README_PORTFOLIO_MESSAGE.md
Detailed instructions: P1-T13을 따른다. Private Beta 소개, 아키텍처 다이어그램, 로컬 퀵스타트, 보안 요약, 한계 명시(Mock 기반·동기 처리·소수 사용자).
Acceptance criteria: README만으로 로컬 재현 가능, Phase 2·3을 현재 기능처럼 서술하지 않음.
Test command: pytest -q
Do not do: 검증 불가한 주장 금지.
```

---

## 6. 최종 기술 선택안

| 항목 | 최종 선택 | 소수 사용자 Private Beta에 적합한 이유 |
|------|----------|--------------------------------------|
| Backend | Python 3.12 + FastAPI + Pydantic v2 | 단일 프로세스로 충분한 트래픽 규모. 파이프라인 모델(Pydantic)과 자연 통합, 혼자 유지보수 가능. |
| Frontend | Jinja2 서버 렌더링 + 순수 HTML/CSS (JS 0) | 빌드 파이프라인·상태 관리가 없어 고장 지점이 최소. 폼 제출만으로 전 기능 구현 가능. |
| Database | SQLModel + Alembic / 로컬 SQLite, 프로덕션 Supabase Postgres | 코드 변경 없이 DATABASE_URL만 교체. Supabase 무료 티어가 소수 사용자 규모를 충분히 감당, 백업 관리형. |
| Auth | 자체 세션 인증(bcrypt + 서명 쿠키) + 초대코드(환경변수) | 관리형 Auth(Supabase Auth)는 JS SDK·리다이렉트 흐름이 서버 렌더링과 궁합이 나쁨. 초대코드 방식이 베타 접근 통제와 구현 단순성을 동시에 만족(약 100줄). |
| Storage | StorageBackend 인터페이스 — 개발 LocalStorage, 프로덕션 S3 호환(Cloudflare R2 또는 Supabase Storage S3 모드, boto3) | S3 호환 API 하나로 R2/S3/Supabase 전부 대응. R2는 이그레스 무료라 다운로드 서비스에 유리. 비공개 버킷 + 앱 경유 스트리밍으로 권한 통제 단순화. |
| Hosting | Google Cloud Run (컨테이너, scale-to-zero) | 유휴 시 비용 ≈ 0, 트래픽 급증 걱정 없는 규모. Dockerfile 하나로 배포·롤백. 대안: Render(더 단순), Fly.io. |
| OCR/LLM 처리 | MockExtractor(정규식)만. 실제 OCR/LLM은 추출기 인터페이스 뒤 — Phase 2 | 베타 핵심 검증 대상은 "이력·다운로드가 있는 서비스 흐름"이지 추출 정확도가 아님. API 비용 0원으로 개발·테스트 무제한. |
| Excel 생성 | openpyxl, export_bytes(메모리) → Storage 저장 | 요구 서식(단일 시트 11열)에 충분. 요청 시 생성 + 캐시(object key)로 저장소·연산 모두 절약. |
| 테스트 | pytest + TestClient, SQLite in-memory + LocalStorage(tmp_path) | 외부 의존 0으로 전체 스위트가 수십 초 내 완주 — 혼자 개발할 때 회귀 확인 비용이 낮아야 리팩터링이 가능. |
| 배포 | Dockerfile 단일 비루트 컨테이너, 별도 migration/preflight Job, no-traffic candidate 후 수동 gcloud 전환 | 서비스 시작 경로의 경합을 없애고, GitHub Actions의 SQLite/Postgres/runtime smoke를 통과한 동일 digest만 문서화된 절차로 전환한다. |

---

## 7. 구현 전 주의사항

### 절대 추가하지 말아야 할 기능

실제 OCR/LLM 호출, 이미지·PDF 업로드, React/Vue/Next.js·HTMX·CDN 스크립트, Kubernetes·마이크로서비스, 비동기 큐/워커, 이메일 인증·비밀번호 재설정·OAuth·JWT, 팀/조직 권한, 결제, CI/CD, ERP/RPA 연동.

### 구현 중 범위가 커질 위험이 있는 부분

- **인증**: "재설정 이메일 정도는…" → 금지. 베타는 관리자 수동 대응이다.
- **Job 처리**: "업로드가 크면 백그라운드로…" → 금지. .txt 1MB 제한으로 동기 처리에 문제 없음.
- **관리자 화면**: 통계·차트·Job 열람 UI 유혹 → 사용자 목록 + 토글만.
- **Excel**: 서식·차트·다중 시트 유혹 → 단일 시트 11열 고정.
- **테스트**: 실 Postgres/S3 통합 테스트 유혹 → SQLite in-memory + LocalStorage로 고정.

### 우선 Mock으로 남겨야 할 부분 → 나중에 교체할 부분

| Mock으로 남김 (Phase 0~1) | 교체 시점·대상 (Phase 2~3) |
|--------------------------|---------------------------|
| MockExtractor (정규식) | Claude/OpenAI Vision, 실제 OCR API — `analyzer` 뒤 추출기 인터페이스만 교체 |
| 키워드 룰 추천 | LLM/이력 기반 추천 — AccountRecommender 동일 시그니처 교체 |
| .txt 업로드 | 이미지/PDF 업로드 (OCR 도입과 동시) |
| 동기 Job 실행 | 비동기 워커 (LLM 도입으로 처리 시간이 길어질 때) — status 필드는 이미 준비됨 |
| Excel 다운로드 | ERP/SAP 기표 어댑터 (VoucherDraft 구조 재사용) |

### 보안상 조심해야 할 부분

1. 모든 Job 조회·삭제·다운로드에 `user_id` 조건 — 타인 리소스는 403이 아닌 **404**.
2. Storage key는 서버가 생성 (`users/{uid}/jobs/{jid}/...`) — 사용자 파일명을 key에 쓰지 않는다(경로 조작 방지). key에 `..` 검출 시 거부.
3. 공개 URL·presigned URL 금지 — 다운로드는 권한 검증 후 앱 스트리밍.
4. 비밀번호는 bcrypt 해시만 저장. 로그인 실패 메시지는 사유 불문 동일(계정 존재 노출 금지).
5. 로그에 raw_text·추출 결과 원문 금지 — Job id·메타데이터만. 영수증은 개인정보다.
6. 세션 쿠키: HttpOnly + 프로덕션(APP_ENV=prod)에서 Secure. SECRET_KEY는 환경변수로만.
7. 업로드 검증: 확장자 .txt + 크기 제한 + 디코딩 실패 시 안전한 거부.

### 비용상 조심해야 할 부분

1. LLM API를 쓰지 않으므로 Phase 1 변동 비용의 대부분은 0 — 이 상태를 유지한다(실수로 API 클라이언트를 넣지 않는다).
2. Cloud Run min-instances=0 (scale-to-zero) 설정 필수 — 유휴 과금 방지.
3. 일일 Job 한도(기본 20)와 업로드 1MB 제한이 DB·Storage 증가 상한을 겸한다 — 완화하지 않는다.
4. Storage는 Job 삭제 시 파일 동반 삭제로 고아 파일 누적 방지. R2 선택 시 이그레스 무료.
5. Supabase·R2 무료 티어 한도를 DEPLOYMENT_PLAN.md에 기록하고 초과 알림을 켠다.

---

## 8. Codex 첫 작업 프롬프트

아래를 그대로 Codex에 입력한다. (전체를 한 번에 만들지 않고 Phase 0의 골격 + 분석 로직 기반 구조까지만 지시한다.)

```
너는 이 저장소의 구현 담당자다.

먼저 다음 문서를 순서대로 읽어라:
1. AGENTS.md (작업 규칙과 금지 사항)
2. docs/FINAL_HANDOVER.md (최종 인계 문서 — 다른 문서와 충돌 시 이 문서가 우선)
3. docs/SAMPLE_DATA_SPEC.md (샘플 데이터와 기대값의 단일 출처)

이번 작업 범위는 docs/FINAL_HANDOVER.md §5의 Phase 0 티켓 중 T0, T1, T2 세 개만이다:
- T0: 프로젝트 스캐폴딩 (FastAPI 골격, samples JSON, run.py, /health)
- T1: 파이프라인 Pydantic 모델 7종 (app/models.py)
- T2: MockExtractor (정규식 기반 필드 추출 + parse_amount + classify_document_type)

규칙:
- 티켓 순서대로 구현하고, 각 티켓의 Test command를 실행해 통과를 확인한 뒤 다음 티켓으로 넘어가라.
- samples/sample_ocr_texts.json은 docs/SAMPLE_DATA_SPEC.md의 JSON 블록 5개를 문자 그대로 복사해 만들어라. 수치와 문구를 재작성하지 마라.
- 모든 파일 입출력에 encoding="utf-8"을 명시해라.
- T3 이후의 로직(계정 추천, 금액 검증, 전표, Excel, 화면)과 Phase 1 요소(DB, 인증, Storage)는 절대 미리 구현하지 마라.
- AGENTS.md의 Do Not Do 목록을 위반하지 마라.

완료 후 다음을 보고해라:
1. 생성한 파일 목록
2. 각 티켓 Test command의 실행 결과
3. python run.py 실행 및 GET /health 확인 결과
4. 문서와 다르게 구현한 부분이 있다면 그 사유
```

---

*인계 문서 끝. 다음 단계: 위 §8 프롬프트로 Codex 작업 시작 → T0~T9 완료 후 Phase 0 완료 기준 점검(docs/CODEX_REVIEW_CHECKLIST.md) → B1부터 Phase 1 진행.*
