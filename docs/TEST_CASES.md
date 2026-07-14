# TEST_CASES.md

pytest 테스트 정의. T8에서 아래 테스트 이름 그대로 구현한다.
샘플 입력은 `samples/sample_ocr_texts.json`(= docs/SAMPLE_DATA_SPEC.md)에서 로드한다 (`samples` 픽스처).
실행: `pytest -q` — 네트워크 없이 10초 이내 전체 통과.

## 1. 문서 유형 분류 — tests/test_mock_extractor.py

```text
Test name: test_classify_receipt
Input: sample_001의 raw_text
Expected output: "receipt"
Related module: app/services/mock_extractor.py::classify_document_type
```

```text
Test name: test_classify_tax_invoice
Input: sample_005의 raw_text
Expected output: "tax_invoice"
Related module: app/services/mock_extractor.py::classify_document_type
```

```text
Test name: test_classify_unknown
Input: "안녕하세요 이 문서는 회의록입니다"
Expected output: "unknown"
Related module: app/services/mock_extractor.py::classify_document_type
```

## 2. 금액 문자열 파싱 — tests/test_mock_extractor.py

```text
Test name: test_parse_amount_comma
Input: "18,182"
Expected output: 18182
Related module: app/services/mock_extractor.py::parse_amount
```

```text
Test name: test_parse_amount_won_symbol
Input: "₩20,000"
Expected output: 20000
Related module: app/services/mock_extractor.py::parse_amount
```

```text
Test name: test_parse_amount_won_suffix
Input: "500000원"
Expected output: 500000
Related module: app/services/mock_extractor.py::parse_amount
```

```text
Test name: test_parse_amount_empty_returns_none
Input: ""  (및 "금액없음")
Expected output: None (설계 기준: 0이 아니라 None)
Related module: app/services/mock_extractor.py::parse_amount
```

## 3. OCR 텍스트 필드 추출 — tests/test_mock_extractor.py

```text
Test name: test_extract_transaction_date
Input: sample_001의 raw_text
Expected output: extracted.transaction_date == "2026-07-01"
Related module: app/services/mock_extractor.py::MockExtractor.extract
```

```text
Test name: test_extract_vendor_name
Input: sample_001의 raw_text
Expected output: extracted.vendor_name == "스타벅스 강남점"
Related module: app/services/mock_extractor.py::MockExtractor.extract
```

```text
Test name: test_extract_vendor_from_supplier_label
Input: sample_005의 raw_text
Expected output: extracted.vendor_name == "주식회사 테스트소프트" (공급받는자 아님)
Related module: app/services/mock_extractor.py::MockExtractor.extract
```

```text
Test name: test_extract_item_name
Input: sample_001의 raw_text
Expected output: extracted.item_name == "커피, 샌드위치"
Related module: app/services/mock_extractor.py::MockExtractor.extract
```

```text
Test name: test_extract_amounts
Input: sample_001의 raw_text
Expected output: supply_amount==18182, vat_amount==1818, total_amount==20000
Related module: app/services/mock_extractor.py::MockExtractor.extract
```

```text
Test name: test_extract_vat_from_tax_label
Input: sample_005의 raw_text ("세액: 50,000" 라벨)
Expected output: vat_amount == 50000
Related module: app/services/mock_extractor.py::MockExtractor.extract
```

```text
Test name: test_extract_payment_method
Input: sample_001의 raw_text
Expected output: payment_method == "법인카드"
Related module: app/services/mock_extractor.py::MockExtractor.extract
```

```text
Test name: test_missing_payment_method_tracked
Input: sample_005의 raw_text
Expected output: payment_method is None, "payment_method" in missing_fields, confidence_score == 0.88
Related module: app/services/mock_extractor.py::MockExtractor.extract
```

```text
Test name: test_extract_all_samples_match_expected
Input: samples 픽스처의 5건 전체 (parametrize)
Expected output: 각 샘플의 expected 중 document_type, vendor_name, transaction_date,
                 item_name, supply_amount, vat_amount, total_amount, payment_method가
                 추출 결과와 정확히 일치
Related module: app/services/mock_extractor.py::MockExtractor.extract
```

## 4. 계정과목 추천 — tests/test_account_recommender.py

```text
Test name: test_recommend_welfare_from_cafe
Input: sample_001 추출 결과 (스타벅스/커피/샌드위치)
Expected output: account_title=="복리후생비", confidence_score==0.9,
                 alternative_accounts==["접대비"], reason에 "스타벅스" 포함
Related module: app/services/account_recommender.py::AccountRecommender.recommend
```

```text
Test name: test_recommend_travel_from_taxi
Input: sample_003 추출 결과 (택시 — 고유 키워드 1개)
Expected output: account_title=="여비교통비", confidence_score==0.7
Related module: app/services/account_recommender.py::AccountRecommender.recommend
```

```text
Test name: test_recommend_fees_from_saas
Input: sample_004 추출 결과 (SaaS, 구독)
Expected output: account_title=="지급수수료", alternative_accounts==["소프트웨어비"]
Related module: app/services/account_recommender.py::AccountRecommender.recommend
```

```text
Test name: test_recommend_supplies
Input: item_name="사무용품 문구 구매"인 ExtractedDocument (직접 생성)
Expected output: account_title=="소모품비"
Related module: app/services/account_recommender.py::AccountRecommender.recommend
```

```text
Test name: test_recommend_unclassified
Input: vendor_name="ABC상사", item_name="알 수 없는 품목", raw_text에 키워드 없음
Expected output: account_title=="미분류", confidence_score==0.3, alternative_accounts==[]
Related module: app/services/account_recommender.py::AccountRecommender.recommend
```

```text
Test name: test_recommend_none_fields_no_crash
Input: vendor_name=None, item_name=None, raw_text=""인 ExtractedDocument
Expected output: 예외 없이 account_title=="미분류"
Related module: app/services/account_recommender.py::AccountRecommender.recommend
```

## 5. 금액 검증 — tests/test_amount_validator.py

```text
Test name: test_validate_valid_amounts
Input: supply=18182, vat=1818, total=20000
Expected output: is_valid==True, status=="valid", difference==0,
                 expected_total==20000, actual_total==20000
Related module: app/services/amount_validator.py::AmountValidator.validate
```

```text
Test name: test_validate_mismatch
Input: supply=10000, vat=1000, total=12000
Expected output: is_valid==False, status=="mismatch", difference==1000,
                 message에 "불일치" 포함
Related module: app/services/amount_validator.py::AmountValidator.validate
```

```text
Test name: test_validate_unverifiable_missing_vat
Input: supply=10000, vat=None, total=11000
Expected output: is_valid is None, status=="unverifiable", message에 "vat_amount" 포함
Related module: app/services/amount_validator.py::AmountValidator.validate
```

```text
Test name: test_validate_unverifiable_all_missing
Input: supply=None, vat=None, total=None
Expected output: is_valid is None, status=="unverifiable", 예외 없음
Related module: app/services/amount_validator.py::AmountValidator.validate
```

## 6. 전표 초안 생성 — tests/test_voucher_generator.py

```text
Test name: test_debit_account_from_recommendation
Input: sample_001 파이프라인 중간 결과 (복리후생비 추천)
Expected output: voucher.debit_account=="복리후생비",
                 lines[0].line_type=="debit", lines[0].account_title=="복리후생비",
                 lines[0].amount==18182
Related module: app/services/voucher_generator.py::VoucherGenerator.generate
```

```text
Test name: test_vat_line_included_when_vat_positive
Input: sample_001 중간 결과 (vat 1818)
Expected output: 라인 3개, lines[1].account_title=="부가세대급금", lines[1].amount==1818
Related module: app/services/voucher_generator.py::VoucherGenerator.generate
```

```text
Test name: test_no_vat_line_when_vat_zero
Input: vat_amount=0 (supply=10000, total=10000)인 추출 결과
Expected output: 라인 2개 (부가세대급금 라인 없음)
Related module: app/services/voucher_generator.py::VoucherGenerator.generate
```

```text
Test name: test_credit_account_corporate_card
Input: payment_method=="법인카드"
Expected output: credit_account=="미지급금", lines 마지막 라인 line_type=="credit", amount==total
Related module: app/services/voucher_generator.py::VoucherGenerator.generate
```

```text
Test name: test_credit_account_cash
Input: payment_method=="현금"
Expected output: credit_account=="현금"
Related module: app/services/voucher_generator.py::VoucherGenerator.generate
```

```text
Test name: test_debit_credit_balance
Input: sample_001 중간 결과
Expected output: 차변 라인 금액 합 == 대변 라인 금액 합 == 20000
Related module: app/services/voucher_generator.py::VoucherGenerator.generate
```

```text
Test name: test_memo_on_mismatch
Input: validation.status=="mismatch"인 결과 조합
Expected output: voucher.memo=="금액 불일치 확인 필요", validation_status=="mismatch"
Related module: app/services/voucher_generator.py::VoucherGenerator.generate
```

## 7. Excel 파일 생성 — tests/test_excel_exporter.py

```text
Test name: test_excel_file_created
Input: sample_001의 VoucherAnalysisResult, output_dir=tmp_path
Expected output: 반환 경로의 파일이 존재하고 파일명이 voucher_result_ 로 시작,
                 확장자 .xlsx
Related module: app/services/excel_exporter.py::ExcelExporter.export
```

```text
Test name: test_excel_headers
Input: 위와 동일 파일을 openpyxl로 재로딩
Expected output: 시트 "전표마감" 1행 == [문서유형, 거래일자, 거래처, 품목, 공급가액,
                 부가세, 합계금액, 추천 계정과목, 추천 사유, 검증결과, 메모]
Related module: app/services/excel_exporter.py::ExcelExporter.export
```

```text
Test name: test_excel_data_row_exists
Input: 위와 동일
Expected output: 2행 존재, 거래처 셀=="스타벅스 강남점", 합계금액 셀==20000,
                 검증결과 셀=="정상"
Related module: app/services/excel_exporter.py::ExcelExporter.export
```

## 8. 비정상 입력 처리 & 앱 라우트 — tests/test_app.py

```text
Test name: test_health
Input: GET /health
Expected output: 200, {"status": "ok"}
Related module: app/main.py
```

```text
Test name: test_index_page
Input: GET /
Expected output: 200, HTML에 "raw_text"와 샘플 5건 name 포함
Related module: app/main.py
```

```text
Test name: test_analyze_valid_sample
Input: POST /analyze (form raw_text=sample_001)
Expected output: 200, HTML에 "복리후생비"와 "20,000" 또는 "20000" 포함
Related module: app/main.py, app/services/analyzer.py
```

```text
Test name: test_analyze_empty_input_returns_400
Input: POST /analyze (form raw_text="   ")
Expected output: 400, 입력 화면 재렌더 (에러 메시지 포함)
Related module: app/main.py
```

```text
Test name: test_analyze_no_amount_text_no_crash
Input: POST /analyze (raw_text="[영수증]\n어딘가 가게\n거래일자: 2026-07-01\n품목: 뭔가")
Expected output: 200, 검증 결과 "unverifiable" 계열 표시 (금액 3종 None)
Related module: app/main.py, app/services/amount_validator.py
```

```text
Test name: test_analyze_no_date_text_no_crash
Input: POST /analyze (raw_text="[영수증]\n가게\n공급가액: 1,000\n부가세: 100\n합계금액: 1,100")
Expected output: 200, transaction_date 없음에도 정상 렌더 (voucher_date None 허용)
Related module: app/main.py
```

```text
Test name: test_analyze_garbage_text_no_crash
Input: POST /analyze (raw_text="asdf qwer !!!! 1234")
Expected output: 200, document_type unknown·계정 미분류·검증불가로 렌더, 서버 생존
Related module: app/main.py
```

```text
Test name: test_export_returns_xlsx
Input: POST /export (form raw_text=sample_001)
Expected output: 200, Content-Type에 "spreadsheetml" 포함,
                 Content-Disposition에 "voucher_result_" 포함
Related module: app/main.py, app/services/excel_exporter.py
```

## 커버리지 요약

| 영역 | 테스트 수 |
|------|-----------|
| 문서 유형 분류 | 3 |
| 금액 파싱 | 4 |
| 필드 추출 | 9 |
| 계정과목 추천 | 6 |
| 금액 검증 | 4 |
| 전표 생성 | 7 |
| Excel | 3 |
| 라우트·비정상 입력 | 8 |
| **합계** | **44** |
