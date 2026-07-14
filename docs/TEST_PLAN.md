# TEST_PLAN.md

실행: 프로젝트 루트에서 `pytest` (네트워크 불필요, Mock 모드 고정 — `conftest.py`에서 `EXTRACTOR_MODE=mock` 강제).
API 테스트는 `fastapi.testclient.TestClient`(httpx) 사용.

## 1. 테스트 데이터 (샘플 5종 — `app/data/samples.py`에 그대로 수록)

아래 텍스트가 **기대값의 단일 출처**다. 구현·테스트 모두 이 값을 사용한다.

### `receipt_cafe` — 정상 영수증 (카페)
```
[영수증]
스타벅스 강남점
사업자번호: 123-45-67890
일자: 2026-07-01
아메리카노 2 4,500 9,000
공급가액: 9,000
부가세: 900
합계: 9,900
```
기대: type=receipt, vendor=스타벅스 강남점, items 1건, confidence=1.0, 추천 1위=81100 복리후생비(0.5, 스타벅스), 검증=pass, 전표 3라인 balanced.

### `receipt_taxi` — 정상 영수증 (택시)
```
[영수증]
카카오택시
사업자번호: 220-81-62517
일자: 2026-07-02
공급가액: 20,000
부가세: 2,000
합계: 22,000
```
기대: items=[] (V3는 pass/skipped), 추천 1위=81200 여비교통비(0.5, 택시), 검증=pass, 전표 balanced, confidence=6/7≈0.86.

### `tax_invoice_office` — 세금계산서 (사무용품)
```
[세금계산서]
오피스디포 서울지점
사업자번호: 101-86-43125
일자: 2026-06-30
토너 3 30,000 90,000
용지 12 5,000 60,000
공급가액: 150,000
부가세: 15,000
합계: 165,000
```
기대: type=tax_invoice, items 2건, 추천 1위=83000 소모품비(0.6, "오피스, 토너, 용지" 중 매칭 3개면 0.7 — 정확 기대값: 오피스+토너+용지 3개 매칭 → score 0.7), 검증=pass.

### `statement_parts` — 거래명세서 (부품)
```
[거래명세서]
대한부품상사
사업자번호: 305-12-98765
일자: 2026-06-28
베어링부품 10 50,000 500,000
공급가액: 500,000
부가세: 50,000
합계: 550,000
```
기대: type=statement, 추천 1위=14600 원재료(0.5, 부품), 검증=pass.

### `receipt_bad_vat` — 금액 오류 영수증
```
[영수증]
김밥천국 역삼점
사업자번호: 214-06-55555
일자: 2026-07-03
공급가액: 10,000
부가세: 500
합계: 10,500
```
기대: V1 pass(10,000+500=10,500), **V2 fail**(기대 부가세 1,000 vs 실제 500), status=**fail**, 추천 1위=81100 복리후생비(김밥). 전표는 생성되며 balanced=True (금액 자체는 합이 맞으므로 — 검증 fail과 전표 생성은 독립).

## 2. 단위 테스트 목록

### tests/test_mock_extractor.py
| 테스트 | 입력 | 기대 |
|--------|------|------|
| test_extract_receipt_cafe_all_fields | receipt_cafe | 모든 필드 정확 일치 (vendor, biz_no, date, item(아메리카노,2,4500,9000), 9000/900/9900), confidence=1.0, warnings=[] |
| test_detect_tax_invoice_type | tax_invoice_office | document_type == "tax_invoice" |
| test_detect_statement_type | statement_parts | document_type == "statement" |
| test_missing_vat_yields_null_and_warning | receipt_cafe에서 "부가세: 900" 줄 제거 | vat_amount is None, warnings에 "vat_amount" 포함 문자열 존재, 예외 없음 |
| test_date_normalization | 일자를 `2026.7.1`로 변경 | document_date == "2026-07-01" |
| test_no_items_returns_empty_list | receipt_taxi | items == [] |
| test_confidence_partial | receipt_taxi (items 없음 → 6/7) | confidence == 0.86 |

### tests/test_account_recommender.py
| 테스트 | 입력 | 기대 |
|--------|------|------|
| test_single_keyword_match | vendor="카카오택시" | 1위 (81200, score 0.5, reason에 "택시") |
| test_multi_keyword_higher_score | tax_invoice_office 추출 결과 (오피스+토너+용지) | 1위 83000, score 0.7 |
| test_no_match_returns_default | vendor="ABC상사", items=[] | 후보 1개, 83500 잡비, score 0.3 |
| test_candidates_sorted_and_capped | 여러 계정 키워드 섞인 인위적 입력 (예: "스타벅스 택시 문구 접대") | 후보 정확히 3개, score 내림차순 |
| test_none_vendor_no_crash | vendor=None, items=[] | 기본 후보 반환, 예외 없음 |

### tests/test_amount_validator.py
| 테스트 | 입력 (ExtractedDocument 직접 생성) | 기대 |
|--------|------|------|
| test_all_pass | supply=9000, vat=900, total=9900, items 합=9000, 필수 필드 채움 | status=="pass", 4개 모두 passed |
| test_v1_fail_total_mismatch | supply=9000, vat=900, total=10000 | V1 fail, status=="fail", message에 "9900"과 "10000" 포함 |
| test_v2_fail_wrong_vat_rate | receipt_bad_vat 수치 (10000/500/10500) | V2 fail, V1 pass, status=="fail" |
| test_v2_rounding_tolerance | supply=9995, vat=1000 (round(999.5)=1000, 오차 0), total=10995 | V2 pass |
| test_v3_warn_items_mismatch | items 합 8000, supply 9000 (V1/V2/V4 pass 조건) | V3 fail, status=="warn" |
| test_v3_skipped_when_no_items | items=[] | V3 passed, message=="no items, skipped" |
| test_v4_fail_missing_vendor | vendor_name=None | V4 fail, status=="fail" |
| test_none_amounts_fail_not_crash | supply=None, vat=None, total=None | V1/V2 fail, 예외 없음, checks는 항상 4개 |

### tests/test_voucher_builder.py
| 테스트 | 입력 | 기대 |
|--------|------|------|
| test_three_lines_balanced | receipt_cafe 추출값 + 81100 후보 | 라인 3개, 순서(비용→부가세대급금→미지급금), total_debit==total_credit==9900, balanced=True |
| test_no_vat_line_when_vat_zero | vat=0, supply=10000, total=10000 | 라인 2개 (부가세대급금 없음), balanced=True |
| test_description_format | vendor="스타벅스 강남점", type=receipt | 모든 라인 description=="스타벅스 강남점 영수증" |
| test_none_vendor_fallback | vendor=None | description=="거래처미상 영수증" |
| test_unbalanced_when_total_missing | total=None (→0), supply=9000 | balanced==False |

### tests/test_excel_exporter.py
openpyxl `load_workbook(BytesIO(result_bytes))`로 재로딩하여 검증.
| 테스트 | 기대 |
|--------|------|
| test_returns_bytes_openable | 반환값이 bytes이고 load_workbook 성공, 시트명 == ["전표", "검증결과"] |
| test_voucher_sheet_layout | receipt_cafe 결과: "전표" A1=="전표일자", 데이터 3행, C2=="차변", F2==9000 |
| test_validation_sheet_rows | "검증결과" 시트 V1~V4 4행 + 전체 상태 셀 존재 |
| test_filename_from_date | build_filename("2026-07-01") == "voucher_20260701.xlsx"; build_filename(None) == "voucher_draft.xlsx" |

## 3. API 통합 테스트 (tests/test_api.py)

| 테스트 | 요청 | 기대 |
|--------|------|------|
| test_health | GET /health | 200, extractor_mode=="mock" |
| test_index_page | GET / | 200, text/html, "raw_text" 문자열 포함 |
| test_samples_list | GET /api/samples | 200, 5건, id 목록 정확 일치 |
| test_sample_not_found | GET /api/samples/nope | 404, error.code=="SAMPLE_NOT_FOUND" |
| test_extract_endpoint | POST /api/extract (receipt_cafe) | 200, vendor_name=="스타벅스 강남점" |
| test_process_endpoint_pass | POST /api/process (receipt_cafe) | 200, validation.status=="pass", voucher.balanced==true, 후보 1위 81100 |
| test_process_endpoint_fail_sample | POST /api/process (receipt_bad_vat) | 200 (검증 실패는 HTTP 에러가 아님), validation.status=="fail" |
| test_empty_input_400 | POST /api/process {"raw_text": "   "} | 400, error.code=="INVALID_INPUT" |
| test_too_long_input_400 | raw_text 20001자 | 400, INVALID_INPUT |
| test_process_page_renders | POST /process (form, receipt_cafe) | 200, html에 "복리후생비" 포함 |
| test_export_excel_headers | POST /api/export/excel (receipt_cafe JSON) | 200, Content-Type이 spreadsheetml, Content-Disposition에 "voucher_20260701.xlsx" |
| test_export_excel_form | POST /api/export/excel (form-urlencoded) | 200 (result.html 폼 경로 검증) |
| test_llm_mode_without_key | Settings(extractor_mode="llm", api_key=None)로 오버라이드 후 POST /api/extract | 400, error.code=="LLM_NOT_CONFIGURED" |

## 4. 실패 케이스 커버리지 요약

- 입력 계층: 빈 입력, 과대 입력, 없는 샘플 ID
- 추출 계층: 필드 누락(null+warning), 비정형 날짜
- 검증 계층: V1/V2/V4 fail, V3 warn, None 금액
- 전표 계층: vat 0, vendor None, total 누락 시 불균형
- 설정 계층: LLM 모드 키 미설정

## 5. LLM 관련 테스트 정책

- 실 API 호출 테스트는 작성하지 않는다.
- `LLMExtractor`는 `test_llm_mode_without_key`(설정 에러 경로)만 검증한다. 응답 파싱 로직 테스트는 선택(티켓 T-11)이며, anthropic 클라이언트를 `unittest.mock`으로 대체해 고정 JSON 문자열 → `ExtractedDocument` 매핑만 확인한다.
