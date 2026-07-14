# Final Design Review

> 작성일 2026-07-06. 구현 착수 전 마지막 게이트 검토. 기준 문서: `docs/FINAL_HANDOVER.md`(최종 인계).
> 이번 검토에서 설계가 **바뀐 것은 1건**(analysis_jobs.status 상태값 4종 예약 — IMPLEMENTATION_TICKETS_PHASE1.md B1/P1-T2에 반영 완료)이며, 나머지는 전부 "제안된 확장을 기각하고 확정안을 유지"하는 판정이다.

## 1. 목표 정합성 점검

| 질문 | 판정 |
|------|------|
| Private Beta 서비스에 맞는가 | **맞다.** 인증(초대코드), 사용자별 이력, 비공개 Storage, 사용량 제한, 관리자 최소 기능, 컨테이너 배포까지 — "소수 사용자가 실제 쓰는 서비스"의 최소 조건을 갖췄다. |
| 로컬 MVP에 갇힌 잔재가 있는가 | **정리 완료.** 익명 분석 라우트는 Phase 1에서 제거 확정(FINAL_HANDOVER §2-2), `outputs/`는 개발 편의용으로 격하, "하루 완성"은 Phase 0 규모 감각으로만 계승. 잔재 없음. |
| 엔터프라이즈로 커진 부분이 있는가 | **이번 프롬프트의 제안 중 4건이 과잉이라 기각한다**: ① usage_logs 테이블 ② 웹+JSON API 이중 라우트 체계 ③ usage_service/admin_service 모듈 분리 ④ processing_started_at/finished_at 컬럼. 상세는 §4~§6. |
| 혼자/소수 인원이 구현 가능한가 | **가능.** 컨테이너 1개 + 관리형 서비스 2개(Postgres, Storage), 외부 네트워크 없는 테스트, 큐 없음, CI/CD 없음. Phase 1 총 12티켓, 티켓당 파일 2~4개. |
| 포트폴리오와 베타 목적이 모두 드러나는가 | **드러난다.** 운영 요건(보안·비용 통제)은 실제로 구현하고, RPA→AX 전환 서사는 README(B12)에서 담당. 과장 금지 원칙 유지. |

## 2. 충돌 항목 최종 채택안

```text
충돌 항목: DB 없음 vs 작업 이력 저장 필요
최종 채택안: DB 사용 — SQLModel + Alembic, 로컬 SQLite / 프로덕션 Supabase Postgres
이유: 이력 저장은 Phase 1의 존재 이유. "DB 없음"은 Phase 0 개발 단계의 임시 제약일 뿐이다.
Codex 구현 시 주의사항: 파이프라인 Pydantic 모델(app/models.py)과 DB 모델(app/db_models.py)을 분리 유지. 스키마 변경은 Alembic으로만, create_all 프로덕션 금지.
```

```text
충돌 항목: 로그인 없음 vs 소수 사용자 로그인 필요
최종 채택안: 자체 세션 인증(bcrypt + 서명 쿠키) + 초대코드(환경변수). Supabase Auth 미채택.
이유: Supabase Auth의 JS SDK·리다이렉트 흐름은 Jinja2 폼 렌더링과 궁합이 나쁘다. 소수 베타는 초대코드+자체 인증이 약 100줄로 끝나고 이식성도 높다.
Codex 구현 시 주의사항: 이메일 인증·비밀번호 재설정·OAuth·JWT 금지. 로그인 실패 메시지는 사유 불문 동일. 최초 관리자는 scripts/create_admin.py로.
```

```text
충돌 항목: 파일 저장 없음 vs 업로드 파일/Excel 저장 필요
최종 채택안: 저장한다 — StorageBackend 인터페이스(개발 LocalStorage / 프로덕션 S3 호환), 비공개 버킷, key 규칙 "users/{uid}/jobs/{jid}/...".
이유: 이력 서비스에는 산출물 보관이 필수. 인터페이스로 감싸면 로컬 개발은 자격증명 없이 가능.
Codex 구현 시 주의사항: 공개 URL·presigned URL 금지, 다운로드는 권한 검증 후 앱 스트리밍. 사용자 파일명을 key에 쓰지 않는다. Job 삭제 시 파일 동반 삭제.
```

```text
충돌 항목: 로컬 실행 중심 vs 클라우드 배포 필요
최종 채택안: 클라우드(Cloud Run)가 최종 목표. 단 로컬 실행성은 유지 — 전 설정 키에 기본값(SQLite+LocalStorage)이 있어 .env 없이 개발 가능.
이유: 배포 대상과 개발 환경을 분리하면 혼자서도 빠르게 반복 개발할 수 있다.
Codex 구현 시 주의사항: 환경 분기는 config.py의 Settings로만. 코드에 "if prod" 하드코딩 금지(세션 쿠키 Secure 플래그 제외).
```

```text
충돌 항목: 하루 안에 완성 vs 단계별 확장 가능한 베타 서비스
최종 채택안: 단계별 확장. Phase 0(T0~T9)만 "하루 분량" 감각을 계승하고, Phase 1(B1~B12)은 주 단위 마일스톤.
이유: 파이프라인 로직은 실제로 하루 규모이지만 인증·Storage·배포는 아니다. 둘을 한 기준으로 묶으면 어느 쪽도 망가진다.
Codex 구현 시 주의사항: 티켓 순서 엄수, 각 티켓 Test command 통과 전 다음 진행 금지.
```

```text
충돌 항목: MockExtractor 중심 vs 실제 OCR/LLM 확장 필요
최종 채택안: Phase 0~1에서 MockExtractor가 유일한 추출기. 실제 OCR/LLM은 analyzer 뒤 추출기 인터페이스 교체로 Phase 2에서.
이유: 베타의 검증 대상은 "이력·다운로드가 있는 서비스 흐름"이지 추출 정확도가 아니다. Mock 유지 = 개발·테스트 비용 0원.
Codex 구현 시 주의사항: anthropic/openai 등 LLM 클라이언트 코드를 한 줄도 넣지 않는다. .txt 업로드만 허용(이미지/PDF는 OCR 없이는 처리 불가).
```

```text
충돌 항목: 포트폴리오 시연 중심 vs 실제 소수 사용자 운영 필요
최종 채택안: 둘 다 — 운영 요건(사용자 격리, 원문 미로깅, 사용량 제한, 삭제)은 실제 구현하고, 포트폴리오 서사는 README가 담당한다.
이유: 개인정보(영수증)를 저장하는 순간 "시연용"이라는 변명이 통하지 않는다. 운영 요건이 곧 포트폴리오의 차별점이 된다.
Codex 구현 시 주의사항: README에 "Mock 기반 Private Beta" 한계 명시 유지. 검증 불가한 주장 금지.
```

## 3. Phase별 최종 범위

### Phase 0: Local Prototype

- **검토 결과**: 핵심 로직 검증에 충분하고, 운영 기능(DB·인증·Storage)이 전혀 섞여 있지 않다. 티켓당 파일 2~4개로 Codex가 빠르게 진행 가능.
- **유지할 기능**: 텍스트 입력 화면(샘플 5종 쿼리 파라미터 로딩), MockExtractor, AccountRecommender(룰 6종+미분류), AmountValidator(3분기), VoucherGenerator(대변 항상 미지급금), ExcelExporter(outputs/), pytest 43개, 경량 README.
- **제거할 기능(확정 반영됨)**: 대변 현금 분기, 샘플 로딩 JavaScript, 익명 라우트의 Phase 1 존속.
- **완료 기준**: `.env` 없이 `python run.py` → 샘플 → 분석 → Excel 완주 / `pytest -q` 43개 통과(10초, 네트워크 0) / 비정상 입력 3종에 서버 생존.
- **Codex 구현 티켓**: FINAL_HANDOVER §5 **T0~T9** (§10 참조).

### Phase 1: Private Beta Service

- **검토 결과**: Auth·DB·Storage·Job History 모두 포함, 관리자 화면은 "목록+토글"로 최소, 사용량 제한은 count 쿼리 1개 — 과하지 않다. 배포는 컨테이너 1개 + 관리형 2개로 현실적.
- **유지할 기능**: 초대코드 가입/세션 로그인, Job 생성(텍스트/.txt, 동기), Dashboard(최근 50건), Job 상세, Excel Storage 저장·권한 다운로드, Job 삭제(파일 동반), 관리자(사용자 목록·토글), 일일 한도, Dockerfile+Cloud Run.
- **제거할 기능(이번 검토 기각분)**: usage_logs 테이블, JSON API 이중 라우트, 관리자 Job 열람 화면, usage_service/admin_service 모듈, processing 타임스탬프 2종, updated_at.
- **완료 기준**: FINAL_HANDOVER §3 Phase 1 완료 기준(가입→삭제 완주, 미로그인 리다이렉트, 타인 404, 한도·비활성화 동작, pytest 전체, docker build+/health, 배포 문서 재현성, 원문 미로깅).
- **Codex 구현 티켓**: FINAL_HANDOVER §5 **B1~B12** (§10 참조).

### Phase 2: OCR/LLM Enhancement

- **검토 결과**: 실제 OCR/LLM을 Phase 1에 넣지 않은 것은 옳다. Mock/실제 모드는 추출기 인터페이스로 이미 분리돼 있고, status enum에 pending/processing을 예약해 비동기 전환 준비도 끝났다.
- **나중에 추가할 기능**: Claude/OpenAI Vision 연동, 실제 OCR API, 이미지·PDF 업로드, 세금계산서 PDF 파싱, 문서 유형별 프롬프트, 추출 정확도 평가 하네스, 추천 고도화, LLM 비용 계측·사용자별 상한, 비동기 Job(워커), usage_logs(비용 추적용 — 이때 도입).
- **지금 구현하지 말아야 할 기능**: 위 전부. 특히 "추출기 인터페이스에 LLM 스텁 미리 넣기"도 금지 — Phase 2 시작 시점에 추가한다.
- **완료 기준(개요)**: 실제 영수증 이미지 → 구조화 성공률 목표 달성, LLM 실패 시 Mock 폴백, 사용자별 API 비용 상한 동작.

### Phase 3: RPA/ERP Integration

- **검토 결과**: 장기 확장으로 적절히 분리됐다. 현재 설계에 미치는 영향은 "VoucherDraft가 전표 구조를 이미 갖고 있다"는 것뿐 — 추가 복잡도 0.
- **나중에 추가할 기능**: 승인 워크플로우, ERP/SAP 기표(API 또는 RPA Bot), 조직/팀 권한, 운영 모니터링·감사 로그.
- **지금 구현하지 말아야 할 기능**: 위 전부. 승인 상태 컬럼 선반영도 금지.
- **완료 기준(개요)**: 승인된 전표가 대상 시스템에 자동 기표되고 결과가 Job에 기록된다.

## 4. 데이터 모델 점검

### profiles → **users로 대체** (테이블명·역할 변경)

- **필요한 이유**: 자체 인증을 채택했으므로 Supabase Auth 전제의 "profiles(보조 프로필)" 패턴이 아니라 인증 주체인 **users** 테이블이 필요하다.
- **필수 컬럼**: id, email(unique·index), password_hash, is_admin, is_active, created_at.
- **과한 컬럼**: 닉네임·프로필 이미지 등 프로필 필드 일체(베타에 불필요).
- **빠진 컬럼**: 없음.
- **Phase 0**: 불필요. **Phase 1**: 필요 (B1).

### analysis_jobs — 필요. 단, 제안 컬럼 17개 → **11개로 축소**

- **필요한 이유**: 사용자별 이력·결과 보관이 Phase 1의 핵심.
- **필수 컬럼**: id, user_id(FK·index), status, source_type("text"|"file" — 제안의 input_type), original_filename, raw_text(제안의 raw_ocr_text), **result_json**, excel_object_key(제안의 excel_file_path), error_message, created_at(index). (+ Alembic이 관리)
- **과한 컬럼 (기각)**:
  - `extracted_json / account_recommendation_json / amount_validation_json / voucher_draft_json` 4분할 → **result_json 하나로 통합.** VoucherAnalysisResult가 4개를 모두 포함하므로 정보 손실이 없고, 개별 JSON을 SQL로 조회할 요구(리포팅·검색)가 Phase 1에 없다. 컬럼 4개 = 직렬화/마이그레이션 지점 4배.
  - `original_file_path` → key 규칙 `users/{uid}/jobs/{jid}/source.txt`로 유도 가능하므로 저장 불필요.
  - `processing_started_at / processing_finished_at` → 동기 처리에서 두 값의 차이가 밀리초 단위라 무의미. Phase 2 비동기 도입 시 추가.
  - `updated_at` → Job은 사실상 불변(excel_object_key 1회 기록 제외). 제거.
- **빠진 컬럼**: 없음.
- **status 상태값**: 제안대로 **4종(pending/processing/completed/failed)을 타입으로 예약**하되, Phase 1 동기 처리에서는 completed/failed만 기록한다. (유일한 설계 변경 — B1 티켓에 반영 완료)
- **Phase 0**: 불필요. **Phase 1**: 필요 (B1).

### usage_logs — **기각 (Phase 2로)**

- **판정**: 일일 한도는 `analysis_jobs`의 `created_at` 집계 쿼리(count) 하나로 충분하다. 소수 사용자 규모에서 성능 문제가 없고, 별도 테이블은 쓰기 경로·정합성 관리만 늘린다.
- **Phase 2에서 도입할 조건**: LLM 도입으로 "호출 횟수·토큰·비용"처럼 Job과 1:1이 아닌 계측이 필요해질 때.
- **Phase 0**: 불필요. **Phase 1**: 불필요.

## 5. API 설계 점검

**구조 판정**: 제안된 "Web Routes + API Routes 이중 체계"를 **기각하고 서버 렌더링 단일 체계로 통합**한다. Jinja2 폼 앱에서 JSON API를 병행하면 인증(세션 vs 토큰)·에러 형식·테스트가 전부 2배가 된다. JSON API는 외부 클라이언트가 생기는 시점(Phase 2 이후)에 추가한다. HTML 폼은 DELETE 메서드를 못 보내므로 삭제는 POST로 한다.

| 제안 라우트 | 판정 → 최종 라우트 | P0 | P1 | 인증 | 관리자 |
|------------|-------------------|----|----|------|--------|
| GET / | 유지 (P0: 입력 화면 / P1: 로그인 상태별 리다이렉트) | ✔ | ✔ | — | — |
| GET /login | 유지 + **POST /login, GET·POST /signup, POST /logout 누락 — 추가** | — | ✔ | — | — |
| GET /dashboard | 유지 | — | ✔ | ✔ | — |
| GET /jobs | **기각** — /dashboard와 중복 | — | — | — | — |
| GET /jobs/{job_id} | 유지 (+ GET /jobs/new, POST /jobs 누락 — 추가) | — | ✔ | ✔ (소유자, 위반 404) | — |
| GET /admin | 유지 (사용자 목록 + Job 수 + 토글) | — | ✔ | ✔ | ✔ |
| GET /admin/jobs | **기각** — 개인정보 최소 접근 원칙. Job 수 집계는 /admin에 포함 | — | — | — | — |
| GET /health | 유지 (유일한 공개 라우트) | ✔ | ✔ | — | — |
| POST /api/jobs/text · POST /api/jobs/file | **통합** → POST /jobs (multipart 하나로 텍스트/파일 모두) | — | ✔ | ✔ | — |
| GET /api/jobs | **기각** — /dashboard가 담당 | — | — | — | — |
| GET /api/jobs/{job_id} | **기각** — /jobs/{job_id}가 담당 | — | — | — | — |
| GET /api/jobs/{id}/download-excel | 유지 → **GET /jobs/{job_id}/excel** | — | ✔ | ✔ (소유자, 위반 404) | — |
| DELETE /api/jobs/{job_id} | 유지 → **POST /jobs/{job_id}/delete** (HTML 폼 제약) | — | ✔ | ✔ (소유자, 위반 404) | — |
| GET /api/admin/jobs · GET /api/admin/usage | **기각** — /admin 화면의 사용자별 Job 수 컬럼으로 갈음 | — | — | — | — |
| (누락 지적) POST /admin/users/{id}/toggle-active | **추가** — 계정 비활성화는 확정 기능인데 제안 목록에 없음 | — | ✔ | ✔ | ✔ |

Phase 0 라우트는 `GET /`(+?sample=), `POST /analyze`, `POST /export`, `GET /health`이며, 앞 3개는 Phase 1(B3)에서 인증 Job 구조로 대체·제거된다.

## 6. 서비스 계층 점검

| 제안 모듈 | 역할 | P0 | P1 | 판정 | Codex 주의사항 |
|-----------|------|----|----|------|----------------|
| extractor.py | OCR 텍스트 → ExtractedDocument | ✔ | ✔ | 유지 (파일명은 mock_extractor.py) | 외부 API 금지, 실패는 None+missing_fields |
| account_recommender.py | 계정과목 추천 | ✔ | ✔ | 유지 | 룰 6종+미분류 고정, 확장 금지 |
| amount_validator.py | 금액 검증 3분기 | ✔ | ✔ | 유지 | 추가 회계 규칙 금지 |
| voucher_generator.py | 전표 초안 | ✔ | ✔ | 유지 | 대변 항상 미지급금 |
| excel_exporter.py | xlsx 생성 | ✔ | ✔ | 유지 | B7에서 export_bytes 리팩터 |
| (누락 지적) analyzer.py | 파이프라인 오케스트레이터 | ✔ | ✔ | **목록에 빠져 있음 — 필수.** 라우트는 이것만 호출 | 빈 입력 ValueError만 전파 |
| job_service.py | Job 생성·조회·삭제·일일 집계 | — | ✔ | 유지 | fastapi import 금지, 타인 조회는 None 반환 |
| auth_service.py | 인증 | — | ✔ | **위치 변경** → `app/auth.py`. request/session에 의존하므로 순수 서비스 계층이 아님 | services/ 밖에 둔다 |
| storage_service.py | 파일 저장 | — | ✔ | **위치 변경** → `app/storage.py` (인프라 어댑터) | boto3 lazy import, key 검증 |
| usage_service.py | 사용량 | — | — | **기각** — job_service.count_jobs_today() 함수 하나로 흡수 | 별도 모듈 만들지 않는다 |
| admin_service.py | 관리자 | — | — | **기각** — /admin 라우트의 집계 쿼리 2개로 충분 | 별도 모듈 만들지 않는다 |

## 7. 보안/개인정보 점검

- **반드시 반영할 항목 (= Phase 1 구현, B1~B10에 이미 배정됨)**
  1. 사용자별 데이터 분리 — 모든 Job 조회·삭제·다운로드에 user_id 조건, 타인 리소스는 **404** (403 아님, 존재 노출 금지)
  2. 업로드 파일·Excel은 비공개 Storage, 접근은 권한 검증 후 앱 스트리밍만
  3. 파일 삭제 기능 — Job 삭제 시 Storage 파일 동반 삭제
  4. 비밀번호 bcrypt 해시, 로그인 실패 동일 메시지, 세션 쿠키 HttpOnly(+prod Secure)
  5. 로그에 raw_text·추출 결과 원문 미기록 — Job id·메타데이터만
  6. 시크릿(DB 접속정보, SECRET_KEY, S3 키) 환경변수 관리, .env gitignore
  7. 운영 DB와 로컬 DB 분리 — DATABASE_URL 교체 방식으로 구조적으로 보장됨
  8. 업로드 검증 — .txt 확장자, 1MB, 디코딩 실패 시 안전한 거부, 파일명을 storage key에 사용 금지
- **Phase 1에서 반영할 항목**: 위 8개 전부가 Phase 1이다 (별도 유예 없음).
- **Phase 2 이후로 넘길 항목**: 민감정보 마스킹(사업자번호 등 필드 마스킹 표시), 보존기간 자동 삭제 배치, 감사 로그, Signed URL(현행 앱 경유 방식으로 충분 — 대용량 파일이 생기면 재검토).
- **지금 과한 항목**: 필드 레벨 암호화, WAF, 침입 탐지, 취약점 스캐너 연동, 2FA.
- **Codex 구현 시 주의사항**: "편의를 위해" 관리자에게 Job 내용 열람 화면을 만들지 않는다(최소 접근). 에러 페이지·로그에 스택트레이스와 함께 입력 원문이 딸려 나가지 않게 예외 메시지만 기록한다.

## 8. 비용 통제 점검

- **반드시 반영할 항목 (Phase 1)**
  1. 일일 Job 한도 — 사용자당 20건(환경변수 JOB_DAILY_LIMIT), 초과 시 400 안내 (B9)
  2. 파일 크기 1MB + .txt 한정 (B4)
  3. Mock/Text Mode 유지 — LLM/OCR 호출 0건이 Phase 1의 비용 통제 그 자체
  4. Cloud Run min-instances=0 (scale-to-zero)
  5. Job 삭제 시 Storage 파일 동반 삭제 (고아 파일 누적 방지)
  6. 관리자용 사용량 조회 — /admin의 사용자별 Job 수 컬럼으로 갈음 (전용 화면 불필요)
- **나중에 반영할 항목 (Phase 2)**: LLM/OCR 호출 횟수·비용 한도, 실패 재시도 제한(Phase 1은 동기 1회 실행이라 재시도 자체가 없음), 월간 한도(일일 한도로 충분), usage_logs 기반 비용 리포트.
- **Codex 구현 시 단순하게 처리할 방법**: 한도는 `SELECT count(*) FROM analysisjob WHERE user_id=? AND created_at >= UTC 오늘 00:00` 쿼리 1개. 별도 테이블·캐시·미들웨어를 만들지 않는다. 월간 무료 티어 한도(Supabase/R2)는 코드가 아니라 DEPLOYMENT_PLAN.md에 기록하고 대시보드 알림으로 관리한다.

## 9. 배포 전략 점검

- **추천 배포안**: FastAPI **Docker 컨테이너 1개 → Google Cloud Run** + **Supabase Postgres**(DATABASE_URL) + **Cloudflare R2 또는 Supabase Storage S3 모드**(boto3, 비공개 버킷). Auth는 자체 구현이므로 Supabase Auth 불사용.
- **선택 이유**: 소수 사용자 트래픽은 scale-to-zero 컨테이너 1개로 충분(유휴 비용 ≈ 0). 관리형 DB/Storage로 백업·가용성을 위임해 혼자 운영 가능. Dockerfile 하나로 배포·롤백(리비전 트래픽 전환)이 끝난다. 대안 Render는 더 단순하지만 포트폴리오 관점에서 Cloud Run이 낫다.
- **초기에는 생략해도 되는 것**: GitHub Actions(CI/CD — 수동 gcloud 배포로 시작), 커스텀 도메인, CDN, 스테이징 환경(Cloud Run 리비전으로 대체), APM/모니터링 SaaS(플랫폼 기본 로그로 시작), docker-compose 로컬 스택(SQLite+LocalStorage로 충분).
- **배포 전 필수 환경변수**: `DATABASE_URL`, `SECRET_KEY`(무작위 생성), `INVITE_CODE`, `STORAGE_BACKEND=s3`, `S3_ENDPOINT_URL`, `S3_BUCKET`, `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY`, `JOB_DAILY_LIMIT`, `APP_ENV=prod`.
- **배포 전 체크리스트**:
  1. `pytest -q` 전체 통과 (네트워크 0건)
  2. `docker build` + 로컬 `docker run`으로 `/health` 200 (기본값 SQLite+local)
  3. Supabase 프로젝트·R2 비공개 버킷 생성, 자격증명 확보
  4. 프로덕션 DATABASE_URL로 `alembic upgrade head` (컨테이너 시작 명령에 포함됨 — 최초 1회 검증)
  5. `scripts/create_admin.py`로 관리자 계정 생성
  6. 배포 후 스모크: 가입(초대코드)→Job 생성→Excel 다운로드→삭제, 타 계정으로 404 확인
  7. Cloud Run 로그에서 원문 미기록 확인, min-instances=0 확인

## 10. 최종 Codex 구현 티켓

**검수 결과**: 제안된 21티켓(T0~T20)의 순서는 대체로 적절하며, 확정 티켓 체계(FINAL_HANDOVER §5: Phase 0 = T0~T9, Phase 1 = B1~B12)와 아래 4가지 조정으로 정합된다. **최종 티켓은 FINAL_HANDOVER §5를 그대로 사용한다** (제3의 번호 체계를 만들지 않는다).

조정 사항:
1. 제안 T2 "Mock Analysis Pipeline"은 **너무 크다** — 추출기(T2)와 파이프라인 조립(analyzer, T6 Web UI에 포함)으로 분리돼 있어야 한다. 부품(추천/검증/전표) 완성 전에 파이프라인을 먼저 만들 수 없다.
2. 제안 T14 "Job Detail + Excel Download"는 **나눈다** → B6(상세) + B7(Excel Storage·다운로드). Excel 쪽은 exporter 리팩터(export_bytes)를 포함해 별도 티켓 분량이다.
3. 제안 T16 Usage Limit은 usage_logs 없이 **count 쿼리로 구현** (B9, Job 삭제와 묶음).
4. 제안 T20 "Final QA Fix"는 신규 티켓이 아니라 **점검 절차**로 처리 — B12 완료 후 `docs/CODEX_REVIEW_CHECKLIST.md`(Phase 0)와 FINAL_HANDOVER §3의 Phase 1 완료 기준을 실행·수정하는 마무리 단계.

매핑표 (제안 → 최종):

| 제안 | 최종 | 비고 |
|------|------|------|
| T0 Scaffold | T0 | 동일 |
| T1 Core Models | T1 | 동일 |
| T2 Mock Analysis Pipeline | T2 (Mock Extractor만) | 분리 — analyzer는 T6에 |
| T3~T5 Recommender/Validator/Voucher | T3~T5 | 동일 |
| T6 Excel Exporter | T7 | 순서 스왑(화면 T6 먼저) — 어느 쪽이든 무방, 확정안 유지 |
| T7 Local Web UI | T6 (+analyzer) | " |
| T8 Phase 0 Tests | T8 | 43개 |
| (없음) | T9 Phase 0 README | 경량 유지 — 최종화는 B12 |
| T9 Database Models | B1 | status 4종 예약 반영 |
| T10 Auth Integration | B2 | 자체 세션 인증 |
| T11 Job Persistence | B3 | 동기 처리, PRG |
| T12 User Dashboard | B5 | 순서: 업로드(B4)를 먼저 — Storage가 상세/Excel의 선행 조건 |
| T13 File Upload & Storage | B4 | " |
| T14 Job Detail + Excel | B6 + B7 | 분할 |
| T15 Admin Dashboard | B8 | 목록+토글만 |
| T16 Usage Limit | B9 (+Job 삭제) | usage_logs 없이 |
| T17 Phase 1 Tests | B10 | 격리 테스트 필수 |
| T18 Deployment Config | B11 | Dockerfile+Cloud Run |
| T19 README Polish | B12 | 포트폴리오 서사 |
| T20 Final QA Fix | (절차) | 체크리스트 실행 + 수정 |

- **Phase 0/1 경계**: T9까지가 Phase 0, B1부터 Phase 1 — DB 파일(db.py, db_models.py)이 생기는 순간이 경계라 명확하다.
- **너무 큰 티켓**: 조정 후 없음 (각 티켓 파일 2~4개).
- **합칠 티켓**: 없음 (B9가 이미 제한+삭제를 묶은 것이 유일한 묶음).

## 11. Codex First Prompt

```markdown
# Codex First Prompt

너는 이 저장소의 구현 담당자다.

먼저 다음 문서를 순서대로 읽어라:
1. AGENTS.md (작업 규칙과 금지 사항)
2. docs/FINAL_HANDOVER.md (최종 인계 문서 — 다른 문서와 충돌 시 이 문서가 우선)
3. docs/SAMPLE_DATA_SPEC.md (샘플 데이터와 기대값의 단일 출처)

이번 작업 범위는 docs/FINAL_HANDOVER.md §5의 Phase 0 티켓 중 T0, T1, T2 세 개만이다:
- T0: 프로젝트 스캐폴딩 — FastAPI 골격, app/config.py(기본값만으로 동작),
  samples/sample_ocr_texts.json, run.py, GET /health
- T1: 파이프라인 Pydantic 모델 7종 (app/models.py)
- T2: MockExtractor — parse_amount, classify_document_type, MockExtractor.extract

규칙:
- 폴더 구조는 docs/FINAL_HANDOVER.md §4를 따른다. 단 (P1) 표기가 붙은 파일
  (db.py, db_models.py, auth.py, storage.py, job_service.py, alembic/, Dockerfile 등)은
  절대 지금 만들지 않는다 — 구조만 Phase 1 확장을 수용하도록 유지한다.
- DB, 인증, Storage, 배포 관련 코드와 의존성을 일절 추가하지 않는다.
- API 키·.env 없이 python run.py가 성공해야 한다.
- 서비스 로직은 app/services/ 아래 순수 Python으로 작성한다
  (fastapi/starlette import 금지 — pytest가 HTTP 없이 직접 호출할 수 있어야 한다).
- samples/sample_ocr_texts.json은 docs/SAMPLE_DATA_SPEC.md의 JSON 블록 5개를
  문자 그대로 복사해 만들어라. 수치와 문구를 재작성하지 마라.
- 모든 파일 입출력에 encoding="utf-8"을 명시해라.
- 티켓 순서대로 구현하고, 각 티켓의 Test command를 실행해 통과를 확인한 뒤
  다음 티켓으로 넘어가라. T3 이후의 로직(계정 추천, 금액 검증, 전표, Excel, 화면)은
  절대 미리 구현하지 마라.
- AGENTS.md의 Do Not Do 목록을 위반하지 마라.

완료 후 다음을 보고해라:
1. 생성한 파일 목록
2. 각 티켓 Test command의 실행 결과
3. python run.py 실행 및 GET /health 확인 결과
4. 문서와 다르게 구현한 부분이 있다면 그 사유
```
