# API_SPEC.md

Base URL: `http://localhost:8000`. 모든 API 요청/응답은 `application/json` (Excel 다운로드 제외).
모델 정의는 DATA_MODEL.md를 따른다.

## 1. 화면 라우트 (HTML)

| Method | Path | 설명 |
|--------|------|------|
| GET | `/` | 입력 화면. textarea(name=`raw_text`), 샘플 불러오기 버튼 5개(JS로 `GET /api/samples/{id}` 호출 후 textarea 채움), 제출 버튼(`POST /process`) |
| POST | `/process` | form-urlencoded `raw_text` 수신 → `pipeline.run()` → `result.html` 렌더. 빈 입력이면 index.html에 에러 메시지 표시 (재렌더, 400) |

`result.html` 구성 (위→아래): ① 추출 필드 표 ② confidence/warnings ③ 계정과목 후보 표(코드/이름/점수/사유) ④ 검증 결과 표(4행 + 전체 상태 배지) ⑤ 전표 초안 표(차변/대변 라인 + 대차일치 여부) ⑥ Excel 다운로드 폼(`POST /api/export/excel`, hidden input `raw_text`에 원문 보존, JSON 아닌 form 제출을 위해 이 라우트는 form 필드도 수용 — 아래 §3.4 참조).

## 2. 공통 사항

- 헬스체크: `GET /health` → `200 {"status": "ok", "extractor_mode": "mock"}`
- OpenAPI 문서: FastAPI 기본 `/docs` 사용.

## 3. API 라우트

### 3.1 `GET /api/samples`

샘플 목록 조회.

```json
200
{
  "samples": [
    {"id": "receipt_cafe", "title": "정상 영수증 (카페)"},
    {"id": "receipt_taxi", "title": "정상 영수증 (택시)"},
    {"id": "tax_invoice_office", "title": "세금계산서 (사무용품)"},
    {"id": "statement_parts", "title": "거래명세서 (부품)"},
    {"id": "receipt_bad_vat", "title": "금액 오류 영수증 (부가세 불일치)"}
  ]
}
```

### 3.2 `GET /api/samples/{sample_id}`

```json
200  {"id": "receipt_cafe", "title": "정상 영수증 (카페)", "raw_text": "[영수증]\n스타벅스 강남점\n..."}
404  {"error": {"code": "SAMPLE_NOT_FOUND", "message": "sample 'xxx' not found"}}
```

### 3.3 `POST /api/extract` — 추출만 수행

요청: `OcrInput`

```json
{"raw_text": "[영수증]\n스타벅스 강남점\n사업자번호: 123-45-67890\n일자: 2026-07-01\n아메리카노 2 4,500 9,000\n공급가액: 9,000\n부가세: 900\n합계: 9,900"}
```

응답: `ExtractedDocument`

```json
200
{
  "document_type": "receipt",
  "vendor_name": "스타벅스 강남점",
  "business_number": "123-45-67890",
  "document_date": "2026-07-01",
  "items": [{"name": "아메리카노", "quantity": 2, "unit_price": 4500, "amount": 9000}],
  "supply_amount": 9000,
  "vat_amount": 900,
  "total_amount": 9900,
  "confidence": 1.0,
  "warnings": []
}
```

### 3.4 `POST /api/process` — 통합 파이프라인

요청: `OcrInput` (3.3과 동일). 추가로 **form-urlencoded `raw_text`도 수용**한다 (result.html의 다운로드/재처리 폼 제출용 — Content-Type으로 분기).

응답: `ProcessResult`

```json
200
{
  "extracted": { "...": "3.3 응답과 동일 구조" },
  "recommendation": {
    "candidates": [
      {"account_code": "81100", "account_name": "복리후생비", "score": 0.5,
       "reason": "keyword matched: 스타벅스"}
    ]
  },
  "validation": {
    "status": "pass",
    "checks": [
      {"check_id": "V1", "name": "total_equals_supply_plus_vat", "passed": true, "severity": "error", "message": "OK"},
      {"check_id": "V2", "name": "vat_is_10_percent", "passed": true, "severity": "error", "message": "OK"},
      {"check_id": "V3", "name": "items_sum_matches_supply", "passed": true, "severity": "warning", "message": "OK"},
      {"check_id": "V4", "name": "required_fields_present", "passed": true, "severity": "error", "message": "OK"}
    ]
  },
  "voucher": {
    "voucher_date": "2026-07-01",
    "vendor_name": "스타벅스 강남점",
    "lines": [
      {"line_no": 1, "dr_cr": "debit", "account_code": "81100", "account_name": "복리후생비", "amount": 9000, "description": "스타벅스 강남점 영수증"},
      {"line_no": 2, "dr_cr": "debit", "account_code": "13500", "account_name": "부가세대급금", "amount": 900, "description": "스타벅스 강남점 영수증"},
      {"line_no": 3, "dr_cr": "credit", "account_code": "25300", "account_name": "미지급금", "amount": 9900, "description": "스타벅스 강남점 영수증"}
    ],
    "total_debit": 9900,
    "total_credit": 9900,
    "balanced": true
  }
}
```

### 3.5 `POST /api/export/excel`

요청: JSON `OcrInput` 또는 form-urlencoded `raw_text` (result.html 폼에서 직접 제출 가능해야 함).

응답 200:
- `Content-Type: application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`
- `Content-Disposition: attachment; filename="voucher_20260701.xlsx"`
- Body: xlsx 바이너리 (DATA_MODEL.md §7 레이아웃)

## 4. 요청 검증

- `raw_text`가 없거나 `strip()` 결과가 빈 문자열 → 400 `INVALID_INPUT`.
- `raw_text` 길이 > 20,000자 → 400 `INVALID_INPUT` (message: "raw_text too long (max 20000 chars)").
- `document_type`이 허용값 외 → FastAPI/Pydantic 기본 422 응답 그대로 둔다.

## 5. 에러 처리 방식

모든 커스텀 에러는 아래 형식으로 반환한다. 구현: `app/main.py`에 예외 핸들러 등록 — 서비스 계층의 커스텀 예외(`app/services/errors.py`)를 HTTP 응답으로 매핑.

```json
{"error": {"code": "EXTRACTION_FAILED", "message": "could not parse any amount field"}}
```

| HTTP | code | 발생 조건 |
|------|------|-----------|
| 400 | `INVALID_INPUT` | raw_text 누락/공백/과대 |
| 400 | `LLM_NOT_CONFIGURED` | `EXTRACTOR_MODE=llm`인데 API 키 미설정 상태에서 추출 요청 |
| 404 | `SAMPLE_NOT_FOUND` | 존재하지 않는 sample_id |
| 422 | `EXTRACTION_FAILED` | Extractor가 `ExtractionError`를 던진 경우 (LLM 응답 파싱 실패 등). **MockExtractor는 필드 누락 시 예외 대신 null+warning을 쓰므로 Mock 모드에서는 발생하지 않는 것이 정상** |
| 500 | `INTERNAL_ERROR` | 그 외 처리되지 않은 예외 (traceback은 서버 로그에만) |

- 예외 클래스 계약: `class AppError(Exception): code: str; http_status: int` — `InvalidInputError(400)`, `LlmNotConfiguredError(400)`, `SampleNotFoundError(404)`, `ExtractionError(422)` 서브클래스.
- 화면 라우트(`POST /process`)에서 `InvalidInputError` 발생 시에는 JSON이 아니라 index.html을 에러 메시지와 함께 400으로 재렌더한다.
