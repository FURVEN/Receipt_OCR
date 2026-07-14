# OCR/LLM Provider Guide

Phase 2 문서 처리 파이프라인은 OCR과 LLM을 독립적으로 선택한다.

```text
이미지/PDF ──▶ OcrProvider.extract_text() ──▶ OCR 텍스트
텍스트/.txt ──────────────────────────────────────┤
                                                   ▼
                                      LlmProvider.structure()
                                                   │
                                                   ▼
                                         ExtractedDocument
```

## 내장 Provider

| 구분 | 이름 | 구현 | 자격증명 없을 때 |
|---|---|---|---|
| OCR | `mock` | binary 입력을 처리하지 않음 | failed Job |
| OCR | `clova` | CLOVA OCR V2 REST API | failed Job |
| LLM | `mock` | 기존 정규식 `MockExtractor` | 항상 동작 |
| LLM | `hyperclova` | Chat Completions v3 + `HCX-DASH-002` Function Calling | Mock fallback |

`OCR_PROVIDER`와 `LLM_PROVIDER`는 서로 독립적이다. 예를 들어 `OCR_PROVIDER=clova`, `LLM_PROVIDER=mock`으로 OCR 품질만 먼저 평가할 수 있다.

운영에서는 HTTPS만으로 충분하지 않다. `CLOVA_OCR_ALLOWED_HOSTS`와 `LLM_ALLOWED_HOSTS`에 실제 hostname을 명시하며 URL credentials, localhost, 사설·예약 IP는 시작 시 거부한다. redirect를 따르는 custom client를 기본으로 사용하지 않는다.

## 새 Provider 추가

Provider 구현은 `fastapi`나 `starlette`를 import하지 않는다. OCR은 텍스트만 반환하고, LLM은 기존 `ExtractedDocument`를 반환한다.

```python
from app.services.document_extractor import register_ocr_provider


class MyOcrProvider:
    def __init__(self, settings):
        self.settings = settings

    def extract_text(self, request):
        # request.file_data와 request.media_type을 자체 엔진에 전달
        return "인식된 OCR 텍스트"


def build_my_ocr(settings, client=None):
    return MyOcrProvider(settings)


register_ocr_provider("my_ocr", build_my_ocr)
```

LLM도 같은 방식으로 `register_llm_provider("my_llm", factory)`를 호출한다. 등록 코드를 애플리케이션 시작 전에 import하고 환경변수를 `OCR_PROVIDER=my_ocr` 또는 `LLM_PROVIDER=my_llm`으로 바꾸면 된다. 중앙 Job·Storage·회계 파이프라인은 수정하지 않는다.

오픈소스 OCR을 추가할 때는 모델 로딩과 추론을 Provider 내부에 캡슐화한다. CPU/GPU 이미지 크기, 모델 라이선스, 언어팩, Docker 이미지 용량이 확정되기 전에는 PaddleOCR·Tesseract 같은 무거운 의존성을 기본 requirements에 넣지 않는다.

## Provider 테스트 계약

- 실제 네트워크 없이 fake client 또는 로컬 stub으로 요청 payload와 응답 변환을 검증한다.
- 원문, base64, API 키를 로그에 남기지 않는다.
- 예외 메시지는 Job에 그대로 저장하지 않고 안전한 공통 메시지로 변환한다.
- fallback은 `ExtractionUnavailableError`처럼 허용한 Provider 오류에만 적용한다. 일반 `RuntimeError` 등 구현 버그를 정상 Mock 결과로 숨기지 않는다.
- `ExtractionOutcome`의 실제 OCR/LLM Provider, fallback 여부와 처리 시간을 Job에 저장하고 상세 화면에 표시한다.
- OCR과 LLM을 각각 stub으로 교체한 파이프라인 테스트를 둔다.
- 금액은 `int | None`, confidence 비교는 `pytest.approx`를 사용한다.
