# ARCHITECTURE.md

## 1. 전체 구조

3계층 구조. 서비스 계층은 FastAPI를 import하지 않는 순수 Python이다 (NFR-04).

```
┌──────────────────────────────────────────────────────────┐
│  Presentation (app/api/, app/templates/)                 │
│   - routes_pages.py : GET /, POST /process (HTML)        │
│   - routes_api.py   : /api/* (JSON), /api/export/excel   │
└──────────────────────────┬───────────────────────────────┘
                           │ Pydantic 모델로만 통신
┌──────────────────────────▼───────────────────────────────┐
│  Service (app/services/)                                 │
│   - pipeline.py            : 파이프라인 오케스트레이터     │
│   - extractor/base.py      : BaseExtractor (ABC)         │
│   - extractor/mock_extractor.py  : 정규식 룰 기반 (기본)  │
│   - extractor/llm_extractor.py   : LLM 기반 (선택)       │
│   - account_recommender.py : 계정과목 추천               │
│   - amount_validator.py    : 금액 검증                   │
│   - voucher_builder.py     : 전표 초안 생성              │
│   - excel_exporter.py      : xlsx 바이트 생성            │
└──────────────────────────┬───────────────────────────────┘
                           │
┌──────────────────────────▼───────────────────────────────┐
│  Data (app/data/)                                        │
│   - account_rules.py : 계정과목 룰 테이블 (상수)          │
│   - samples.py       : 샘플 OCR 텍스트 5종 (상수)         │
└──────────────────────────────────────────────────────────┘
```

## 2. 요청/응답 흐름

### 2.1 통합 처리 (`POST /api/process`)

```
Client ──JSON {raw_text}──▶ routes_api.process()
   │
   ▼
pipeline.run(raw_text)                       # app/services/pipeline.py
   1. extractor = get_extractor(settings)    #   Mock 또는 LLM (팩토리)
   2. extracted = extractor.extract(raw_text)        → ExtractedDocument
   3. recommendation = recommender.recommend(extracted) → AccountRecommendation
   4. validation = validator.validate(extracted)        → AmountValidation
   5. voucher = voucher_builder.build(extracted, recommendation.candidates[0])
                                                        → VoucherDraft
   6. return ProcessResult(extracted, recommendation, validation, voucher)
   │
   ▼
Client ◀──200 JSON ProcessResult──
```

### 2.2 Excel 다운로드 (`POST /api/export/excel`)

상태 비저장이므로 서버는 결과를 저장하지 않는다. 다운로드 요청도 `raw_text`를 받아 파이프라인을 **재실행**한 뒤 xlsx를 만든다.

```
Client ──JSON {raw_text}──▶ routes_api.export_excel()
   1. result = pipeline.run(raw_text)
   2. xlsx_bytes = excel_exporter.export(result)      # BytesIO, 디스크 저장 없음
   3. StreamingResponse(media_type=
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="voucher_YYYYMMDD.xlsx"'})
```

### 2.3 화면 흐름 (`GET /` → `POST /process`)

```
GET /            → index.html (textarea + 샘플 버튼 5개 + 처리 버튼)
POST /process    → form field "raw_text" → pipeline.run() → result.html 렌더
                   result.html 하단 폼: hidden input에 raw_text 보존
                   → POST /api/export/excel 로 제출하여 파일 다운로드
```

## 3. 서비스 계층 분리 원칙

| 서비스 | 입력 | 출력 | 규칙 |
|--------|------|------|------|
| `BaseExtractor.extract` | `str` (raw_text) | `ExtractedDocument` | 실패 필드는 null + warnings. 예외는 `ExtractionError`만 발생. |
| `AccountRecommender.recommend` | `ExtractedDocument` | `AccountRecommendation` | `app/data/account_rules.py`의 룰 테이블만 사용. 항상 후보 ≥ 1개 반환. |
| `AmountValidator.validate` | `ExtractedDocument` | `AmountValidation` | 순수 함수. 어떤 예외도 던지지 않는다 (null 필드는 해당 검증 fail 처리). |
| `VoucherBuilder.build` | `ExtractedDocument`, `AccountCandidate` | `VoucherDraft` | 금액 null이면 0으로 대체하고 `balanced=False`가 되도록 둔다. |
| `ExcelExporter.export` | `ProcessResult` | `bytes` | openpyxl 사용, 파일시스템 접근 금지 (BytesIO). |
| `pipeline.run` | `str` | `ProcessResult` | 위 서비스를 순서대로 호출하는 유일한 오케스트레이터. 라우터는 pipeline만 호출한다. |

- 서비스 간 직접 호출 금지 — 조립은 `pipeline.py`에서만 한다.
- 설정 접근은 `app/config.py`의 `Settings` 객체를 통해서만 한다 (환경변수 직접 읽기 금지).

## 4. Extractor 전략 패턴 (Mock ↔ LLM 스위칭)

```python
# app/services/extractor/base.py (시그니처 계약 — 구현은 Codex)
class BaseExtractor(ABC):
    @abstractmethod
    def extract(self, raw_text: str) -> ExtractedDocument: ...

# app/services/extractor/factory.py
def get_extractor(settings: Settings) -> BaseExtractor:
    # settings.extractor_mode == "mock"  → MockExtractor()
    # settings.extractor_mode == "llm"   → LLMExtractor(settings)  (키 없으면 요청 시 에러)
```

- `EXTRACTOR_MODE` 기본값은 `"mock"`. `.env` 없이도 동작해야 한다.
- `LLMExtractor`는 anthropic SDK를 **함수 내부에서 lazy import** 한다 — 패키지 미설치 시에도 Mock 모드 서버가 뜨는 데 지장이 없어야 한다.
- LLM 호출 실패(타임아웃, 파싱 실패)는 `ExtractionError`로 변환하고, 라우터가 422로 매핑한다.

## 5. 확장 구조 (포트폴리오 설명 포인트)

현재 MVP의 각 어댑터 자리가 실무 시스템으로 어떻게 교체되는지 문서화한다. **MVP에서는 구현하지 않고 인터페이스만 맞춰 둔다.**

| MVP 컴포넌트 | 확장 시 교체 대상 | 교체 방법 |
|--------------|------------------|-----------|
| 텍스트 붙여넣기 입력 | 실제 OCR API (CLOVA OCR, Google Vision, Azure Document Intelligence) | 이미지 업로드 라우트 추가 → OCR API 호출 결과 텍스트를 기존 `pipeline.run(raw_text)`에 그대로 투입. 파이프라인 변경 없음. |
| MockExtractor | LLM 구조화 추출 (Claude 등) | 이미 `LLMExtractor` 슬롯 존재. `EXTRACTOR_MODE=llm` 전환만으로 승격. |
| 키워드 룰 추천 | LLM 추천 or 과거 전표 학습 모델 | `AccountRecommender`를 동일 입출력 시그니처의 새 구현체로 교체. 응답 모델(`AccountRecommendation`) 불변. |
| Excel 다운로드 | ERP/SAP 전표 API, 더존 연동, RPA 봇 투입 | `VoucherDraft`가 이미 전표 라인 구조(차변/대변/계정코드/금액)를 갖고 있으므로, `ExcelExporter`와 나란히 `ErpPoster` 어댑터를 추가하면 된다. |
| 무저장 stateless | DB(전표 이력, 승인 워크플로) | `ProcessResult`를 저장하는 repository 계층을 pipeline 뒤에 추가. |

## 6. 설정 (app/config.py)

| 환경변수 | 기본값 | 설명 |
|----------|--------|------|
| `EXTRACTOR_MODE` | `mock` | `mock` \| `llm` |
| `ANTHROPIC_API_KEY` | (없음) | LLM 모드에서만 필요 |
| `LLM_MODEL` | `claude-sonnet-5` | LLM 모드에서 사용할 모델 ID |

- `python-dotenv`로 프로젝트 루트의 `.env`를 로드하되, 파일이 없어도 에러 없이 기본값으로 동작한다.
- `.env.example` 파일을 저장소에 포함한다 (실제 키 값 없이 키 이름만).
