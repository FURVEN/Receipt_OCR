# ROADMAP.md — Local MVP → Private Beta 전환 설계

> 2026-07-06 방향 전환: 최종 목표를 "로컬 포트폴리오 MVP"에서 **소수 사용자 대상 클라우드 Private Beta 서비스**로 변경한다.
> 기존 설계는 폐기하지 않고 **Phase 0 (Local Prototype)** 으로 재분류한다.
> 문서 우선순위: AGENTS.md → FINAL_HANDOVER.md의 최신 확장 주석 → 본 문서 → Phase 5/3~4/2/1 티켓 → IMPLEMENTATION_TICKETS.md(Phase 0) → SAMPLE_DATA_SPEC.md / TEST_CASES.md.

---

## 1. 기존 설계 영향 분석

| 기존 설계 요소 | 판정 | 사유 / 조치 |
|---------------|------|------------|
| `app/services/` 5종 (mock_extractor, account_recommender, amount_validator, voucher_generator, excel_exporter) | **유지** | 핵심 자산. Phase 1에서도 변경 없이 그대로 호출된다 (서비스 계층 분리 원칙의 수혜). |
| `app/services/analyzer.py` (파이프라인) | **유지** | 시그니처 유지. Phase 1에서는 Job 서비스가 이것을 호출해 결과를 DB에 저장. |
| `app/models.py` (Pydantic 파이프라인 모델 7종) | **유지** | API/화면/DB 저장(JSON)에 계속 사용. DB 테이블 모델과는 별도 파일로 분리. |
| `samples/sample_ocr_texts.json` + SAMPLE_DATA_SPEC.md | **유지** | 테스트 기대값의 단일 출처 + 신규 사용자 온보딩용 샘플로 재사용. |
| TEST_CASES.md의 로직 테스트 (분류/파싱/추출/추천/검증/전표/Excel) | **유지** | Phase 1에서도 회귀 테스트로 그대로 실행. |
| MockExtractor 기본 실행 (API 키 없이 개발) | **유지** | 실제 Provider가 추가된 뒤에도 네트워크 없는 기본값과 회귀 기준으로 유지. |
| `app/main.py` 라우트 (`/`, `/analyze`, `/export`) | **수정** | 익명 단발 처리 → 로그인 필수 + Job 생성/조회 구조로 개편. `/health`만 공개 유지. |
| 템플릿 (index/result) | **수정** | 유지하되 로그인/대시보드/Job 상세 템플릿 추가. index는 "새 분석" 화면으로 이동. |
| `app/config.py` | **수정** | DATABASE_URL, SECRET_KEY, INVITE_CODE, STORAGE_* , JOB_DAILY_LIMIT 등 설정 확장. |
| ExcelExporter의 `outputs/` 로컬 저장 | **수정** | 로컬 개발에서는 유지, 프로덕션에서는 Storage 백엔드(비공개 버킷)에 저장. bytes 반환 + 저장 위치 분리. |
| "DB 없음 / 무저장 / 로그인 없음" 원칙 (NFR-02 등) | **폐기** (최종 목표 기준) | Phase 0에만 적용. Phase 1부터 DB·Storage·인증 필수. |
| "하루 안에 완성" 제약 | **폐기** | Phase 0에만 적용. Phase 1은 주 단위 마일스톤. |
| 익명 사용자 즉시 분석 흐름 | **폐기** | 개인정보(영수증) 저장이 시작되므로 인증 없는 처리 경로는 닫는다. |
| AGENTS.md의 "DB/로그인 추가 금지" 규칙 | **폐기 → 재작성** | 단계 인지형 규칙으로 교체 (Phase 0 vs Phase 1 구분). |
| LLM Extractor 슬롯 (1차 설계의 EXTRACTOR_MODE) | **Phase 2 기반 구현** | `LlmProvider` registry 뒤에 Mock/HyperCLOVA를 독립 교체하도록 구현. |
| 이미지/PDF 업로드 + 실제 OCR | **Phase 2 기반 구현** | `OcrProvider` registry 뒤에 CLOVA OCR을 명시적 opt-in으로 구현. |
| 승인 워크플로우 | **Phase 3 기반 구현** | 불변 Revision, 분리 승인/반려, append-only 감사 경계 구현. |
| ERP/SAP/RPA 연동 | **Phase 4 dry-run만 구현** | 기본 disabled, 네트워크 없는 dry-run까지만 허용. 실제 endpoint는 별도 승인 전 금지. |
| 1차 설계 문서 (DATA_MODEL.md, API_SPEC.md 등 v1) | **재작성 대상** | §3 문서 재작성 계획 참조. |

---

## 2. 단계별 로드맵

### Phase 0: Local Prototype — 완료

- **목표**: 분석 파이프라인 5단계(추출→추천→검증→전표→Excel)의 로직을 로컬에서 검증한다. API 비용 0원.
- **포함**: OCR 텍스트 입력, MockExtractor, AccountRecommender, AmountValidator, VoucherGenerator, ExcelExporter, pytest 43개, 포트폴리오 README.
- **제외**: DB, 인증, 파일 업로드, 클라우드. (이 단계에 한해 기존 "무저장" 원칙 유효)
- **완료 기준**: 기존 IMPLEMENTATION_TICKETS.md T0~T9 완료 + 검토 반영 사항(대변 계정 미지급금 고정, 샘플 로딩 JS 제거→쿼리 파라미터 방식, 전 파일 I/O utf-8 명시, float 비교 pytest.approx) 적용, `pytest` 전체 통과.
- **Codex 티켓**: 기존 `docs/IMPLEMENTATION_TICKETS.md` T0~T9 (수정 사항은 IMPLEMENTATION_TICKETS_PHASE1.md의 P1-T1에 통합).

### Phase 1: Private Beta Service — 완료

- **목표**: 초대받은 소수 사용자가 로그인해 분석을 실행하고, 이력을 보관·조회·다운로드할 수 있는 클라우드 서비스.
- **포함**:
  - 초대코드 기반 회원가입, 이메일+비밀번호 로그인 (세션 쿠키)
  - 분석 Job 생성 (텍스트 직접 입력 또는 .txt 파일 업로드) — **동기 처리** (큐/워커 없음, status 필드만 미리 둠)
  - 사용자별 Job 이력 (Dashboard) / Job 상세 화면 / Job 삭제
  - Excel 생성 → 비공개 Storage 저장 → 권한 검증 후 다운로드
  - 관리자 화면 (사용자 목록, Job 수, 계정 비활성화)
  - 사용량 제한 (사용자당 일일 Job 수, 업로드 크기·확장자 제한)
  - 컨테이너 배포 (Dockerfile + Cloud Run), 관리형 Postgres/Storage
- **제외**: 실제 OCR/LLM, 이미지·PDF 업로드, 비동기 워커, 이메일 인증/비밀번호 재설정(관리자 수동 처리), 팀/조직 권한, React SPA, Kubernetes, 결제.
- **완료 기준**: §5의 "Phase 1 Definition of Done" 참조.
- **Codex 티켓**: `docs/IMPLEMENTATION_TICKETS_PHASE1.md` P1-T1 ~ P1-T13.

**Phase 1 기술 결정** (후보 검토 결과 — 단일 안으로 확정):

| 영역 | 결정 | 사유 |
|------|------|------|
| ORM/DB | **SQLModel + Alembic**. 로컬 개발/테스트: SQLite, 프로덕션: **Supabase Postgres** (`DATABASE_URL`만 교체) | SQLModel은 Pydantic과 동일 문법이라 학습 비용 최소. Supabase Postgres는 무료 티어 + 관리형. |
| 인증 | **자체 세션 인증** (bcrypt 해시 + 서명 세션 쿠키) + 초대코드(환경변수) | Supabase Auth는 JS SDK/리다이렉트 흐름이 Jinja2 폼 방식과 궁합이 나쁨. 소수 베타는 초대코드+자체 인증이 코드 100줄 수준으로 더 단순하고 이동성 높음. |
| Storage | **StorageBackend 인터페이스**: 로컬 개발 `LocalStorage(./storage)`, 프로덕션 **S3 호환 API(boto3)** — Cloudflare R2 또는 Supabase Storage(S3 모드) | 하나의 S3 호환 코드로 R2/S3/GCS(interop)/Supabase 모두 대응. 버킷은 비공개, 공개 URL 발급 금지. |
| 호스팅 | **Google Cloud Run** (Dockerfile, scale-to-zero). 대안: Render(더 단순), Fly.io | 컨테이너 1개 + 관리형 DB/Storage로 끝나는 최소 구조. 유휴 비용 ≈ 0. |
| Job 처리 | **요청 내 동기 실행** | 소규모 베타 범위에서 durable 상태와 timeout으로 통제한다. 확정 티켓 밖 큐/워커는 도입하지 않는다. |

### Phase 2: AI/OCR Enhancement — Provider 기반 구현, 운영 검증 진행 중

- **목표**: OCR과 한국어 구조화 LLM을 독립 Provider로 교체하면서 Mock 기본 흐름을 보존한다.
- **포함**: CLOVA OCR PNG/JPEG/PDF, HyperCLOVA X `HCX-DASH-002` Function Calling, Pydantic 재검증, LLM Mock fallback, Provider registry와 URL allowlist/timeout.
- **운영 기본값**: `OCR_PROVIDER=mock`, `LLM_PROVIDER=mock`. 실제 Provider는 자격증명과 개인정보 처리 조건을 확인한 환경에서만 명시적으로 활성화한다.
- **현재 경계**: 실제 문서 정확도·비용 평가는 사용자 피드백과 승인된 비식별 샘플이 준비된 뒤 수행한다. 큐/워커, 사용자 학습 이력, 추가 상용 Provider는 확정 티켓 밖이다.
- **상세 티켓**: `docs/IMPLEMENTATION_TICKETS_PHASE2.md`, 확장 계약은 `docs/PROVIDER_GUIDE.md`.

### Phase 3: Approval Control — 기반 구현

- **목표**: AI 결과와 외부 실행 사이에 사람이 검토하는 통제면을 둔다.
- **포함**: 불변 VoucherRevision, 요청자와 분리된 승인자, 승인/반려 상태 머신, append-only 감사 이벤트, 원본 대조 UX.
- **완료 기준**: 승인 결정이 정확한 Revision hash에 결합되고 요청·결정 이력이 원문 없이 감사 이벤트로 기록된다.
- **상세 티켓**: `docs/IMPLEMENTATION_TICKETS_PHASE3_4.md` P3-T1~T4.

### Phase 4: Controlled ERP/RPA Delivery — dry-run 기반 구현

- **목표**: 승인된 최소 전표만 교체형 어댑터로 안전하게 전달하고 결과를 추적한다.
- **포함**: 기본 disabled, 네트워크 없는 dry-run, PostingEnvelope, 정적 adapter registry, 멱등 DispatchAttempt, reconciliation 상태 경계.
- **현재 제외**: 실제 ERP/SAP/RPA endpoint와 credentials, 조직 계층, Bot command mailbox, reversal 자동화.
- **완료 기준**: 승인된 정확한 Revision만 앱 내부 dry-run 검증되고 중복 요청이 1건으로 수렴하며 모든 상태가 감사 이벤트에 기록된다. 외부 시스템에는 전송하지 않는다.
- **상세 티켓**: `docs/IMPLEMENTATION_TICKETS_PHASE3_4.md` P4-T1~T4, 확장 계약은 `docs/INTEGRATION_GUIDE.md`.

### Phase 5: Pre-Beta Operations — 구현

- **목표**: 사용자 피드백을 기다리는 동안 배포 오설정·중단 작업·데이터 보존·감사 추적을 운영자가 안전하게 발견하고 조치할 수 있게 한다.
- **포함**: append-only 사용량 원장과 삭제 불변 quota, 관리자 운영 집계, safe audit cursor, 개발용/운영용 실행 상태 경고, 미승인 데이터 보존기간 preview·batch purge, deep preflight CLI, DB/S3 timeout 예산, 컨테이너 runtime smoke.
- **제외**: 승인 Revision 자료의 자동 만료/redaction, audit CSV·자유 검색, 실제 Provider 문서 전송 점검, GET/startup 자동 정리, 외부 ERP/RPA 호출.
- **완료 기준**: 원문·시크릿 없이 운영 이상을 확인하고, 오래된 미승인 terminal Job만 CSRF·재확인·row lock·durable 삭제로 정리하며, migration→preflight→runtime smoke가 CI에서 통과한다.
- **상세 티켓**: `docs/IMPLEMENTATION_TICKETS_PHASE5.md` P5-T0~T5.

---

## 3. 문서 재작성 계획

| 문서 | 남길 부분 (기존) | 추가할 부분 (Private Beta) | 삭제할 부분 |
|------|-----------------|---------------------------|------------|
| **PRODUCT_BRIEF.md** (PROJECT_BRIEF.md 대체) | 문제 정의, 파이프라인 5단계, Human-in-the-loop 메시지 | 대상 사용자(소수 베타), 서비스 형태(로그인·이력·다운로드), Phase 로드맵 요약 | "포트폴리오 시연만 목적", "하루 완성" 프레임 |
| **REQUIREMENTS.md** | FR 중 파이프라인 기능(추출·추천·검증·전표·Excel), Mock 기본 실행 | 인증/이력/업로드/관리자/사용량 제한/삭제 FR, 가용성·백업·개인정보 NFR | "DB 없음·무저장·로그인 없음" NFR, "하루 완성" 완료 기준 |
| **ARCHITECTURE.md** | 서비스 계층 분리, 추출기 전략 패턴, 확장 교체표 | 컨테이너(Cloud Run) + Supabase Postgres + S3 호환 Storage 구성도, 요청 흐름(인증→Job→저장), StorageBackend 인터페이스 | "stateless 무저장" 절 (Phase 0 주석으로만 남김) |
| **DATA_MODEL.md** | Pydantic 파이프라인 모델 7종, 추출 규칙, 계정 룰 | DB 테이블(User, AnalysisJob) 스키마·인덱스·관계, result_json 저장 형식, Alembic 정책 | "무저장" 전제 문구 |
| **API_SPEC.md** | /health, 분석 결과 JSON 구조 | 인증 라우트(/signup /login /logout), /dashboard, /jobs CRUD, /jobs/{id}/excel, /admin, 인증 실패(401/403)·소유권 검증 에러 규격 | 익명 /analyze·/export (Phase 0 전용으로 이관 표기) |
| **SECURITY_AND_PRIVACY.md** (신규) | — | 위협 모델(소수 베타 기준), 비밀번호 해시(bcrypt), 세션 쿠키(서명·HttpOnly·Secure), 사용자 데이터 격리 규칙, 비공개 Storage·서명 없는 공개 URL 금지, 로그에 raw_text 미기록 원칙, 보존·삭제 정책, 시크릿 관리(환경변수) | — |
| **COST_CONTROL.md** (신규) | — | 월 예상 비용(무료 티어 조합 ≈ 0~수 달러), scale-to-zero 설정, 사용량 제한(일일 Job·파일 크기), Storage 용량 관리, Phase 2 LLM 비용 상한 설계 예고 | — |
| **DEPLOYMENT_PLAN.md** (신규) | — | Dockerfile 구성, 환경변수 목록, Cloud Run 배포 절차, Alembic 마이그레이션 실행 시점, 로컬(SQLite+LocalStorage) ↔ 프로덕션 전환 매트릭스, 롤백 방법 | — |
| **IMPLEMENTATION_TICKETS.md** | T0~T9 전체 (Phase 0 티켓으로 지위 변경 — 상단에 명시) | 헤더에 "Phase 0 전용, 이후는 IMPLEMENTATION_TICKETS_PHASE1.md" 표기 | 없음 |
| **TEST_PLAN.md** (TEST_CASES.md 확장) | 로직 테스트 43개 전체 | 인증 테스트(가입/로그인/초대코드), 권한 격리 테스트(타인 Job 접근 403), 사용량 제한 테스트, Storage 모킹 전략(LocalStorage+tmp_path), 테스트 DB(SQLite in-memory) 전략 | 없음 |
| **README_PORTFOLIO_MESSAGE.md** | 문제 정의, RPA 연결점, 확장 계획, 과장 금지 톤 | "실 사용자 대상 베타 서비스 운영" 서사(설계→배포→운영까지 혼자 수행), 클라우드 아키텍처 다이어그램 | "로컬 데모가 전부"라는 뉘앙스 |

재작성 순서: 티켓 진행에 필요한 순서대로 — DATA_MODEL → API_SPEC → SECURITY_AND_PRIVACY → DEPLOYMENT_PLAN → 나머지. (문서 재작성 자체는 별도 요청 시 수행)

---

## 4. Codex 구현 순서 (요약)

상세 티켓은 `docs/IMPLEMENTATION_TICKETS_PHASE1.md`. 순서와 의존 관계:

| # | Ticket | 내용 | 의존 |
|---|--------|------|------|
| 1 | P1-T1 | Phase 0 완성 + 검토 반영 (T0~T9 실행) | — |
| 2 | P1-T2 | DB 기반: SQLModel + Alembic + User/AnalysisJob | P1-T1 |
| 3 | P1-T3 | 인증: 초대코드 가입, 로그인/로그아웃, 세션 | P1-T2 |
| 4 | P1-T4 | Job 생성·저장 (텍스트 입력, 동기 처리) | P1-T3 |
| 5 | P1-T5 | Storage 인터페이스 + .txt 파일 업로드 | P1-T4 |
| 6 | P1-T6 | Dashboard (내 Job 목록) | P1-T4 |
| 7 | P1-T7 | Job Detail 화면 | P1-T6 |
| 8 | P1-T8 | Excel 생성·Storage 저장·권한 다운로드 | P1-T5, P1-T7 |
| 9 | P1-T9 | 관리자 화면 | P1-T3 |
| 10 | P1-T10 | 사용량 제한 + Job 삭제 | P1-T8 |
| 11 | P1-T11 | Phase 1 테스트 일괄 (권한 격리 포함) | P1-T10 |
| 12 | P1-T12 | 배포: Dockerfile + Cloud Run + 환경변수 | P1-T11 |
| 13 | P1-T13 | README/문서 정리 | P1-T12 |

---

## 5. 최종 설계 원칙 & Phase 1 Definition of Done

### 설계 원칙 (전 Phase 공통)

1. 비즈니스 로직은 `app/services/`로 분리한다 — 웹/DB 계층에서 분석 로직 금지.
2. MockExtractor를 유지해 API 비용 없이 전체 개발·테스트가 가능해야 한다.
3. 실제 OCR/LLM은 추출기 인터페이스 뒤로 숨긴다 — 교체 시 파이프라인 코드 불변.
4. 사용자 데이터는 사용자별로 격리한다 — 모든 일반 Job 조회 쿼리에 `user_id` 조건 필수, 관리자와 승인자는 명시된 직무상 검토 경로만 예외.
5. 파일은 비공개 Storage에 저장한다 — 공개 URL 발급 금지, 다운로드는 앱이 권한 검증 후 스트리밍.
6. 로그에 raw_text·추출 결과 원문을 남기지 않는다 — Job id와 메타데이터만 로깅.
7. 단순하게 시작하되 교체 지점을 인터페이스로 유지한다 — OCR, LLM, Storage, ERP/RPA dry-run adapter.
8. 지금 설계하지 않는 것: Kubernetes, 마이크로서비스, 멀티테넌시(조직 계층), 비동기 큐, 결제.

### Phase 1 Definition of Done

- [ ] 초대코드 없이 가입 불가, 가입 후 로그인/로그아웃 동작
- [ ] 로그인 없이 `/dashboard`, `/jobs*` 접근 시 로그인 페이지로 리다이렉트
- [ ] 텍스트 입력·.txt 업로드로 Job 생성, 결과가 DB에 저장되고 재로그인 후에도 조회 가능
- [ ] 사용자 A가 사용자 B의 Job/Excel에 접근 시 존재를 숨기는 404
- [ ] Excel 다운로드가 Storage 경유(비공개)로 동작, Job 삭제 시 DB 행 + Storage 파일 함께 삭제
- [ ] 일일 Job 한도 초과 시 안내 메시지와 함께 생성 거부
- [ ] 관리자 화면에서 사용자 목록·Job 수 조회, 비활성화된 계정은 로그인 불가
- [ ] `pytest` 전체 통과 (Phase 0 로직 테스트 + Phase 1 인증/격리/제한 테스트, 외부 네트워크 0건)
- [ ] Dockerfile 빌드 → 로컬 컨테이너 실행 성공, Cloud Run 배포 절차 문서화
- [ ] 로그에 영수증 원문이 남지 않음을 코드 리뷰로 확인
