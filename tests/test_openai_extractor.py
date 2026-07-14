from types import SimpleNamespace

import pytest

from app.config import Settings
from app.services.openai_extractor import (
    ExtractionRequest,
    ExtractionUnavailableError,
    FallbackDocumentExtractor,
    MockDocumentExtractor,
    OpenAIExtractionPayload,
    OpenAIExtractor,
    get_document_extractor,
)


class FakeResponses:
    def __init__(self, parsed):
        self.parsed = parsed
        self.kwargs = None

    def parse(self, **kwargs):
        self.kwargs = kwargs
        return SimpleNamespace(output_parsed=self.parsed)


class FakeClient:
    def __init__(self, parsed):
        self.responses = FakeResponses(parsed)


@pytest.fixture
def payload() -> OpenAIExtractionPayload:
    return OpenAIExtractionPayload(
        document_type="receipt",
        transaction_date="2026-07-14",
        vendor_name="솔 상점",
        item_name="사무용품",
        supply_amount=10_000,
        vat_amount=1_000,
        total_amount=11_000,
        payment_method="카드",
        confidence_score=0.934,
        raw_text="솔 상점\n합계금액 11,000",
    )


def test_openai_image_uses_responses_structured_output(payload):
    client = FakeClient(payload)
    extractor = OpenAIExtractor("test-key", client=client)

    result = extractor.extract(
        ExtractionRequest(file_data=b"png-bytes", media_type="image/png", filename="receipt.png")
    )

    sent = client.responses.kwargs
    assert sent["model"] == "gpt-5.6-sol"
    assert sent["text_format"] is OpenAIExtractionPayload
    assert sent["reasoning"] == {"effort": "low"}
    assert sent["store"] is False
    image_part = sent["input"][1]["content"][1]
    assert image_part["type"] == "input_image"
    assert image_part["image_url"].startswith("data:image/png;base64,")
    assert result.total_amount == 11_000
    assert result.confidence_score == pytest.approx(0.93)
    assert result.missing_fields == []


def test_openai_pdf_uses_inline_file(payload):
    client = FakeClient(payload)
    extractor = OpenAIExtractor("test-key", client=client)

    extractor.extract(
        ExtractionRequest(file_data=b"%PDF-test", media_type="application/pdf", filename="invoice.pdf")
    )

    file_part = client.responses.kwargs["input"][1]["content"][0]
    assert file_part["type"] == "input_file"
    assert file_part["filename"] == "invoice.pdf"
    assert file_part["file_data"].startswith("data:application/pdf;base64,")


def test_text_falls_back_to_mock_when_openai_fails(samples):
    class FailingExtractor:
        def extract(self, request):
            raise RuntimeError("provider failed")

    extractor = FallbackDocumentExtractor(FailingExtractor(), MockDocumentExtractor())
    result = extractor.extract(ExtractionRequest(raw_text=samples[0]["raw_text"]))
    assert result.vendor_name == "스타벅스 강남점"


def test_binary_failure_is_sanitized():
    class FailingExtractor:
        def extract(self, request):
            raise RuntimeError("secret provider response")

    extractor = FallbackDocumentExtractor(FailingExtractor(), MockDocumentExtractor())
    with pytest.raises(ExtractionUnavailableError, match="AI 문서 추출에 실패") as exc_info:
        extractor.extract(ExtractionRequest(file_data=b"image", media_type="image/png"))
    assert "secret provider response" not in str(exc_info.value)


def test_factory_openai_mode_accepts_injected_client(payload):
    client = FakeClient(payload)
    settings = Settings(extractor_mode="openai", openai_api_key=None)
    extractor = get_document_extractor(settings, client=client)
    result = extractor.extract(ExtractionRequest(raw_text="합계금액 11,000"))
    assert result.vendor_name == "솔 상점"
