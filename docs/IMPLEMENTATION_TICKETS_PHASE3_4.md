# Phase 3–4 Implementation Tickets

> 2026-07-14 확정. 소규모 Private Beta에서 실제 ERP 자격증명을 연결하기 전에 승인과 전송 통제면을 먼저 검증한다.
> 기본 전송 Provider는 `disabled`이며, 현재 허용되는 실행 구현은 네트워크 없는 `dry_run`뿐이다.

## Phase 3 — Approval Control

### P3-T1 불변 승인 Snapshot Revision

- 완료된 Job에서 전표, 금액 검증, 누락 필드, fallback 여부, OCR/LLM Provider, 원본 digest, 모의 검증 목적지를 `ApprovalSnapshot` canonical JSON으로 직렬화한다.
- SHA-256 `content_hash`와 `(job_id, revision_number)`를 함께 저장한다.
- 승인 결정과 모의 검증 직전에 Revision payload 자체를 재해시하고, 현재 Job 검토 근거와 Revision hash가 다르면 차단한다.
- OCR 원문과 이미지/PDF는 Revision payload에 넣지 않는다.
- 승인 요청, 원본 다운로드, 모의 검증 직전에 Storage 원본을 다시 SHA-256 검증한다.
- 애플리케이션 이벤트와 DB trigger로 Revision UPDATE/DELETE를 차단한다.

### P3-T2 승인 상태 머신

- `pending → approved | rejected` 단방향 전이만 허용한다.
- 요청자는 자신의 요청을 승인할 수 없다.
- `User.is_approver`는 `is_admin`과 별도 권한으로 유지한다.
- 관리자는 다른 활성 사용자에게만 승인자 권한을 부여하며 역할 변경을 감사 이벤트로 기록한다.
- 대기 요청은 전역 승인자에게 보이고, 결정 후 원본 접근과 모의 검증은 실제 결정 승인자에게만 유지된다.
- 반려에는 500자 이하의 사유가 필수다.

### P3-T3 승인 UX

- Job 상세에서 원본을 검토한 사용자가 명시적 확인 후 승인 요청한다.
- 승인함은 요청자, 금액, 검증 상태, Provider/fallback, Revision hash를 먼저 표시한다.
- 승인자는 원본/전표 상세로 이동해 확인한 뒤 승인·반려한다.

### P3-T4 append-only 감사 이벤트

- 요청, 승인, 반려, 전송 요청, 전송 완료, reconciliation 상태를 별도 행으로 추가한다.
- 이벤트와 도메인 상태 변경은 같은 DB transaction에 기록한다.
- 승인 이력이 생긴 Job은 물리 삭제하지 않으며, 일반 삭제는 durable `deleting` tombstone 후 Storage와 DB를 멱등 정리한다.
- LocalStorage 저장은 같은 디렉터리의 임시 파일을 fsync한 뒤 atomic replace한다.
- 허용 metadata key만 사용하며 OCR 원문, 전체 전표 JSON, 이미지, 비밀정보를 기록하지 않는다.

## Phase 4 — Controlled Delivery Foundation

### P4-T1 ERP/RPA 어댑터 계약

- `validate`, `submit`, `get_status` 세 메서드만 노출한다.
- 입력은 `revision_id`, `content_hash`, 승인된 `VoucherDraft`뿐이다.
- 정적 registry를 통해서만 Provider를 등록하며 사용자 URL·임의 import를 금지한다.

### P4-T2 disabled / dry-run Provider

- 기본값 `disabled`는 전송을 거부한다.
- `dry_run`은 네트워크 없이 차변·대변 균형을 검증하고 결정적 reference를 반환한다.
- 실제 ERP/SAP/RPA endpoint와 credentials는 이번 티켓 범위 밖이다.

### P4-T3 멱등 DispatchAttempt

- `provider + revision_id + content_hash`에서 SHA-256 멱등키를 만든다.
- DB unique constraint로 중복 요청을 한 건으로 수렴시킨다.
- 승인됨, 현재 hash 일치, 금액 `valid`, 누락 없음, fallback 없음을 전송 전제조건으로 둔다.

### P4-T4 결과 불명과 reconciliation 경계

- 어댑터 예외는 성공으로 간주하지 않는다.
- 외부 결과가 불명확하면 `reconciliation_required`로 남기고 맹목 재시도하지 않는다.
- 실제 어댑터 도입 시 `get_status(idempotency_key)`로 먼저 조회한 뒤 운영자가 재처리한다.
- 오래된 `processing`은 자동 재제출하지 않고 `reconciliation_required`로 전환하며, 관리자 점검 또는 `scripts/reconcile_stale.py`로 전역 회수한다.

## 2026-07-15 Private Beta 안정성 보완

- 일반 Job 상세·Excel·삭제는 소유자 전용으로 유지하고, 승인자는 pending 또는 자신이 결정한 요청의 검토 경로만 사용한다. 관리자는 운영 집계·감사·보존 정리 경로로 제한한다.
- 결정된 Approval은 실제 결정 승인자 외에는 존재하지 않는 것과 같은 404로 처리한다.
- binary 원본 key에 digest가 없는 기존 Job은 승인과 신뢰 다운로드를 차단하고 재분석하도록 안내한다.
- 저장 결과 손상, 잘못된 결정값, 검토 의견 제어문자는 안전한 WorkflowError로 차단하고 상태·감사를 변경하지 않는다.
- 승인함은 id cursor로 페이지당 최대 50건만 조회하고 `reviewed_by_id` 인덱스와 페이지 단위 bulk 조회를 사용한다.
- UTF-8/CP949 `.txt`는 디코딩된 분석 텍스트가 아니라 Storage에 저장한 원본 bytes digest를 Revision에 결합한다.
- 정상 반려, 결과 불명 무재전송, 검토 근거 변조, 두 승인자 동시 결정·동시 dispatch를 회귀 테스트로 고정한다.
- 관리자 bootstrap/승격으로 역할이 바뀌면 system actor 감사 이벤트를 같은 transaction에 남긴다.

## 현재 완료 범위

- Alembic `0004`: approver, revision, approval, dispatch, audit schema; `0006`: 승인자 이력 조회 인덱스
- full `ApprovalSnapshot` hash, 원본 digest, DB/ORM append-only 보호
- 승인 요청/승인/반려 UI 및 CSRF
- 요청자-승인자-관리자 역할 분리, hash 변경·fallback·금액 불일치·누락 필드 모의 검증 차단
- `disabled`/`dry_run` 어댑터와 registry
- 멱등 dispatch, stale reconciliation, durable 삭제 및 safe audit metadata
- 네트워크 차단 SQLite 회귀 테스트와 Postgres migration/lock/FK/trigger CI

## 실제 ERP/RPA 연동 전 추가 승인 항목

- 대상 ERP field mapping과 sandbox 계정
- Secret Manager·service identity·최소 권한
- idempotency/status API의 실제 보장 확인
- timeout 후 reconciliation runbook
- reversal 전표 정책과 별도 승인
- 개인정보 처리 위탁 및 감사 로그 보존 정책
