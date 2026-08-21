# IMPLEMENTATION_TICKETS_PHASE2.md — 교체형 OCR/LLM

> 승인일: 2026-07-14, 정정일: 2026-07-14. Phase 1 Private Beta 위에 실제 OCR과 한국어 LLM 구조화를 독립 단계로 추가한다. 기본 운영 후보는 CLOVA OCR + HyperCLOVA X `HCX-DASH-002`다.

## 범위와 원칙

- 텍스트, PNG, JPEG, PDF 입력을 지원한다.
- `OCR_PROVIDER=mock`, `LLM_PROVIDER=mock`이 기본이며 API 키 없이 기존 기능과 전체 테스트가 동작한다.
- OCR과 LLM은 독립 Protocol·registry·factory를 사용하며 새 Provider를 한쪽씩 추가할 수 있다.
- 이미지/PDF OCR 실패는 failed Job으로 안전하게 기록한다. LLM 실패는 MockExtractor fallback이 가능하다.
- 파일은 비공개 Storage와 앱 경유 권한 검증 원칙을 유지한다.
- 원문, base64 파일, 모델 응답 원문, API 키를 로그에 남기지 않는다.
- 호출은 동기 처리로 유지한다. 비동기 큐는 처리시간 데이터가 축적된 뒤 별도 티켓으로 판단한다.
- Phase 3 ERP/RPA와 승인 워크플로우는 구현하지 않는다.

## P2-T1 — 설정과 Provider 계약

- OCR/LLM Provider 이름·자격증명·모델·timeout과 `MAX_DOCUMENT_BYTES=10000000` 설정을 추가한다.
- 프레임워크 독립적인 `ExtractionRequest`, `OcrProvider`, `LlmProvider`, `DocumentExtractor` Protocol을 정의한다.
- Provider registry와 factory, Mock adapter를 제공한다.
- `.env`가 없으면 기존 Mock 경로로 실행돼야 한다.

## P2-T2 — CLOVA OCR와 HyperCLOVA X 구조화

- CLOVA OCR V2 REST API에 PNG/JPEG/PDF를 base64로 전달하고 줄바꿈을 보존한 OCR 텍스트를 만든다.
- HyperCLOVA X Chat Completions v3의 Function Calling으로 회계 필드를 반환받는다.
- 기본 LLM은 단순 구조화 작업에 맞는 경량 `HCX-DASH-002`이며 출력은 Pydantic 모델로 재검증한다.
- 금액은 `int | None`, 누락 필드와 confidence는 서버가 최종 정규화한다.
- 네트워크 테스트는 금지하고 fake HTTP client로 요청 구조와 결과 변환을 검증한다.

## P2-T3 — 이미지/PDF Job과 Storage

- 허용 확장자는 `.txt`, `.png`, `.jpg`, `.jpeg`, `.pdf`다.
- 확장자로 MIME을 서버가 결정하며 사용자 Content-Type을 신뢰하지 않는다.
- 원본 key는 서버가 `users/{uid}/jobs/{jid}/source{ext}`로 생성한다.
- `AnalysisJob.source_object_key`를 Alembic 마이그레이션으로 추가한다.
- 삭제 시 source와 Excel 객체를 함께 삭제한다.

## P2-T4 — UI와 운영 안전장치

- 새 분석 화면의 파일 입력과 안내 문구를 이미지/PDF 범위로 갱신한다.
- OCR Provider 자격증명이 없을 때 이미지/PDF 요청은 failed Job 또는 안전한 오류 화면으로 처리한다.
- Dashboard에 이미지/PDF 유형을 표시한다.
- 일일 Job 한도와 사용자 소유권 404 정책은 그대로 적용한다.

## P2-T5 — 테스트

- CLOVA OCR payload/응답, HyperCLOVA Function Calling 변환, Provider registry, LLM fallback을 단위 테스트한다.
- 이미지/PDF 업로드, 크기·확장자 거부, Storage 삭제를 테스트한다.
- 모든 테스트에서 실제 CLOVA/S3/Postgres 네트워크 호출은 0건이어야 한다.
- Phase 0·1 회귀 테스트가 모두 통과해야 한다.

## P2-T6 — 문서와 배포

- README와 DEPLOYMENT_PLAN에 Provider 조합, 모델, 키 설정, 비용·개인정보 주의를 추가한다.
- 실제 OCR 정확도나 세무 검증 성능을 과장하지 않는다.
- 운영 배포 전 실제 API 키로 승인된 샘플만 수동 스모크 테스트한다.
