# DATA_MODEL.md

모든 모델은 Pydantic v2 `BaseModel`로 `app/models/schemas.py`에 정의한다.
**모든 금액 필드는 `int` (원 단위)** 이며, 날짜는 `"YYYY-MM-DD"` 문자열이다.

## 1. 공통 열거형

```python
DocumentType = Literal["receipt", "tax_invoice", "statement"]
ValidationStatus = Literal["pass", "warn", "fail"]
DrCr = Literal["debit", "credit"]   # 차변 / 대변
```

## 2. OCR 입력 모델

```python
class OcrInput(BaseModel):
    raw_text: str                       # 필수. 공백 제거 후 빈 문자열이면 400 INVALID_INPUT
    document_type: DocumentType | None = None   # 지정 시 자동 판별 생략(강제)
```

## 3. 추출 결과 모델

```python
class LineItem(BaseModel):
    name: str                 # 품명
    quantity: int | None      # 수량 (미확인 시 None)
    unit_price: int | None    # 단가
    amount: int | None        # 금액 (라인 합계)

class ExtractedDocument(BaseModel):
    document_type: DocumentType
    vendor_name: str | None       # 거래처명
    business_number: str | None   # 사업자번호 "123-45-67890" 형식 유지
    document_date: str | None     # "YYYY-MM-DD"
    items: list[LineItem]         # 없으면 빈 리스트
    supply_amount: int | None     # 공급가액
    vat_amount: int | None        # 부가세
    total_amount: int | None      # 합계
    confidence: float             # 0.0~1.0. Mock: 추출 성공 필드 비율. 규칙: 7개 핵심 필드
                                  # (vendor, biz_no, date, supply, vat, total, items≥1) 중
                                  # 성공 개수 / 7, 소수 둘째 자리 반올림
    warnings: list[str]           # 예: "vat_amount not found in text"
```

### MockExtractor 추출 규칙 (정규식)

| 필드 | 규칙 |
|------|------|
| document_type | 텍스트에 "세금계산서" 포함 → `tax_invoice`; "거래명세서" 포함 → `statement`; 그 외 → `receipt` |
| business_number | 정규식 `\d{3}-\d{2}-\d{5}` 첫 매치 |
| document_date | 정규식 `(\d{4})[-./](\d{1,2})[-./](\d{1,2})` 첫 매치 → zero-pad 하여 `YYYY-MM-DD` |
| vendor_name | `[...]` 형태의 헤더 라인과 빈 줄을 제외한 **첫 번째 줄** 전체(strip). 단, "사업자", "일자", "합계" 등 라벨 키워드로 시작하는 줄은 제외 |
| supply_amount | `공급가액` 라벨이 있는 줄에서 `[\d,]+` 매치 → 콤마 제거 int |
| vat_amount | `부가세` 또는 `세액` 라벨 줄에서 동일 처리 |
| total_amount | `합계` 또는 `총액` 라벨 줄에서 동일 처리 |
| items | `품명 수량 단가 금액` 4열 패턴 `^(\S+)\s+(\d+)\s+([\d,]+)\s+([\d,]+)$`에 매치되는 줄들. 매치 없으면 빈 리스트 (warning 추가하지 않음 — items는 선택 필드) |

## 4. 계정과목 추천 모델

```python
class AccountCandidate(BaseModel):
    account_code: str       # 예: "81100"
    account_name: str       # 예: "복리후생비"
    score: float            # 0.0~1.0
    reason: str             # 예: "keyword matched: 커피, 카페"

class AccountRecommendation(BaseModel):
    candidates: list[AccountCandidate]   # 점수 내림차순, 최대 3개, 최소 1개
```

### 계정과목 룰 테이블 (`app/data/account_rules.py`)

| account_code | account_name | keywords |
|--------------|--------------|----------|
| 81100 | 복리후생비 | 커피, 카페, 스타벅스, 식당, 음식, 점심, 저녁, 회식, 김밥, 치킨 |
| 81200 | 여비교통비 | 택시, 주유, 주차, 톨게이트, KTX, 버스, 지하철, 렌터카 |
| 81300 | 접대비 | 접대, 선물, 화환, 골프 |
| 81400 | 통신비 | 통신, 인터넷, KT, SKT, LG유플러스, 휴대폰 |
| 82100 | 임차료 | 임대료, 임차, 월세, 사무실임대 |
| 83000 | 소모품비 | 문구, 사무용품, 오피스, 다이소, 토너, 용지 |
| 83500 | 잡비 | (기본 후보 — 키워드 없음) |
| 14600 | 원재료 | 원재료, 자재, 부품 |

### 점수 산정 규칙 (결정적)

- 매칭 대상 텍스트: `vendor_name` + 모든 `items[].name`을 공백으로 이어붙인 문자열 (None은 빈 문자열 취급).
- 계정별 매칭 키워드 수 `n ≥ 1`이면 후보로 채택, `score = min(0.9, 0.5 + 0.1 * (n - 1))`, 소수 둘째 자리.
- `reason = "keyword matched: " + ", ".join(매칭 키워드)`.
- 매칭 후보가 하나도 없으면: `[AccountCandidate(code="83500", name="잡비", score=0.30, reason="no keyword matched, default account")]`.
- 동점이면 룰 테이블 정의 순서(위 표 순서)가 앞서는 계정 우선.

## 5. 금액 검증 모델

```python
class ValidationCheck(BaseModel):
    check_id: str            # "V1" ~ "V4"
    name: str                # 아래 표의 name
    passed: bool
    severity: Literal["error", "warning"]
    message: str             # 실패 시 기대값/실제값 포함. 성공 시 "OK"

class AmountValidation(BaseModel):
    status: ValidationStatus     # 아래 산정 규칙
    checks: list[ValidationCheck]  # 항상 4개, V1~V4 순서
```

### 검증 규칙 정의

| check_id | name | severity | 통과 조건 | 관련 필드가 None일 때 |
|----------|------|----------|-----------|----------------------|
| V1 | total_equals_supply_plus_vat | error | `supply + vat == total` (오차 0) | fail, message에 "missing field" 명시 |
| V2 | vat_is_10_percent | error | `abs(vat - round(supply * 0.1)) <= 1` (반올림 오차 1원 허용) | fail |
| V3 | items_sum_matches_supply | warning | `sum(items[].amount) == supply`. **items가 빈 리스트면 pass** (message: "no items, skipped") | supply가 None이고 items 존재 시 fail |
| V4 | required_fields_present | error | `vendor_name`, `document_date`, `total_amount` 모두 not None | — |

### 전체 status 산정

- error 검증(V1, V2, V4) 중 하나라도 fail → `"fail"`
- error는 모두 pass인데 warning 검증(V3) fail → `"warn"`
- 전부 pass → `"pass"`

## 6. 전표 초안 모델

```python
class VoucherLine(BaseModel):
    line_no: int             # 1부터
    dr_cr: DrCr
    account_code: str
    account_name: str
    amount: int
    description: str         # 적요

class VoucherDraft(BaseModel):
    voucher_date: str | None     # extracted.document_date
    vendor_name: str | None
    lines: list[VoucherLine]
    total_debit: int
    total_credit: int
    balanced: bool               # total_debit == total_credit and total_debit > 0
```

### 분개 생성 규칙 (VoucherBuilder)

입력: `extracted`, `top_candidate`(추천 1순위). None 금액은 0으로 취급한다.

| line_no | dr_cr | 계정 | 금액 | 적요(description) |
|---------|-------|------|------|-------------------|
| 1 | debit | top_candidate (예: 81100 복리후생비) | `supply_amount` | `"{vendor_name} {document_type 한글명}"` 예: `"스타벅스 강남점 영수증"` (vendor None이면 `"거래처미상"`) |
| 2 | debit | 13500 부가세대급금 | `vat_amount` | 동일 적요. **vat_amount가 0 또는 None이면 이 라인은 생성하지 않는다** |
| 3 | credit | 25300 미지급금 | `total_amount` | 동일 적요 |

- document_type 한글명: receipt→"영수증", tax_invoice→"세금계산서", statement→"거래명세서".
- `total_debit = 라인1 + 라인2`, `total_credit = 라인3`. 금액 오류 문서는 자연히 `balanced=False`가 된다 (보정하지 않는다 — 검증 실패를 그대로 노출하는 것이 의도).

## 7. 통합 결과 & Excel 출력 모델

```python
class ProcessResult(BaseModel):
    extracted: ExtractedDocument
    recommendation: AccountRecommendation
    validation: AmountValidation
    voucher: VoucherDraft
```

### Excel 레이아웃 (ExcelExporter — openpyxl)

파일명: `voucher_{YYYYMMDD}.xlsx` (voucher_date 기준, None이면 `voucher_draft.xlsx`).

**Sheet 1 — "전표"**

| 셀 | 내용 |
|----|------|
| A1:G1 | 헤더: `전표일자, 순번, 차대, 계정코드, 계정과목, 금액, 적요` (굵게, 배경색 #D9E1F2) |
| A2~ | VoucherLine당 1행. 차대는 "차변"/"대변" 한글 표기. 금액은 숫자 서식 `#,##0` |
| 마지막+1행 | `합계` 행: F열에 total_debit, G열에 `balanced` 여부를 `"대차일치"` / `"대차불일치"`로 표기 |

**Sheet 2 — "검증결과"**

| 셀 | 내용 |
|----|------|
| A1:D1 | 헤더: `검증ID, 검증명, 결과, 메시지` (굵게) |
| A2~A5 | V1~V4 각 1행. 결과 열은 `"통과"` / `"실패"` |
| A7 | `전체 상태: {pass|warn|fail}` |

- 열 너비: A=12, B~E=16, F=14, G(메시지/적요)=40.
- 워크북은 `BytesIO`에 저장해 bytes로 반환한다. 디스크 저장 금지.
