# IMPLEMENTATION_TICKETS.md

> **[2026-07-06 지위 변경]** 본 문서는 **Phase 0 (Local Prototype) 전용** 티켓이다. 프로젝트의 최종 목표는 클라우드 Private Beta로 변경되었다 (docs/ROADMAP.md 참조). 전체 구현 순서는 `docs/IMPLEMENTATION_TICKETS_PHASE1.md`를 따르며, 그 P1-T1이 본 문서의 T0~T9 실행을 포함한다. **P1-T1에 명시된 검토 반영 사항(대변 계정 미지급금 고정, 샘플 로딩 JS 제거, utf-8 명시 등)이 본 문서의 내용보다 우선한다.**
>
> **문서 우선순위**: 본 문서는 Phase 0 구현 기준이다. `docs/` 내 1차 설계 문서(DATA_MODEL.md, API_SPEC.md, FOLDER_STRUCTURE.md, TEST_PLAN.md)와 충돌하는 내용은 **본 문서 · SAMPLE_DATA_SPEC.md · TEST_CASES.md · AGENTS.md가 우선**한다.
>
> Codex 실행 지침: T0부터 순서대로 구현한다. 각 티켓 완료 시 Test command를 실행해 통과를 확인한 뒤 다음 티켓으로 진행한다. 작업 디렉터리는 프로젝트 루트(`D:\AI_Native_Project`)다.

---

```text
Ticket ID: T0
Goal: FastAPI 기반 프로젝트 기본 골격을 만들고, API 키 없이 서버가 뜨는 상태를 만든다.

Files to create or modify:
- app/__init__.py
- app/main.py
- app/config.py
- app/models.py            (빈 파일 또는 주석만 — T1에서 채움)
- app/services/__init__.py
- app/templates/index.html (최소 골격 — T6에서 완성)
- app/templates/result.html (최소 골격 — T6에서 완성)
- app/static/style.css     (빈 파일 가능)
- samples/sample_ocr_texts.json
- outputs/.gitkeep
- requirements.txt
- .env.example
- .gitignore
- run.py
- README.md                (제목 + "구현 중" 한 줄 — T9에서 완성)

Detailed instructions:
1. requirements.txt: fastapi, uvicorn[standard], jinja2, pydantic, openpyxl,
   python-dotenv, pytest, httpx, python-multipart — 한 줄에 하나씩.
2. app/config.py: load_dotenv() 호출 후 Settings 클래스 정의.
   필드: extractor_mode: str = "mock" (env EXTRACTOR_MODE),
        anthropic_api_key: str | None = None (env ANTHROPIC_API_KEY).
   get_settings() -> Settings 함수 제공. .env가 없어도 기본값으로 동작해야 한다.
3. app/main.py: FastAPI 앱 생성, Jinja2Templates("app/templates"),
   StaticFiles("app/static") 마운트.
   라우트 2개: GET /health -> {"status": "ok"},
              GET / -> index.html 렌더 (samples 목록을 컨텍스트로 전달).
   샘플 로딩: 앱 시작 시 samples/sample_ocr_texts.json을 utf-8로 읽어
   모듈 레벨 상수 SAMPLES(list)로 보관.
4. samples/sample_ocr_texts.json: docs/SAMPLE_DATA_SPEC.md의 5개 샘플 객체
   (id, name, raw_text, expected)를 배열로 그대로 수록. 인코딩 utf-8.
5. run.py: uvicorn.run("app.main:app", host="127.0.0.1", port=8000, reload=True)
   를 실행하는 5줄 이내 스크립트.
6. .env.example: EXTRACTOR_MODE=mock / ANTHROPIC_API_KEY= 두 줄.
7. .gitignore: .env, __pycache__/, .pytest_cache/, outputs/*.xlsx

Acceptance criteria:
- python run.py 로 서버가 뜬다 (환경변수·.env 없이).
- GET /health 가 {"status": "ok"} 를 반환한다.
- GET / 가 200으로 HTML을 반환한다.
- samples/sample_ocr_texts.json에 샘플 5건이 있다.

Test command: python -c "from app.main import app, SAMPLES; assert len(SAMPLES) == 5"

Do not do:
- DB, 로그인, 프론트엔드 프레임워크 추가 금지.
- T1 이후 티켓의 로직을 미리 구현하지 않는다.
```

---

```text
Ticket ID: T1
Goal: 전 파이프라인에서 사용할 Pydantic 모델을 app/models.py에 정의한다.

Files to create or modify:
- app/models.py

Detailed instructions:
1. 공통 타입: DocumentType = Literal["receipt", "tax_invoice", "unknown"],
   ValidationStatus = Literal["valid", "mismatch", "unverifiable"],
   LineType = Literal["debit", "credit"].
2. 모델 7개를 정의한다. 금액은 전부 int | None (원 단위, float 금지).
   - OcrInput: raw_text: str
   - ExtractedDocument: document_type: DocumentType,
     transaction_date: str | None ("YYYY-MM-DD"), vendor_name: str | None,
     item_name: str | None, supply_amount: int | None, vat_amount: int | None,
     total_amount: int | None, payment_method: str | None,
     confidence_score: float (0.0~1.0), missing_fields: list[str],
     raw_text: str
   - AccountRecommendation: account_title: str, reason: str,
     confidence_score: float, alternative_accounts: list[str]
   - AmountValidationResult: is_valid: bool | None (None=검증불가),
     status: ValidationStatus, expected_total: int | None,
     actual_total: int | None, difference: int | None, message: str
   - VoucherLine: line_type: LineType, account_title: str, amount: int,
     description: str
   - VoucherDraft: voucher_date: str | None, vendor_name: str | None,
     description: str, debit_account: str, credit_account: str,
     supply_amount: int, vat_amount: int, total_amount: int,
     evidence_type: str, validation_status: ValidationStatus, memo: str,
     lines: list[VoucherLine]
   - VoucherAnalysisResult: extracted: ExtractedDocument,
     recommendation: AccountRecommendation,
     validation: AmountValidationResult, voucher: VoucherDraft

Acceptance criteria:
- python -c "from app.models import VoucherAnalysisResult" 성공.
- VoucherLine(line_type="wrong", ...) 생성 시 ValidationError 발생.

Test command: python -c "from app.models import OcrInput, ExtractedDocument, AccountRecommendation, AmountValidationResult, VoucherLine, VoucherDraft, VoucherAnalysisResult"

Do not do:
- 모델에 비즈니스 로직(검증 계산, 추천 등) 메서드를 넣지 않는다.
- ORM, DB 관련 필드 추가 금지.
```

---

```text
Ticket ID: T2
Goal: 정규식·키워드 기반 MockExtractor를 구현한다.

Files to create or modify:
- app/services/mock_extractor.py

Detailed instructions:
1. 모듈 함수 2개 + 클래스 1개를 구현한다 (함수는 테스트에서 직접 호출된다).
   - parse_amount(text: str) -> int | None
     "18,182" -> 18182, "₩20,000" -> 20000, "500000원" -> 500000.
     규칙: 문자열에서 숫자만 추출(콤마·₩·원·공백 제거) 후 int.
     숫자가 하나도 없거나 빈 문자열이면 None (0 아님 — 설계 확정).
   - classify_document_type(raw_text: str) -> DocumentType
     "세금계산서" 포함 -> "tax_invoice"; "영수증" 포함 -> "receipt";
     둘 다 없으면 -> "unknown".
   - class MockExtractor: extract(raw_text: str) -> ExtractedDocument
2. 필드 추출 규칙 (라벨은 줄 단위로 검색, 첫 매치 사용):
   - transaction_date: 정규식 (\d{4})[-./](\d{1,2})[-./](\d{1,2}) 첫 매치를
     zero-pad 하여 "YYYY-MM-DD".
   - vendor_name: "공급자:" 라벨 줄이 있으면 그 값(strip).
     없으면 "[...]" 헤더 줄·빈 줄·라벨 줄(콜론 ":" 포함 줄)을 제외한 첫 줄.
   - item_name: "품목:" 라벨 줄의 값 전체 (예: "커피, 샌드위치" — 분리하지 않고 문자열 그대로).
   - supply_amount: "공급가액" 라벨 줄에 parse_amount 적용.
   - vat_amount: "부가세" 또는 "세액" 라벨 줄에 parse_amount 적용.
   - total_amount: "합계금액" 또는 "합계" 또는 "총액" 라벨 줄에 parse_amount 적용.
   - payment_method: "결제수단:" 라벨 줄의 값. 없으면 None.
3. missing_fields: 추적 대상 8개 필드(document_type, transaction_date,
   vendor_name, item_name, supply_amount, vat_amount, total_amount,
   payment_method) 중 값이 None이거나 document_type=="unknown"인 필드명 목록.
4. confidence_score = (8 - len(missing_fields)) / 8, 소수 둘째 자리 반올림.
5. 어떤 입력(빈 문자열, 의미 없는 텍스트, 이모지 등)에도 예외를 던지지 않는다.
   추출 실패 필드는 전부 None + missing_fields로 처리한다.
6. raw_text 필드에 입력 원문을 그대로 담는다.

Acceptance criteria:
- docs/SAMPLE_DATA_SPEC.md의 5개 샘플 각각에 대해 expected와 일치하는
  document_type / vendor_name / transaction_date / 금액 3종이 추출된다.
- extract("") 가 예외 없이 document_type=="unknown", confidence_score==0.0
  (payment 등 전 필드 missing) 을 반환한다.

Test command: python -c "from app.services.mock_extractor import MockExtractor, parse_amount, classify_document_type; assert parse_amount('₩20,000') == 20000; assert classify_document_type('전자세금계산서') == 'tax_invoice'"

Do not do:
- LLM/외부 API 호출 코드 삽입 금지.
- 추출 실패 시 예외 발생 금지 (None + missing_fields 원칙).
```

---

```text
Ticket ID: T3
Goal: 키워드 룰 기반 계정과목 추천기를 구현한다.

Files to create or modify:
- app/services/account_recommender.py

Detailed instructions:
1. 모듈 상수 ACCOUNT_RULES: list[dict] — 아래 순서 그대로 정의.
   {"account_title": "복리후생비", "keywords": ["커피","카페","스타벅스","식당","음식","점심","저녁","식대","샌드위치"], "alternatives": ["접대비"]}
   {"account_title": "여비교통비", "keywords": ["택시","버스","지하철","교통","주차","KTX"], "alternatives": []}
   {"account_title": "지급수수료", "keywords": ["소프트웨어","SaaS","구독","라이선스","유지보수"], "alternatives": ["소프트웨어비"]}
   {"account_title": "소모품비", "keywords": ["사무용품","문구","프린터","토너","용지"], "alternatives": []}
   {"account_title": "교육훈련비", "keywords": ["교육","강의","세미나","수강"], "alternatives": []}
   {"account_title": "통신비", "keywords": ["통신","인터넷","휴대폰"], "alternatives": []}
2. class AccountRecommender: recommend(extracted: ExtractedDocument) -> AccountRecommendation
   - 매칭 대상 텍스트 = (vendor_name or "") + " " + (item_name or "") + " " + raw_text.
   - 대소문자 무시 부분 문자열 매칭 (SaaS 등 영문 키워드 대비 lower() 비교).
   - 계정별 매칭된 "고유 키워드 수" n을 세고, n>=1인 계정 중 n이 가장 큰 계정을 선택.
     동률이면 ACCOUNT_RULES 정의 순서가 앞선 계정 선택.
   - confidence_score: n==1 -> 0.7, n>=2 -> 0.9.
   - reason: "키워드 매칭: " + ", ".join(매칭 키워드) (룰 정의 순서대로).
   - alternative_accounts: 선택된 룰의 alternatives 그대로.
   - 매칭 계정이 없으면: account_title="미분류", confidence_score=0.3,
     reason="매칭되는 키워드 없음", alternative_accounts=[].

Acceptance criteria:
- "스타벅스 커피" -> 복리후생비 (키워드 2개, 0.9, alternatives ["접대비"]).
- "택시 이용료" -> 여비교통비.
- "SaaS 구독료" -> 지급수수료 (alternatives ["소프트웨어비"]).
- "알 수 없는 품목" -> 미분류 0.3.
- vendor_name=None, item_name=None 입력에도 예외 없음.

Test command: python -c "from app.services.account_recommender import AccountRecommender, ACCOUNT_RULES; assert len(ACCOUNT_RULES) == 6"

Do not do:
- ML 모델·LLM 호출 금지. 룰 테이블 외 추론 로직 추가 금지.
- 계정과목 마스터를 6+미분류 이상으로 확장하지 않는다.
```

---

```text
Ticket ID: T4
Goal: 공급가액 + 부가세 = 합계금액 검증기를 구현한다.

Files to create or modify:
- app/services/amount_validator.py

Detailed instructions:
1. class AmountValidator: validate(extracted: ExtractedDocument) -> AmountValidationResult
2. 분기 규칙 (오차 허용 없음, 정확 일치):
   - supply_amount, vat_amount, total_amount 중 하나라도 None:
     is_valid=None, status="unverifiable", expected_total=None,
     actual_total=total_amount, difference=None,
     message="금액 누락으로 검증 불가: {누락 필드명 콤마 목록}"
   - 세 값 모두 존재하고 supply + vat == total:
     is_valid=True, status="valid", expected_total=supply+vat,
     actual_total=total, difference=0,
     message="금액 검증 통과: 공급가액 + 부가세 = 합계금액"
   - 불일치:
     is_valid=False, status="mismatch", expected_total=supply+vat,
     actual_total=total, difference=total-(supply+vat),
     message="금액 불일치: 기대 합계 {expected_total}, 실제 {actual_total} (차이 {difference})"
3. 어떤 입력에도 예외를 던지지 않는다.

Acceptance criteria:
- 18182 + 1818 = 20000 -> status "valid", difference 0.
- 10000 + 1000 vs total 12000 -> "mismatch", difference 1000.
- vat_amount=None -> "unverifiable", is_valid None.

Test command: python -c "from app.services.amount_validator import AmountValidator"

Do not do:
- 부가세율(10%) 검증, 반올림 보정 등 추가 회계 규칙 구현 금지 (MVP 범위 밖).
```

---

```text
Ticket ID: T5
Goal: 추출·추천·검증 결과로 전표 초안을 생성한다.

Files to create or modify:
- app/services/voucher_generator.py

Detailed instructions:
1. class VoucherGenerator: generate(extracted, recommendation, validation) -> VoucherDraft
2. 금액: None은 0으로 치환한 값을 supply/vat/total 필드에 사용한다.
3. lines 구성 (이 순서):
   - debit  / recommendation.account_title / supply / description
   - debit  / "부가세대급금" / vat  — vat이 0이면 이 라인은 생성하지 않는다.
   - credit / credit_account / total
4. credit_account 결정: payment_method가 "법인카드" -> "미지급금",
   "현금" -> "현금", 그 외(None 포함) -> "미지급금".
5. debit_account = recommendation.account_title (요약 필드),
   credit_account = 위 4의 결과.
6. description = "{vendor_name or '거래처미상'} / {item_name or '품목미상'}".
   모든 라인의 description에 동일 값 사용.
7. voucher_date = extracted.transaction_date (None 허용).
8. evidence_type: receipt -> "영수증", tax_invoice -> "전자세금계산서",
   unknown -> "기타증빙".
9. validation_status = validation.status.
10. memo 규칙:
    - validation.status=="mismatch" -> "금액 불일치 확인 필요"
    - validation.status=="unverifiable" -> "누락 필드 확인 필요: " + 콤마 목록
    - missing_fields만 있고 금액은 valid -> "누락 필드: " + 콤마 목록
    - 문제 없음 -> ""

Acceptance criteria:
- 샘플 1(카페): 라인 3개(복리후생비 18182 / 부가세대급금 1818 / 미지급금 20000),
  차변 합계 == 대변 합계 == 20000.
- vat=0 입력 시 라인 2개.
- payment_method=None이어도 예외 없이 credit "미지급금".

Test command: python -c "from app.services.voucher_generator import VoucherGenerator"

Do not do:
- 복식부기 완전성 검증, 계정코드 체계, 다중 전표 분할 구현 금지.
- 금액 불일치 시 임의 보정 금지 (불일치 그대로 두고 memo로 표시).
```

---

```text
Ticket ID: T6
Goal: 입력 화면과 분석 결과 화면(HTML)을 완성하고 전체 파이프라인을 라우트로 연결한다.

Files to create or modify:
- app/services/analyzer.py
- app/main.py (라우트 추가)
- app/templates/index.html
- app/templates/result.html
- app/static/style.css

Detailed instructions:
1. app/services/analyzer.py: analyze(raw_text: str) -> VoucherAnalysisResult
   - raw_text.strip()이 빈 문자열이면 ValueError("raw_text is empty") 발생.
   - MockExtractor -> AccountRecommender -> AmountValidator -> VoucherGenerator
     순서로 호출해 VoucherAnalysisResult 조립. 라우트는 이 함수만 호출한다.
2. index.html:
   - textarea name="raw_text" rows=14
   - 샘플 선택 <select id="sample-select"> + "샘플 불러오기" 버튼.
     서버가 넘긴 SAMPLES를 <script>에 JSON으로 임베드(json 필터 또는 tojson)하고,
     버튼 클릭 시 선택된 샘플의 raw_text를 textarea에 채우는 인라인 JS 10줄 이내.
   - "분석 실행" 버튼 -> POST /analyze (form).
   - 에러 메시지 변수(error)가 있으면 상단에 빨간 박스 표시.
3. app/main.py 라우트 추가:
   - POST /analyze: form 필드 raw_text -> analyzer.analyze() -> result.html 렌더.
     ValueError 시 index.html을 error 메시지와 함께 400으로 재렌더.
   - 예상치 못한 예외는 500과 함께 index.html에 "처리 중 오류가 발생했습니다" 표시
     (서버는 죽지 않는다).
4. result.html 섹션 순서:
   ① 원본 OCR 텍스트 (pre 태그)
   ② 추출 결과 JSON (extracted.model_dump_json(indent=2)를 pre로 표시)
   ③ 추천 계정과목 (계정/사유/신뢰도/대안 표)
   ④ 금액 검증 결과 (status 배지: valid=초록, mismatch=빨강, unverifiable=주황 + message)
   ⑤ 전표 초안 (lines 표: 차대/계정/금액/적요 + 요약 필드)
   ⑥ "Excel 다운로드" 버튼 -> POST /export, hidden input에 raw_text 보존
5. style.css: 표 테두리, th 배경색, 배지 3색 — 30줄 이내 최소 스타일.

Acceptance criteria:
- 브라우저에서 샘플 선택 -> 분석 -> 결과 6개 섹션 표시까지 완주된다.
- 빈 입력 제출 시 400 + 입력 화면에 에러 메시지.
- 의미 없는 텍스트("asdf") 제출 시에도 200 결과 화면 표시 (unknown/미분류/검증불가).

Test command: python -c "from app.services.analyzer import analyze; r = analyze('[영수증]\n스타벅스 강남점\n거래일자: 2026-07-01\n품목: 커피\n공급가액: 18,182\n부가세: 1,818\n합계금액: 20,000\n결제수단: 법인카드'); assert r.validation.status == 'valid'"

Do not do:
- React/Vue/Next.js, 외부 CSS/JS 프레임워크(CDN 포함) 사용 금지.
- fetch 기반 SPA 구조 금지 — form 제출 방식 유지.
```

---

```text
Ticket ID: T7
Goal: openpyxl로 전표 마감 Excel 파일을 생성하고 다운로드 라우트를 제공한다.

Files to create or modify:
- app/services/excel_exporter.py
- app/main.py (라우트 추가)

Detailed instructions:
1. class ExcelExporter: export(result: VoucherAnalysisResult, output_dir: str = "outputs") -> str
   - 반환값: 생성된 파일의 경로.
   - 시트명 "전표마감". 1행 헤더(굵게): 문서유형, 거래일자, 거래처, 품목,
     공급가액, 부가세, 합계금액, 추천 계정과목, 추천 사유, 검증결과, 메모 (11열).
   - 2행에 데이터 1행: evidence_type, transaction_date, vendor_name, item_name,
     supply/vat/total(숫자 서식 #,##0), account_title, reason,
     검증결과(valid->"정상", mismatch->"불일치", unverifiable->"검증불가"), memo.
     None 값은 빈 문자열로 기록.
   - 열 너비: 금액 3열 14, 사유·메모 30, 나머지 16.
   - 파일명: voucher_result_YYYYMMDD_HHMMSS.xlsx (datetime.now() 기준).
   - output_dir가 없으면 os.makedirs(exist_ok=True)로 생성.
2. app/main.py: POST /export — form 필드 raw_text 수신 -> analyzer.analyze()
   재실행 -> ExcelExporter.export() -> FileResponse(경로, filename=파일명,
   media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet").
3. 파일 생성 실패(권한 등) 시 예외를 잡아 500 JSON
   {"error": {"code": "EXPORT_FAILED", "message": "..."}} 반환 — 서버는 죽지 않는다.

Acceptance criteria:
- 결과 화면에서 다운로드 버튼 클릭 시 xlsx 파일이 다운로드된다.
- outputs/ 아래에 voucher_result_*.xlsx 파일이 생성된다.
- 생성 파일을 openpyxl로 다시 열면 헤더 11개와 데이터 1행이 있다.

Test command: python -c "from app.services.excel_exporter import ExcelExporter"

Do not do:
- 다중 문서 배치 내보내기, 시트 추가 디자인(차트/조건부서식) 금지.
- outputs/ 외 경로에 파일 쓰기 금지.
```

---

```text
Ticket ID: T8
Goal: 핵심 로직 전체에 대한 pytest 테스트를 작성한다.

Files to create or modify:
- tests/__init__.py
- tests/conftest.py
- tests/test_mock_extractor.py
- tests/test_account_recommender.py
- tests/test_amount_validator.py
- tests/test_voucher_generator.py
- tests/test_excel_exporter.py
- tests/test_app.py

Detailed instructions:
1. docs/TEST_CASES.md에 정의된 모든 테스트를 정의된 이름 그대로 구현한다.
2. conftest.py:
   - samples 픽스처: samples/sample_ocr_texts.json 로드.
   - client 픽스처: fastapi.testclient.TestClient(app).
   - tmp_output_dir 픽스처: pytest tmp_path 사용 — Excel 테스트는
     outputs/ 대신 tmp_path에 쓰도록 export(result, output_dir=tmp_path)를 호출.
3. 모든 테스트는 네트워크·외부 API 없이 통과해야 하며 전체 실행 10초 이내여야 한다.

Acceptance criteria:
- pytest 전체 통과.
- docs/TEST_CASES.md의 테스트 이름과 1:1 대응된다.

Test command: pytest -q

Do not do:
- 실제 LLM/OCR API 호출 테스트 작성 금지.
- 테스트 통과를 위해 서비스 로직의 정의된 규칙을 변경하지 않는다
  (규칙과 기대값이 충돌하면 docs/SAMPLE_DATA_SPEC.md 기준으로 수정).
```

---

```text
Ticket ID: T9
Goal: 포트폴리오 제출 가능한 README.md로 완성한다.

Files to create or modify:
- README.md

Detailed instructions:
1. docs/README_PORTFOLIO_MESSAGE.md의 메시지·문구를 본문에 반영해 작성한다.
2. 필수 섹션 순서: 프로젝트 소개(한 줄 소개 포함) / 개발 배경 / 문제 정의 /
   주요 기능 / 기술 스택 / 아키텍처(텍스트 다이어그램: 입력→추출→추천→검증→전표→Excel) /
   실행 방법 / 테스트 실행 방법 / 샘플 입력·출력 / 향후 확장 계획 /
   포트폴리오 관점에서의 의미.
3. 실행 방법은 실제 동작 명령과 정확히 일치해야 한다:
   pip install -r requirements.txt / python run.py / pytest,
   접속 주소 http://127.0.0.1:8000.
4. 샘플 입력·출력: 샘플 1(카페 영수증)의 raw_text와 분석 결과 JSON 요약을 수록.
5. "실제 OCR/ERP 연동 없음, Mock 기반 MVP"임을 명시한다 — 과장 금지.

Acceptance criteria:
- README만 보고 신규 환경에서 설치→실행→테스트가 가능하다.
- docs/CODEX_REVIEW_CHECKLIST.md의 "포트폴리오 검증" 항목을 모두 충족한다.

Test command: pytest -q

Do not do:
- 실제 기업 도입 사례·성능 수치 등 검증 불가한 주장 작성 금지.
- 배포(Docker/CI) 안내 추가 금지.
```
