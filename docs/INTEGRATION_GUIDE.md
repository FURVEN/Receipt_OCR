# ERP / RPA Integration Guide

Phase 4의 실제 연결은 `app/services/integration.py`의 `ErpPostingAdapter` 뒤에 추가한다. 웹 라우트나 승인 서비스에서 ERP별 SDK를 직접 호출하지 않는다.

## 계약

```python
class ErpPostingAdapter(Protocol):
    name: str

    def validate(self, envelope: PostingEnvelope) -> ValidationReport: ...
    def submit(self, envelope: PostingEnvelope, idempotency_key: str) -> SubmitResult: ...
    def get_status(self, idempotency_key: str) -> SubmitResult: ...
```

`PostingEnvelope`에는 승인된 전표 스냅샷만 들어간다. OCR 원문, 이미지/PDF, 사용자 세션, Storage key, Provider API 키를 추가하면 안 된다.

## 새 어댑터 추가 순서

1. `ErpPostingAdapter`를 구현한다.
2. endpoint와 credentials는 `Settings`와 Secret Manager에서만 받는다.
3. 사용자 입력 URL과 redirect를 금지하고 production host allowlist를 검증한다.
4. `register_integration_provider("provider_name", factory)`로 정적 등록한다.
5. fake client로 validate/submit/status, timeout, duplicate, malformed response를 테스트한다.
6. sandbox에서 reconciliation과 reversal 절차를 검증한 뒤 별도 보안 승인으로 운영 Provider를 허용한다.

## 멱등성과 timeout

- 멱등키는 Provider, Revision ID, content hash에 결합한다.
- 동일 키의 `DispatchAttempt`가 있으면 새 POST를 만들지 않는다.
- timeout은 실패가 아니라 결과 불명일 수 있으므로 `reconciliation_required`로 기록한다.
- `get_status`로 대상 시스템 상태를 조회하기 전 동일 전표를 다시 제출하지 않는다.

## RPA Bot 연결 시 추가 규칙

- Bot이 애플리케이션 DB를 직접 읽지 않는다.
- 향후 command mailbox를 만들 경우 lease, heartbeat, 만료, signed callback을 사용한다.
- Bot 로그와 스크린샷에 원문·자격증명이 남지 않도록 마스킹한다.
- ERP 계정은 전표 입력에 필요한 최소 권한만 부여한다.

## 현재 Provider

| 이름 | 네트워크 | 용도 |
|---|---:|---|
| `disabled` | 없음 | 기본값. 모든 외부 전송 차단 |
| `dry_run` | 없음 | 승인·hash·멱등·감사 흐름 검증 |

실제 ERP/SAP/RPA Provider는 아직 포함하지 않는다.
