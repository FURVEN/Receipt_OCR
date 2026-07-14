# CODEX_REVIEW_CHECKLIST.md

전 티켓(T0~T9) 구현 완료 후 Codex가 스스로 점검하는 체크리스트.
**모든 항목을 실제로 실행·확인**하고, 하나라도 실패하면 해당 티켓으로 돌아가 수정한 뒤 처음부터 다시 점검한다.

## 1. 실행 검증

- [ ] 깨끗한 가상환경에서 `pip install -r requirements.txt`가 에러 없이 성공한다.
- [ ] `.env` 파일과 API 키가 없는 상태에서 `python run.py`가 성공하고 서버가 유지된다.
- [ ] `GET http://127.0.0.1:8000/health` → `{"status": "ok"}`.
- [ ] `GET /` 입력 화면이 정상 표시된다 (textarea, 샘플 선택, 분석 버튼).
- [ ] 샘플 선택 드롭다운에 5건("카페 영수증" ~ "전자세금계산서")이 보이고, 불러오기 시 textarea가 채워진다.
- [ ] 샘플 1 분석 실행 시 결과 화면에 6개 섹션(원본 텍스트, 추출 JSON, 추천 계정과목, 금액 검증, 전표 초안, Excel 버튼)이 모두 표시된다.
- [ ] 결과 화면에 "복리후생비", 합계 20,000, 검증 "valid"(정상 배지)가 보인다.
- [ ] Excel 다운로드 클릭 시 `voucher_result_YYYYMMDD_HHMMSS.xlsx`가 다운로드되고 `outputs/`에도 생성된다.
- [ ] 다운로드한 파일을 열면 "전표마감" 시트에 헤더 11개 + 데이터 1행이 있다.
- [ ] 빈 텍스트 제출 → 400 + 에러 메시지, 의미 없는 텍스트("asdf") 제출 → 200 결과 화면. 두 경우 모두 서버가 죽지 않는다.

## 2. 테스트 검증

- [ ] `pytest -q` 전체 통과 (실패 0, 에러 0).
- [ ] 전체 실행 시간 10초 이내, 네트워크 차단 상태에서도 통과.
- [ ] docs/TEST_CASES.md의 44개 테스트가 이름 그대로 존재한다 (`pytest --collect-only -q`로 확인).
- [ ] MockExtractor 테스트 통과 (분류 3 + 파싱 4 + 추출 9).
- [ ] AccountRecommender 테스트 통과 (6).
- [ ] AmountValidator 테스트 통과 (4).
- [ ] VoucherGenerator 테스트 통과 (7).
- [ ] ExcelExporter 테스트 통과 (3) — 테스트가 `outputs/`가 아닌 tmp_path에 파일을 쓴다.
- [ ] 라우트·비정상 입력 테스트 통과 (8).

## 3. MVP 범위 검증 (추가하지 않았는지 확인)

- [ ] 실제 OCR API(이미지/PDF 업로드 포함)를 추가하지 않았다.
- [ ] 실제 LLM API 호출이 기본 실행 경로에 없다 (외부 네트워크 호출 0건).
- [ ] DB(SQLite 포함)를 추가하지 않았다.
- [ ] 로그인/회원가입/세션 기능을 추가하지 않았다.
- [ ] React/Vue/Next.js 및 외부 CSS/JS 프레임워크(CDN 포함)를 추가하지 않았다.
- [ ] requirements.txt에 명시된 것 외의 라이브러리를 추가하지 않았다.
- [ ] 회계 규칙을 설계 범위(합계 일치 검증, 룰 6종+미분류, 3라인 분개) 이상으로 확장하지 않았다.
- [ ] README와 화면 문구가 실제 세무/회계 검증 시스템처럼 과장되어 있지 않다 ("Mock 기반 포트폴리오 MVP" 명시).

## 4. 코드 구조 검증

- [ ] 서비스 로직이 전부 `app/services/` 아래에 있고, 이 디렉터리에서 `fastapi`/`starlette` import가 없다 (`grep -r "fastapi" app/services/` 결과 0건).
- [ ] Pydantic 모델이 전부 `app/models.py`에 있다.
- [ ] 라우트 핸들러는 `analyzer.analyze()` / `ExcelExporter.export()`만 호출하고 비즈니스 로직을 직접 갖지 않는다.
- [ ] 금액이 전 구간 int로 처리된다 (float 금액 없음).
- [ ] `samples/sample_ocr_texts.json`이 docs/SAMPLE_DATA_SPEC.md와 정확히 일치한다.

## 5. 포트폴리오 검증

- [ ] README만 읽고 프로젝트 목적(증빙 처리 자동화, RPA→AX 전환 포트폴리오)을 이해할 수 있다.
- [ ] README에 RPA 경험과 AI Automation의 연결점(비정형 문서 해석을 AI로 보완, 향후 RPA Bot이 ERP 입력 담당)이 서술되어 있다.
- [ ] README의 실행 명령(`pip install -r requirements.txt` / `python run.py` / `pytest`)이 실제로 그대로 동작한다.
- [ ] 실행 화면만으로 시연 가능하다 (입력 → 분석 → Excel까지 클릭 완주).
- [ ] 향후 확장 계획(OCR API, LLM, ERP/SAP, RPA Bot, 승인 워크플로우)이 README에 명확히 있다.
- [ ] 폴더 구조가 AGENTS.md의 Project Structure와 일치해 코드 구조를 설명할 수 있다.

## 6. 최종 확인

- [ ] AGENTS.md의 Definition of Done 8개 항목이 전부 충족된다.
- [ ] `git status` 기준 outputs/*.xlsx, .env, __pycache__가 추적되지 않는다 (.gitignore 동작).
