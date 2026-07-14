# IMPLEMENTATION_TICKETS_PHASE2.md — OpenAI AI/OCR

> 승인일: 2026-07-14. Phase 1 Private Beta 위에 실제 문서 추출을 추가한다. 기본 모델은 OpenAI `gpt-5.6-sol`이며 Responses API와 Pydantic Structured Outputs를 사용한다.

## 범위와 원칙

- 텍스트, PNG, JPEG, WEBP, PDF 입력을 지원한다.
- `EXTRACTOR_MODE=mock`이 기본이며 API 키 없이 기존 기능과 전체 테스트가 동작한다.
- `EXTRACTOR_MODE=openai`일 때만 `OPENAI_API_KEY`를 사용한다.
- 이미지/PDF API 실패는 failed Job으로 안전하게 기록한다. 텍스트 요청은 MockExtractor fallback이 가능하다.
- 파일은 비공개 Storage와 앱 경유 권한 검증 원칙을 유지한다.
- 원문, base64 파일, 모델 응답 원문, API 키를 로그에 남기지 않는다.
- 호출은 동기 처리로 유지한다. 비동기 큐는 처리시간 데이터가 축적된 뒤 별도 티켓으로 판단한다.
- Phase 3 ERP/RPA와 승인 워크플로우는 구현하지 않는다.

## P2-T1 — 설정과 추출기 계약

- `OPENAI_API_KEY`, `OPENAI_MODEL=gpt-5.6-sol`, `OPENAI_TIMEOUT_SECONDS=45`, `MAX_DOCUMENT_BYTES=10000000` 설정을 추가한다.
- 프레임워크 독립적인 `ExtractionRequest`와 `DocumentExtractor` Protocol을 정의한다.
- 텍스트 전용 Mock adapter와 추출기 factory를 제공한다.
- `.env`가 없으면 기존 Mock 경로로 실행돼야 한다.

## P2-T2 — OpenAI Structured Extraction

- OpenAI Python SDK의 `client.responses.parse`를 사용한다.
- 이미지에는 base64 `input_image`, PDF에는 base64 `input_file`, 텍스트에는 `input_text`를 사용한다.
- 출력은 Pydantic 모델로 파싱하고 `ExtractedDocument`로 변환한다.
- 금액은 `int | None`, 누락 필드와 confidence는 서버가 최종 정규화한다.
- 모델 기본값은 `gpt-5.6-sol`, reasoning effort는 `low`, 응답 저장은 비활성화한다.
- 네트워크 테스트는 금지하고 fake client로 요청 구조와 결과 변환을 검증한다.

## P2-T3 — 이미지/PDF Job과 Storage

- 허용 확장자는 `.txt`, `.png`, `.jpg`, `.jpeg`, `.webp`, `.pdf`다.
- 확장자로 MIME을 서버가 결정하며 사용자 Content-Type을 신뢰하지 않는다.
- 원본 key는 서버가 `users/{uid}/jobs/{jid}/source{ext}`로 생성한다.
- `AnalysisJob.source_object_key`를 Alembic 마이그레이션으로 추가한다.
- 삭제 시 source와 Excel 객체를 함께 삭제한다.

## P2-T4 — UI와 운영 안전장치

- 새 분석 화면의 파일 입력과 안내 문구를 이미지/PDF 범위로 갱신한다.
- OpenAI 모드인데 키가 없을 때 이미지/PDF 요청은 failed Job 또는 안전한 오류 화면으로 처리한다.
- Dashboard에 이미지/PDF 유형을 표시한다.
- 일일 Job 한도와 사용자 소유권 404 정책은 그대로 적용한다.

## P2-T5 — 테스트

- OpenAI 요청 payload, Structured Output 변환, 텍스트 fallback을 단위 테스트한다.
- 이미지/PDF 업로드, 크기·확장자 거부, Storage 삭제를 테스트한다.
- 모든 테스트에서 실제 OpenAI/S3/Postgres 네트워크 호출은 0건이어야 한다.
- Phase 0·1 회귀 테스트가 모두 통과해야 한다.

## P2-T6 — 문서와 배포

- README와 DEPLOYMENT_PLAN에 OpenAI 모드, 모델, 키 설정, 비용·개인정보 주의를 추가한다.
- 실제 OCR 정확도나 세무 검증 성능을 과장하지 않는다.
- 운영 배포 전 실제 API 키로 승인된 샘플만 수동 스모크 테스트한다.
