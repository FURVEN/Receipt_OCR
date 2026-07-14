# SAMPLE_DATA_SPEC.md

`samples/sample_ocr_texts.json`에 그대로 수록할 샘플 5종의 명세다. **이 파일이 구현·테스트 기대값의 단일 출처**다.
`raw_text`의 줄바꿈·콤마·라벨 형식은 MockExtractor의 추출 규칙(T2)과 맞물려 있으므로 임의로 바꾸지 않는다.

JSON 파일 구조: 아래 5개 객체를 담은 배열. 인코딩 utf-8.

## 1. 카페 영수증

```json
{
  "id": "sample_001",
  "name": "카페 영수증",
  "raw_text": "[영수증]\n스타벅스 강남점\n거래일자: 2026-07-01\n품목: 커피, 샌드위치\n공급가액: 18,182\n부가세: 1,818\n합계금액: 20,000\n결제수단: 법인카드",
  "expected": {
    "document_type": "receipt",
    "vendor_name": "스타벅스 강남점",
    "transaction_date": "2026-07-01",
    "item_name": "커피, 샌드위치",
    "supply_amount": 18182,
    "vat_amount": 1818,
    "total_amount": 20000,
    "payment_method": "법인카드",
    "account_title": "복리후생비",
    "validation_result": "valid"
  }
}
```

부가 기대값: confidence_score 1.0, missing_fields [], 추천 confidence 0.9 (매칭 키워드: 스타벅스, 커피, 샌드위치), alternative_accounts ["접대비"], 전표 라인 3개(복리후생비 18182 / 부가세대급금 1818 / 미지급금 20000).

## 2. 식당 영수증

```json
{
  "id": "sample_002",
  "name": "식당 영수증",
  "raw_text": "[영수증]\n한식당 테스트점\n거래일자: 2026-07-02\n품목: 점심 식대\n공급가액: 45,455\n부가세: 4,545\n합계금액: 50,000\n결제수단: 법인카드",
  "expected": {
    "document_type": "receipt",
    "vendor_name": "한식당 테스트점",
    "transaction_date": "2026-07-02",
    "item_name": "점심 식대",
    "supply_amount": 45455,
    "vat_amount": 4545,
    "total_amount": 50000,
    "payment_method": "법인카드",
    "account_title": "복리후생비",
    "validation_result": "valid"
  }
}
```

부가 기대값: 매칭 키워드 식당·점심·식대(3개) → 추천 confidence 0.9, alternative_accounts ["접대비"] (요구사항의 "복리후생비 또는 접대비"는 primary=복리후생비, alternative=접대비로 표현).

## 3. 택시 영수증

```json
{
  "id": "sample_003",
  "name": "택시 영수증",
  "raw_text": "[영수증]\n카카오택시\n거래일자: 2026-07-03\n품목: 택시 이용료\n공급가액: 27,273\n부가세: 2,727\n합계금액: 30,000\n결제수단: 법인카드",
  "expected": {
    "document_type": "receipt",
    "vendor_name": "카카오택시",
    "transaction_date": "2026-07-03",
    "item_name": "택시 이용료",
    "supply_amount": 27273,
    "vat_amount": 2727,
    "total_amount": 30000,
    "payment_method": "법인카드",
    "account_title": "여비교통비",
    "validation_result": "valid"
  }
}
```

부가 기대값: 매칭 고유 키워드는 "택시" 1개(거래처·품목 중복은 1회로 계산) → 추천 confidence 0.7.

## 4. SaaS 구독 영수증

```json
{
  "id": "sample_004",
  "name": "SaaS 구독 영수증",
  "raw_text": "[영수증]\nNotion Labs\n거래일자: 2026-07-04\n품목: SaaS 구독료\n공급가액: 90,909\n부가세: 9,091\n합계금액: 100,000\n결제수단: 법인카드",
  "expected": {
    "document_type": "receipt",
    "vendor_name": "Notion Labs",
    "transaction_date": "2026-07-04",
    "item_name": "SaaS 구독료",
    "supply_amount": 90909,
    "vat_amount": 9091,
    "total_amount": 100000,
    "payment_method": "법인카드",
    "account_title": "지급수수료",
    "validation_result": "valid"
  }
}
```

부가 기대값: 매칭 키워드 SaaS·구독(2개, 대소문자 무시) → 추천 confidence 0.9, alternative_accounts ["소프트웨어비"].

## 5. 전자세금계산서

```json
{
  "id": "sample_005",
  "name": "전자세금계산서",
  "raw_text": "[전자세금계산서]\n작성일자: 2026-07-05\n공급자: 주식회사 테스트소프트\n공급받는자: 주식회사 샘플기업\n품목: 소프트웨어 유지보수\n공급가액: 500,000\n세액: 50,000\n합계금액: 550,000",
  "expected": {
    "document_type": "tax_invoice",
    "vendor_name": "주식회사 테스트소프트",
    "transaction_date": "2026-07-05",
    "item_name": "소프트웨어 유지보수",
    "supply_amount": 500000,
    "vat_amount": 50000,
    "total_amount": 550000,
    "payment_method": null,
    "account_title": "지급수수료",
    "validation_result": "valid"
  }
}
```

부가 기대값: vendor_name은 "공급자:" 라벨에서 추출(공급받는자 아님). 결제수단 라벨 없음 → payment_method null, missing_fields ["payment_method"], confidence_score 0.88 (7/8). vat_amount는 "세액" 라벨에서 추출. 매칭 키워드 소프트웨어·유지보수 → 지급수수료 0.9, alternative_accounts ["소프트웨어비"]. evidence_type "전자세금계산서".

## 공통 규칙 요약 (추출기와의 계약)

| 항목 | 규칙 |
|------|------|
| 문서유형 | "세금계산서" 포함 → tax_invoice, "영수증" 포함 → receipt, 그 외 → unknown |
| 거래일자 | `YYYY[-./]M[-./]D` 첫 매치 → zero-pad "YYYY-MM-DD" |
| 거래처 | "공급자:" 라벨 우선, 없으면 헤더/빈 줄/콜론 포함 줄 제외한 첫 줄 |
| 품목 | "품목:" 라벨 값 문자열 그대로 (콤마 분리하지 않음) |
| 금액 | 라벨(공급가액 / 부가세·세액 / 합계금액·합계·총액) 줄에서 숫자만 추출, 콤마·₩·원 제거, 숫자 없으면 None |
| 모든 샘플 | 공급가액 + 부가세 = 합계금액이 정확히 일치 → validation_result "valid" |
