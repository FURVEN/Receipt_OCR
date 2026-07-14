# Phase 5 Implementation Tickets — Pre-Beta Operations

> 2026-07-14 확정. 실제 사용자 피드백 전에도 자동·반복 검증할 수 있는 운영 가시성, 개인정보 보존 정리, 배포 preflight와 runtime smoke를 추가한다.
> 모든 화면·로그·CLI 출력은 영수증 원문, 결과 JSON, Revision payload, 파일 key, 검토 의견, URL/DSN/시크릿을 제외한다.

## P5-T0 Append-only 사용량 원장

- Job 예약 transaction에 원문 없는 `UsageEvent(user_id, job_id, source_type, created_at)`를 함께 기록한다.
- DB/ORM trigger로 UsageEvent UPDATE/DELETE를 차단하고 현재 Job을 migration에서 1회 backfill한다.
- 일일 사용량 제한과 관리자 누적 사용량은 UsageEvent 기준으로 계산해 Job 삭제 후에도 감소하지 않는다.
- 동일 Job 중복 기록은 unique constraint로 차단한다.
- 사용자 화면은 오늘 사용량을, 관리자 화면은 오늘 시도와 현재 보관 건수를 구분한다.

## P5-T1 관리자 운영 Snapshot

- `/admin/operations`는 `require_admin` 전용 GET이며 상태를 변경하지 않는다.
- 고정 기간과 고정 차원의 DB count만 집계한다: 사용자 상태, Job 상태/최근 생성/실패, 승인 대기, reconciliation 필요, stale processing/deleting/dispatch.
- 최근 실패는 최대 20건의 Job id, 상태, safe error code, Provider 이름, 처리시간, 생성시각만 표시한다.
- 실행 모드, DB 종류(SQLite/Postgres), Storage 종류, migration 상태, OCR/LLM/integration Provider를 값 노출 없이 표시한다.
- dev+SQLite/LocalStorage 또는 Mock/disabled 조합은 데이터 지속성·모의 처리 경고로 명확히 구분한다.

## P5-T2 Safe audit viewer

- 관리자만 최근 `AuditEvent`를 id 내림차순 cursor 방식으로 최대 50건 조회한다.
- action/time/actor email/subject type+id/before→after/revision hash prefix와 allowlisted metadata만 표시한다.
- metadata JSON 손상은 안전한 `손상됨` 표기로 처리하고 원문 또는 예외를 노출하지 않는다.
- 자유 검색, 임의 sort, CSV export, Job·원본 링크는 제공하지 않는다.

## P5-T3 미승인 데이터 보존기간 정리

- 서버 설정 `DATA_RETENTION_DAYS` 기본 90일, `RETENTION_BATCH_SIZE` 기본 50건으로 제한한다.
- `RETENTION_PURGE_ENABLED=false`가 기본이며 preview는 허용하되 purge는 운영자가 명시적으로 활성화해야 한다.
- 대상은 UTC cutoff 이전 `completed`/`failed` Job 중 `VoucherRevision`이 없는 항목뿐이다.
- GET preview는 count와 최대 20개의 safe row만 읽고 변경하지 않는다.
- purge는 관리자 POST+CSRF+정확한 확인 문구를 요구하며 preview의 id/cutoff/count를 신뢰하지 않는다.
- 실행 시 정책으로 후보를 재조회하고 각 Job을 잠근 뒤 상태와 Revision 부재를 재검증한다.
- bulk SQL/S3 prefix delete 없이 기존 `delete_job` tombstone·StorageBackend·결정적 Excel key 삭제를 건별 재사용한다.
- Storage 실패는 tombstone을 남겨 기존 stale/retry 경로로 수렴시키고, 성공·skip·failure count만 표시한다.
- 승인 이력이 있는 Job의 만료/redaction은 별도 terminal workflow 설계 전 구현하지 않는다.

## P5-T4 Deep preflight·timeout budget

- `scripts/preflight.py`는 DB 연결, Alembic head, SQLite/Postgres immutable trigger, Job 대비 UsageEvent 완전성, Storage readiness, integration 안전 모드, 분리된 active admin/approver, stale 상태를 code+pass/warn/fail로만 출력한다.
- 치명적인 DB/schema/trigger/Storage 실패는 non-zero로 종료하고 사용자 레코드·예외 원문·설정 값을 출력하지 않는다.
- 실제 OCR/LLM/ERP 호출이나 사용자 문서를 사용하지 않는다.
- Postgres pool size/overflow/timeout/recycle과 S3 connect/read/retry 예산을 bounded 설정으로 둔다.
- LocalStorage readiness probe는 `try/finally`로 정리한다.

## P5-T5 CI·문서·회귀 검증

- CI SQLite job은 Alembic head 적용 후 preflight를 실행한다.
- 컨테이너 job은 공유 임시 볼륨에 migration을 적용하고 실제 image를 실행해 `/health`와 `/ready`를 확인한다.
- non-admin 403, GET read-only, purge CSRF/확인 실패 무변경, preview→승인 경합 보존, Storage 실패 tombstone, partial retry, audit actor, pagination/limit, raw/secret 미노출을 검증한다.
- 데이터 안내와 배포 문서는 앱 purge가 DB+Storage만 다루며 백업과 외부 OCR/LLM Provider 보존은 별도 정책임을 명시한다.
- 운영 preflight는 후보 서비스와 같은 image digest·Provider 설정·숫자 Secret 버전을 쓰고, no-traffic candidate의 `/health`·`/ready` 성공 후에만 트래픽을 전환한다.

## 완료 경계

- 실제 ERP/SAP/RPA 네트워크는 계속 금지한다.
- 자동 스케줄러·비동기 worker는 도입하지 않는다. 관리자 화면 또는 별도 운영 Job에서만 명시적으로 실행한다.
- Phase 5 purge는 승인 근거를 삭제하지 않는다.
