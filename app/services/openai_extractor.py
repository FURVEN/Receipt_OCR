import base64
from dataclasses import dataclass
from typing import Any, Protocol

from pydantic import BaseModel, Field

from app.config import Settings
from app.models import DocumentType, ExtractedDocument
from app.services.mock_extractor import MockExtractor


SYSTEM_PROMPT = """You extract bookkeeping fields from Korean receipts and tax invoices.
Return only the structured schema. Preserve the visible OCR text in raw_text.
All monetary values must be integer Korean won without separators. Never invent a missing value.
Use YYYY-MM-DD for transaction_date when visible. Use unknown when the document type is unclear."""


@dataclass(frozen=True)
class ExtractionRequest:
    raw_text: str | None = None
    file_data: bytes | None = None
    media_type: str | None = None
    filename: str | None = None


class DocumentExtractor(Protocol):
    def extract(self, request: ExtractionRequest) -> ExtractedDocument: ...


class ExtractionUnavailableError(RuntimeError):
    """Raised when a binary document cannot be extracted safely."""


class OpenAIExtractionPayload(BaseModel):
    document_type: DocumentType
    transaction_date: str | None
    vendor_name: str | None
    item_name: str | None
    supply_amount: int | None
    vat_amount: int | None
    total_amount: int | None
    payment_method: str | None
    confidence_score: float = Field(ge=0.0, le=1.0)
    raw_text: str


class MockDocumentExtractor:
    def extract(self, request: ExtractionRequest) -> ExtractedDocument:
        if request.raw_text is None:
            raise ExtractionUnavailableError("Mock 추출기는 이미지와 PDF를 처리할 수 없습니다")
        return MockExtractor().extract(request.raw_text)


class UnavailableDocumentExtractor:
    def extract(self, request: ExtractionRequest) -> ExtractedDocument:
        raise ExtractionUnavailableError("OpenAI 추출기가 구성되지 않았습니다")


class OpenAIExtractor:
    def __init__(
        self,
        api_key: str,
        model: str = "gpt-5.6-sol",
        timeout_seconds: float = 45.0,
        client: Any | None = None,
    ):
        if not api_key and client is None:
            raise ValueError("OPENAI_API_KEY is required")
        if client is None:
            from openai import OpenAI

            client = OpenAI(api_key=api_key, timeout=timeout_seconds)
        self.client = client
        self.model = model

    def extract(self, request: ExtractionRequest) -> ExtractedDocument:
        content = self._content(request)
        response = self.client.responses.parse(
            model=self.model,
            input=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": content},
            ],
            text_format=OpenAIExtractionPayload,
            reasoning={"effort": "low"},
            store=False,
        )
        parsed = response.output_parsed
        if parsed is None:
            raise ExtractionUnavailableError("OpenAI가 구조화된 추출 결과를 반환하지 않았습니다")
        if not isinstance(parsed, OpenAIExtractionPayload):
            parsed = OpenAIExtractionPayload.model_validate(parsed)
        values = parsed.model_dump()
        raw_text = values.pop("raw_text") or request.raw_text or ""
        missing_fields = [
            name
            for name in (
                "document_type", "transaction_date", "vendor_name", "item_name",
                "supply_amount", "vat_amount", "total_amount", "payment_method",
            )
            if values.get(name) is None or (name == "document_type" and values.get(name) == "unknown")
        ]
        values["confidence_score"] = round(values["confidence_score"], 2)
        return ExtractedDocument(
            **values,
            missing_fields=missing_fields,
            raw_text=raw_text,
        )

    @staticmethod
    def _content(request: ExtractionRequest) -> list[dict[str, str]]:
        prompt = "Extract the receipt or tax invoice into the required bookkeeping schema."
        if request.raw_text is not None:
            if not request.raw_text.strip():
                raise ValueError("raw_text is empty")
            return [{"type": "input_text", "text": f"{prompt}\n\n{request.raw_text}"}]
        if not request.file_data or not request.media_type:
            raise ValueError("document input is empty")
        encoded = base64.b64encode(request.file_data).decode("ascii")
        if request.media_type == "application/pdf":
            return [
                {
                    "type": "input_file",
                    "filename": request.filename or "document.pdf",
                    "file_data": f"data:application/pdf;base64,{encoded}",
                },
                {"type": "input_text", "text": prompt},
            ]
        if request.media_type.startswith("image/"):
            return [
                {"type": "input_text", "text": prompt},
                {"type": "input_image", "image_url": f"data:{request.media_type};base64,{encoded}"},
            ]
        raise ValueError("unsupported document media type")


class FallbackDocumentExtractor:
    def __init__(self, primary: DocumentExtractor, fallback: DocumentExtractor):
        self.primary = primary
        self.fallback = fallback

    def extract(self, request: ExtractionRequest) -> ExtractedDocument:
        try:
            return self.primary.extract(request)
        except Exception as exc:
            if request.raw_text is not None:
                return self.fallback.extract(request)
            raise ExtractionUnavailableError("AI 문서 추출에 실패했습니다") from exc


def get_document_extractor(settings: Settings, client: Any | None = None) -> DocumentExtractor:
    mock = MockDocumentExtractor()
    if settings.extractor_mode != "openai":
        return mock
    primary: DocumentExtractor
    if settings.openai_api_key or client is not None:
        primary = OpenAIExtractor(
            api_key=settings.openai_api_key or "injected-test-key",
            model=settings.openai_model,
            timeout_seconds=settings.openai_timeout_seconds,
            client=client,
        )
    else:
        primary = UnavailableDocumentExtractor()
    return FallbackDocumentExtractor(primary, mock)
