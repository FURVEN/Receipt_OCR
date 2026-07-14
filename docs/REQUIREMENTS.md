# REQUIREMENTS.md

## 1. 기능 요구사항 (Functional Requirements)

| ID | 요구사항 | 상세 |
|----|---------|------|
| FR-01 | OCR 텍스트 입력 | 웹 폼 textarea에 OCR 결과 텍스트를 붙여넣어 제출할 수 있다. API로는 `POST /api/extract`, `POST /api/process`에 JSON `raw_text`로 전달한다. |
| FR-02 | 샘플 데이터 제공 | 서버에 내장된 샘플 OCR 텍스트 5종(정상 영수증 2, 세금계산서 1, 거래명세서 1, 금액 오류 영수증 1)을 `GET /api/samples`로 조회하고 화면에서 버튼 클릭으로 불러올 수 있다. |
| FR-03 | 문서 타입 판별 | 텍스트 내 키워드로 `receipt`(영수증), `tax_invoice`(세금계산서), `statement`(거래명세서) 중 하나를 자동 판별한다. 판별 불가 시 `receipt`로 처리한다. |
| FR-04 | 필드 구조화 | 거래처명, 사업자번호, 문서일자, 품목 목록(품명/수량/단가/금액), 공급가액, 부가세, 합계금액을 추출한다. 추출 실패 필드는 `null`로 두고 `warnings` 목록에 사유를 남긴다. |
| FR-05 | 계정과목 추천 | 룰 테이블(키워드→계정) 매칭으로 후보 최대 3개를 점수 내림차순으로 반환한다. 각 후보는 계정코드, 계정과목명, 점수(0.0~1.0), 추천 사유(매칭된 키워드 명시)를 포함한다. 매칭이 없으면 기본 후보(잡비, 점수 0.30) 1개를 반환한다. |
| FR-06 | 금액 검증 | 4종 검증(V1 합계 일치, V2 부가세율 10%, V3 품목 합계 일치, V4 필수 필드 존재)을 수행하고 항목별 pass/fail + 전체 상태(pass/warn/fail)를 반환한다. 규칙 정의는 DATA_MODEL.md §5 참조. |
| FR-07 | 전표 초안 생성 | 추출 결과 + 1순위 계정과목으로 차변/대변 분개 라인을 생성한다. 차변 합계 = 대변 합계(balanced) 여부를 포함한다. |
| FR-08 | 통합 처리 API | `POST /api/process` 한 번으로 추출→추천→검증→전표까지 전 파이프라인 결과를 하나의 JSON으로 반환한다. |
| FR-09 | Excel 다운로드 | `POST /api/export/excel`에 `raw_text`를 보내면 파이프라인을 재실행해 전표 시트("전표") + 검증 시트("검증결과")가 담긴 .xlsx를 스트리밍 응답으로 반환한다. |
| FR-10 | 결과 화면 | `POST /process`(폼 제출)로 추출 필드, 계정과목 후보 표, 검증 결과 표, 전표 초안 표, Excel 다운로드 버튼이 있는 HTML 결과 페이지를 렌더링한다. |
| FR-11 | Mock 모드 기본 실행 | 환경변수 없이 `uvicorn app.main:app`만으로 실행 가능해야 한다. 이때 추출기는 MockExtractor다. |
| FR-12 | LLM 추출기 (선택) | `EXTRACTOR_MODE=llm` + `ANTHROPIC_API_KEY` 설정 시 LLM 기반 추출기를 사용한다. 키가 없는데 `llm` 모드면 서버 시작은 되되, 추출 요청 시 400 `LLM_NOT_CONFIGURED` 에러를 반환한다. |

## 2. 비기능 요구사항 (Non-Functional Requirements)

| ID | 요구사항 |
|----|---------|
| NFR-01 | Python 3.12, FastAPI, Pydantic v2, Jinja2, openpyxl, pytest, python-dotenv만 필수 의존성으로 사용한다. LLM용 `anthropic` 패키지는 선택 의존성(extras)이다. |
| NFR-02 | 상태 비저장(stateless): DB·세션·파일 저장 없음. 모든 요청은 입력 텍스트만으로 결정적으로 처리된다 (Excel 파일도 메모리에서 생성 후 즉시 응답). |
| NFR-03 | 단일 문서 처리 응답 시간: Mock 모드에서 1초 이내 (로컬 기준). |
| NFR-04 | 서비스 계층(`app/services/`)은 FastAPI에 의존하지 않는다 (순수 Python — 단위 테스트가 HTTP 없이 가능해야 함). |
| NFR-05 | 모든 금액은 `int`(원 단위)로 처리한다. 소수점·float 금액 사용 금지. |
| NFR-06 | 에러 응답은 전 API 공통 JSON 형식 `{"error": {"code": "...", "message": "..."}}`을 따른다 (API_SPEC.md §5). |
| NFR-07 | pytest 전체 테스트가 네트워크 없이 통과해야 한다 (LLM 관련 테스트는 mock 처리). |
| NFR-08 | 코드/주석/에러 메시지는 영어, 화면(HTML)·Excel 표기는 한국어를 기본으로 한다. |

## 3. 제외 범위 (Out of Scope)

- 실제 OCR 엔진 연동 (이미지/PDF 업로드 없음 — 텍스트 입력만)
- 실제 ERP/SAP/더존 연동, RPA 실행
- DB 저장, 사용자 계정, 로그인, 이력 관리
- 다중 문서 일괄(batch) 처리
- 계정과목 마스터의 회계 기준 정합성 (룰 테이블은 데모용 8개 계정만)
- 부가세 신고 서식, 원천세 등 실제 세무 처리
- 배포 인프라 (Docker, CI/CD) — README의 로컬 실행 방법까지만

## 4. MVP 완료 기준 (Definition of Done)

1. `pip install -r requirements.txt && uvicorn app.main:app` 만으로 서버가 뜬다 (환경변수 불필요).
2. 브라우저에서 `http://localhost:8000` 접속 → 샘플 선택 → 처리 → 결과 화면 → Excel 다운로드까지 클릭만으로 완주된다.
3. 금액 오류 샘플(`sample_bad_vat`) 처리 시 검증 결과가 `fail`로 표시된다.
4. `pytest` 실행 시 TEST_PLAN.md에 정의된 전체 테스트가 통과한다.
5. 다운로드한 .xlsx를 Excel에서 열면 "전표" 시트에 차변/대변 라인이, "검증결과" 시트에 4종 검증 결과가 보인다.
6. README.md에 설치, 실행, 테스트, 화면 캡처(또는 데모 시나리오) 설명이 있다.
