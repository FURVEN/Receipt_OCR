# AGENTS.md

Codex 작업 지침 파일. 이 저장소에서 작업하는 에이전트는 코드를 쓰기 전에 이 파일을 따른다.

## Project Purpose

**AI Receipt-to-Voucher Automation** — 영수증·세금계산서 OCR 텍스트를 ① 필드 구조화 ② 계정과목 추천 ③ 금액 검증 ④ 전표 초안 ⑤ Excel 마감 파일로 변환하는 서비스.

최종 목표는 **소수 사용자 대상 클라우드 Private Beta 서비스**다 (2026-07-06 방향 전환). 로컬 포트폴리오 MVP는 Phase 0으로 재분류되었다. RPA 개발자의 AI Automation / AX 엔지니어 전환 포트폴리오라는 성격은 유지된다.

## Phase 구분 (중요)

| Phase | 상태 | 범위 |
|-------|------|------|
| **Phase 0** Local Prototype | 티켓 확정 (`docs/IMPLEMENTATION_TICKETS.md` T0~T9) | 분석 파이프라인 로컬 검증. 이 단계에 한해 DB·인증·Storage 없음 |
| **Phase 1** Private Beta | 티켓 확정 (`docs/IMPLEMENTATION_TICKETS_PHASE1.md` P1-T1~T13) | 인증, DB(SQLModel+Alembic), Storage, Dashboard, 관리자, 사용량 제한, Cloud Run 배포 |
| **Phase 2** AI/OCR | 진행 중 (`docs/IMPLEMENTATION_TICKETS_PHASE2.md`) | 교체형 OCR/LLM Provider, CLOVA OCR, HyperCLOVA X, Mock fallback |
| **Phase 3** Approval Control | 기반 구현 (`docs/IMPLEMENTATION_TICKETS_PHASE3_4.md`) | 불변 전표 Revision, 승인/반려, 승인자 분리, 감사 이벤트 |
| **Phase 4** Controlled Delivery | dry-run 구현 (`docs/IMPLEMENTATION_TICKETS_PHASE3_4.md`) | 교체형 ERP/RPA 어댑터, 멱등 전송, 결과 기록·reconciliation 경계 |
| **Phase 5** Pre-Beta Operations | 티켓 확정 (`docs/IMPLEMENTATION_TICKETS_PHASE5.md`) | 관리자 운영 현황, safe audit viewer, 미승인 데이터 보존 정리, preflight·runtime smoke |

## Document Precedence

1. `AGENTS.md` (본 파일)
2. **`docs/FINAL_HANDOVER.md` — 최종 인계 문서. 티켓 순서(T0~T9 → B1~B12)와 충돌 해소의 최종 기준. 다른 문서와 충돌 시 이 문서가 이긴다**
3. `docs/ROADMAP.md` — 전환 설계, 기술 결정, Phase 정의
4. `docs/IMPLEMENTATION_TICKETS_PHASE5.md` — Phase 5 Pre-Beta 운영 티켓
5. `docs/IMPLEMENTATION_TICKETS_PHASE3_4.md` — Phase 3~4 승인·전송 통제 티켓
6. `docs/IMPLEMENTATION_TICKETS_PHASE2.md` — Phase 2 티켓 상세
7. `docs/PROVIDER_GUIDE.md` — OCR/LLM Provider 확장 계약
8. `docs/IMPLEMENTATION_TICKETS_PHASE1.md` — Phase 1 티켓 상세 (B1~B12 = P1-T2~P1-T13. P1-T1은 FINAL_HANDOVER의 Phase 0 절로 대체됨)
9. `docs/IMPLEMENTATION_TICKETS.md` — Phase 0 티켓 상세 (FINAL_HANDOVER §5의 수정 사항이 우선)
10. `docs/SAMPLE_DATA_SPEC.md` — 샘플 데이터·기대값의 단일 출처
11. `docs/TEST_CASES.md` — Phase 0 로직 테스트 정의
12. `docs/SECURITY_DESIGN_CHECKLIST.md` — 큰 변경의 보안·디자인 검토 게이트

`docs/`의 1차 설계 문서(PROJECT_BRIEF, REQUIREMENTS, ARCHITECTURE, DATA_MODEL, API_SPEC, FOLDER_STRUCTURE, TEST_PLAN)는 배경 참고용이다. 특히 그 문서들의 "DB 없음·무저장·로그인 없음" 원칙은 **Phase 0에만 유효**하며 Phase 1 작업에서는 적용하지 않는다.

## Tech Stack

- Python 3.12, FastAPI, Pydantic v2, Jinja2 (서버 렌더링), openpyxl, pytest
- **Phase 1 추가**: SQLModel + Alembic (로컬 SQLite / 프로덕션 Supabase Postgres), passlib[bcrypt] + SessionMiddleware(itsdangerous) 세션 인증, boto3 (S3 호환 Storage — R2/Supabase), Docker + Cloud Run
- **Phase 2 추가**: 독립 OCR/LLM Provider, CLOVA OCR REST API, HyperCLOVA X `HCX-DASH-002` Function Calling
- **Phase 3~4 추가**: 불변 VoucherRevision + 승인 상태 머신 + append-only AuditEvent + 교체형 ErpPostingAdapter(dry-run 기본 검증)

## Commands

```bash
pip install -r requirements.txt   # 의존성 설치
alembic upgrade head              # DB 마이그레이션 (Phase 1부터)
python run.py                     # 서버 실행 (http://127.0.0.1:8000)
pytest                            # 테스트 실행
python scripts/create_admin.py <email>              # 최초 관리자/승인자 생성, 비밀번호는 getpass
docker build -t receipt-beta .    # 컨테이너 빌드 (P1-T12부터)
```

## Project Structure

```
app/
  main.py            # FastAPI 앱, 라우트, 미들웨어, 예외 핸들러
  config.py          # Settings — 환경변수 단일 진입점 (전 키 기본값 보유, .env 없이 동작)
  models.py          # 파이프라인 Pydantic 모델 (DB 모델과 분리 유지)
  db.py              # engine, get_session 의존성            (Phase 1)
  db_models.py       # User, AnalysisJob, Revision, Approval, Dispatch, Audit
  auth.py            # 해시/세션/require_user/require_admin/require_approver
  storage.py         # StorageBackend: LocalStorage / S3Storage (Phase 1)
  services/          # 비즈니스 로직 — fastapi/starlette import 금지
    mock_extractor.py / document_extractor.py / account_recommender.py / amount_validator.py
    voucher_generator.py / excel_exporter.py / analyzer.py
    job_service.py   # Job 생성·조회·삭제·집계                (Phase 1)
    workflow_service.py / integration.py             (Phase 3~4)
    operations_service.py / retention_service.py      (Phase 5)
  templates/         # base, login, signup, dashboard, job_new, job_detail, admin, approvals
  static/
samples/             # sample_ocr_texts.json (5종 — SAMPLE_DATA_SPEC과 일치)
alembic/             # 마이그레이션                            (Phase 1)
scripts/             # create_admin.py                        (Phase 1)
storage/             # LocalStorage 저장소 (gitignore)
tests/
docs/
Dockerfile, run.py, requirements.txt, .env.example
```

## Coding Rules

- Python 3.12 문법 (`str | None`, `list[str]`). 금액은 전 구간 `int`(원). float 금액 금지.
- 서비스 로직은 `app/services/`에 — 이 디렉터리에서 `fastapi`/`starlette` import 금지. 라우트는 서비스 함수만 호출한다.
- 파이프라인 Pydantic 모델(`app/models.py`)과 DB 모델(`app/db_models.py`)을 분리 유지한다.
- OCR과 LLM은 각각 `OcrProvider`와 `LlmProvider` 뒤에 둔다. `OCR_PROVIDER`, `LLM_PROVIDER` 설정과 Provider registry로 독립 교체·추가할 수 있어야 한다.
- 기본값은 양쪽 모두 `mock`이다. API 키 없이 전체 Mock 기능과 pytest가 동작해야 한다.
- 기본 운영 후보는 CLOVA OCR + HyperCLOVA X `HCX-DASH-002`다. LLM Function Calling 결과도 Pydantic으로 재검증하며 API 요청·응답 원문은 로그에 남기지 않는다.
- **사용자 데이터 격리**: Job 조회·삭제·다운로드 쿼리에 반드시 `user_id` 조건. 관리자와 승인자는 직무상 검토 경로만 예외다. 타인 리소스는 403이 아니라 **404** (존재 노출 금지).
- 파일은 StorageBackend 경유로만 접근. 공개 URL·presigned URL 발급 금지, 다운로드는 권한 검증 후 앱이 스트리밍.
- 로그에 `raw_text`·추출 결과 원문을 남기지 않는다 — Job id와 메타데이터만.
- 모든 파일 I/O에 `encoding="utf-8"` 명시. 테스트 float 비교는 `pytest.approx`.
- 어떤 사용자 입력에도 서버가 죽지 않는다. 추출 실패는 `None` + `missing_fields`.
- 테스트 없이 핵심 로직을 변경하지 않는다. 새 라이브러리는 requirements.txt에 명시된 것만.
- README 실행 명령과 실제 실행 방식이 항상 일치해야 한다.
- 스키마 변경은 반드시 Alembic 마이그레이션으로 — `create_all` 프로덕션 사용 금지.
- 큰 변경은 구현 전후 `docs/SECURITY_DESIGN_CHECKLIST.md`를 점검하고, 결과를 커밋/PR 본문에 남긴다.
- 승인 대상은 전표·검증·누락·fallback·Provider·원본 digest·목적지를 포함한 `VoucherRevision` 불변 JSON과 SHA-256에 결합한다. 요청자 본인 승인과 승인 후 payload 변경을 금지한다.
- 실제 전송은 승인된 Revision만 가능하며 멱등키를 저장한다. timeout/결과 불명은 재시도하지 않고 `reconciliation_required`로 남긴다.
- ERP/RPA 어댑터에는 OCR 원문·이미지·세션·API 키를 전달하지 않고 승인된 최소 전표 필드만 전달한다.
- 운영 집계·감사 화면·preflight에는 원문, 결과 JSON, Revision payload, 파일 key, 검토 의견, DSN·시크릿을 노출하지 않는다.
- 일일 한도와 누적 사용량은 삭제 가능한 Job 행이 아니라 append-only `UsageEvent`를 기준으로 계산한다.
- 보존기간 정리는 `completed`/`failed`이면서 Revision이 없는 Job만 서버 정책으로 재조회해 건별 잠금 후 기존 durable 삭제 경로를 재사용한다.

## Do Not Do

- 실제 ERP/SAP/RPA 운영 endpoint·자격증명·네트워크 호출 금지. 별도 보안 승인 전에는 `disabled` 또는 네트워크 없는 `dry_run` 어댑터만 사용한다.
- 사용자 입력 URL, 임의 Python import, DB 직접 접근 Bot, 승인 없는 자동 전송 금지.
- React/Vue/Next.js 및 외부 JS/CSS 프레임워크(CDN 포함) 금지. HTMX도 티켓에 명시되기 전에는 도입하지 않는다.
- Kubernetes, 마이크로서비스 분리, 멀티테넌시(조직/팀 계층), 비동기 큐/워커, 결제 기능 금지.
- 이메일 인증·비밀번호 재설정·소셜 로그인(OAuth)·JWT 금지 — 초대코드 + 세션 쿠키만.
- 실제 회계/세무 검증 시스템처럼 과장 금지 — "AI 보조 Private Beta"이며 사람의 검토가 필요하다고 명시한다.
- 확정 티켓(Phase 0~5) 범위 밖 기능 추가 금지.
- 승인 Revision이 있는 Job의 자동 삭제·redaction, audit export/free-text 검색, GET/startup에서 상태 변경·retention 실행 금지.

## Definition of Done (Phase 1)

- [ ] 초대코드 가입 → 로그인 → 텍스트/.txt 업로드로 Job 생성 → Dashboard/상세 조회 → Excel 다운로드 → 삭제까지 완주
- [ ] 미로그인 접근은 /login 리다이렉트, 타인 리소스 접근은 404
- [ ] 일일 사용량 한도 동작, 관리자 화면에서 계정 비활성화 동작
- [ ] `pytest` 전체 통과 (Phase 0 로직 + Phase 1 인증/격리/제한, 네트워크 0건)
- [ ] `.env` 없이 로컬 실행(SQLite + LocalStorage), `docker build` + `/health` 성공
- [ ] `docs/DEPLOYMENT_PLAN.md`만으로 Cloud Run 배포 재현 가능
- [ ] 로그에 영수증 원문 미기록, 비밀번호는 bcrypt 해시로만 저장

## Definition of Done (Phase 2)

- [ ] 기본 Mock 모드가 API 키·외부 네트워크 없이 기존 전체 흐름을 완주
- [ ] OCR과 LLM Provider를 서로 독립적으로 설정·등록·교체 가능
- [ ] CLOVA OCR에서 PNG/JPEG/PDF를 텍스트화하고 HyperCLOVA X가 회계 필드로 구조화
- [ ] Function Calling 변환, LLM Mock fallback, binary 실패가 fake client 테스트로 검증됨
- [ ] 원본 문서는 비공개 Storage에 저장되고 Job 삭제 시 Excel과 함께 삭제됨
- [ ] Alembic `0002` 적용, 전체 `pytest` 통과, OCR/LLM API 키는 저장소·로그에 없음

## Definition of Done (Phase 3)

- [ ] 완료된 Job의 전표가 canonical JSON + SHA-256 불변 Revision으로 고정됨
- [ ] 요청자와 승인자가 분리되고 승인·반려 결정이 상태 머신과 감사 이벤트에 함께 기록됨
- [ ] fallback/금액 불일치/누락 필드가 화면에 드러나며 승인 전 원본 대조 동선이 있음
- [ ] 일반 사용자는 승인함에 접근할 수 없고 승인자는 직무상 필요한 Job만 검토 가능

## Definition of Done (Phase 4 Foundation)

- [ ] 기본 `INTEGRATION_PROVIDER=disabled`, 명시적 `dry_run`만 네트워크 없이 실행됨
- [ ] 승인된 정확한 Revision만 PostingEnvelope로 변환되고 원문·이미지는 어댑터에 전달되지 않음
- [ ] destination+revision+hash 기반 멱등키로 중복 전송이 1건으로 수렴함
- [ ] 전송 성공/실패/결과 불명 상태와 감사 이벤트가 기록되고 실제 ERP 연동은 별도 승인 전 비활성임

## Definition of Done (Phase 5)

- [ ] 관리자 전용 운영 화면이 고정 기간·고정 차원의 DB 집계와 safe audit cursor를 원문 없이 표시
- [ ] Job 예약과 같은 transaction에 append-only UsageEvent가 기록되어 삭제 후에도 일일 한도·사용량이 감소하지 않음
- [ ] 개발용 SQLite/LocalStorage·Mock/disabled 상태를 운영 화면에서 명확히 경고하고 schema/provider/storage 유형을 비밀 없이 확인 가능
- [ ] 보존기간 preview는 읽기 전용이며 purge는 POST+CSRF+명시 확인+배치 상한을 통과
- [ ] purge는 오래된 미승인 `completed`/`failed` Job만 기존 tombstone 삭제로 정리하고 Revision Job은 경합 상황에서도 보존
- [ ] preflight CLI가 migration head, immutable trigger, storage, 안전한 integration 설정과 stale 상태를 확인하고 치명 실패 시 non-zero
- [ ] CI가 SQLite/Postgres 테스트뿐 아니라 migration→preflight→컨테이너 runtime `/health`·`/ready` smoke를 통과
