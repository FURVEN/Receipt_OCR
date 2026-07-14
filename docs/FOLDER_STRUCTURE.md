# FOLDER_STRUCTURE.md

```
D:\AI_Native_Project\
├── docs/                          # 본 설계 패키지 (이미 존재)
│   ├── PROJECT_BRIEF.md
│   ├── REQUIREMENTS.md
│   ├── ARCHITECTURE.md
│   ├── DATA_MODEL.md
│   ├── API_SPEC.md
│   ├── FOLDER_STRUCTURE.md
│   ├── TEST_PLAN.md
│   └── IMPLEMENTATION_TICKETS.md
│
├── app/
│   ├── __init__.py
│   ├── main.py                    # FastAPI 앱 생성, 라우터 등록, 예외 핸들러 등록,
│   │                              #   templates/static 마운트
│   ├── config.py                  # Settings 클래스 (extractor_mode, anthropic_api_key,
│   │                              #   llm_model). load_dotenv() 호출. get_settings() 제공
│   │
│   ├── api/
│   │   ├── __init__.py
│   │   ├── routes_pages.py        # GET /, POST /process (Jinja2 렌더)
│   │   └── routes_api.py          # GET /health, GET /api/samples, GET /api/samples/{id},
│   │                              #   POST /api/extract, POST /api/process,
│   │                              #   POST /api/export/excel
│   │
│   ├── models/
│   │   ├── __init__.py
│   │   └── schemas.py             # DATA_MODEL.md의 모든 Pydantic 모델
│   │                              #   (OcrInput, LineItem, ExtractedDocument,
│   │                              #    AccountCandidate, AccountRecommendation,
│   │                              #    ValidationCheck, AmountValidation,
│   │                              #    VoucherLine, VoucherDraft, ProcessResult)
│   │
│   ├── services/
│   │   ├── __init__.py
│   │   ├── errors.py              # AppError 및 서브클래스 (API_SPEC.md §5)
│   │   ├── pipeline.py            # run(raw_text, settings) -> ProcessResult
│   │   ├── account_recommender.py # AccountRecommender.recommend()
│   │   ├── amount_validator.py    # AmountValidator.validate()
│   │   ├── voucher_builder.py     # VoucherBuilder.build()
│   │   ├── excel_exporter.py      # ExcelExporter.export() -> bytes, build_filename()
│   │   └── extractor/
│   │       ├── __init__.py
│   │       ├── base.py            # BaseExtractor(ABC)
│   │       ├── factory.py         # get_extractor(settings) -> BaseExtractor
│   │       ├── mock_extractor.py  # 정규식 룰 기반 (DATA_MODEL.md §3)
│   │       └── llm_extractor.py   # anthropic lazy import, JSON 강제 프롬프트
│   │
│   ├── data/
│   │   ├── __init__.py
│   │   ├── account_rules.py       # ACCOUNT_RULES 상수 (DATA_MODEL.md §4 표),
│   │   │                          #   VOUCHER_FIXED_ACCOUNTS = 부가세대급금/미지급금
│   │   └── samples.py             # SAMPLES: dict[id, {"title", "raw_text"}] 5종
│   │
│   ├── templates/
│   │   ├── base.html              # 공통 레이아웃 (title, style.css 링크)
│   │   ├── index.html             # 입력 폼 + 샘플 버튼 + (옵션) 에러 메시지
│   │   └── result.html            # 결과 5개 섹션 + Excel 다운로드 폼
│   │
│   └── static/
│       └── style.css              # 최소 스타일: 표 테두리, 상태 배지 색
│                                  #   (pass=초록, warn=주황, fail=빨강)
│
├── tests/
│   ├── __init__.py
│   ├── conftest.py                # client 픽스처(TestClient), sample_text 픽스처
│   ├── test_mock_extractor.py
│   ├── test_account_recommender.py
│   ├── test_amount_validator.py
│   ├── test_voucher_builder.py
│   ├── test_excel_exporter.py
│   └── test_api.py                # 라우트 통합 테스트
│
├── .env.example                   # EXTRACTOR_MODE=mock / ANTHROPIC_API_KEY= / LLM_MODEL=
├── .gitignore                     # .env, __pycache__, *.xlsx, .pytest_cache
├── requirements.txt               # fastapi, uvicorn[standard], jinja2, pydantic,
│                                  #   openpyxl, python-dotenv, pytest, httpx,
│                                  #   python-multipart (form 파싱용)
└── README.md                      # 설치/실행/테스트/데모 시나리오/확장 로드맵
```

## 파일별 역할 요약

| 파일 | 역할 | 참조 문서 |
|------|------|-----------|
| `app/main.py` | 앱 조립 전용. 비즈니스 로직 금지 | ARCHITECTURE §1 |
| `app/config.py` | 환경변수 단일 진입점 | ARCHITECTURE §6 |
| `app/api/routes_pages.py` | HTML 2개 라우트 | API_SPEC §1 |
| `app/api/routes_api.py` | JSON 6개 라우트 | API_SPEC §3 |
| `app/models/schemas.py` | 모든 데이터 계약 | DATA_MODEL 전체 |
| `app/services/pipeline.py` | 유일한 오케스트레이터 | ARCHITECTURE §2 |
| `app/services/extractor/*` | 전략 패턴 (mock/llm) | ARCHITECTURE §4 |
| `app/data/*` | 룰·샘플 상수 (로직 없음) | DATA_MODEL §4, TEST_PLAN §2 |
| `tests/*` | 서비스 단위 + API 통합 | TEST_PLAN 전체 |

## 규칙

- `app/services/` 아래에서 `fastapi`, `starlette` import 금지 (NFR-04).
- `app/data/` 아래는 상수만 — 함수/클래스 정의 금지.
- 순환 import 방지: schemas ← services ← api 단방향 의존만 허용.
