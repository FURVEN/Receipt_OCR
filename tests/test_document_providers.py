from typing import Any

import pytest

from app.config import Settings
from app.models import ExtractedDocument
from app.services.document_extractor import (
    ClovaOcrProvider,
    ExtractionUnavailableError,
    ExtractionRequest,
    FallbackLlmProvider,
    HyperClovaLlmProvider,
    OCR_PROVIDER_FACTORIES,
    LLM_PROVIDER_FACTORIES,
    MockLlmProvider,
    ProviderDocumentExtractor,
    get_document_extractor,
    register_ocr_provider,
    register_llm_provider,
)


class FakeResponse:
    def __init__(self, data: dict[str, Any]):
        self.data = data

    def raise_for_status(self) -> None:
        pass

    def json(self) -> dict[str, Any]:
        return self.data


class FakeHttpClient:
    def __init__(self, data: dict[str, Any]):
        self.data = data
        self.calls: list[dict[str, Any]] = []

    def post(self, url: str, **kwargs: Any) -> FakeResponse:
        self.calls.append({"url": url, **kwargs})
        return FakeResponse(self.data)


def structured_arguments() -> dict[str, Any]:
    return {
        "document_type": "receipt",
        "transaction_date": "2026-07-14",
        "vendor_name": "한글 상점",
        "item_name": "사무용품",
        "supply_amount": 10_000,
        "vat_amount": 1_000,
        "total_amount": 11_000,
        "payment_method": "카드",
        "confidence_score": 0.934,
    }


def test_clova_ocr_builds_request_and_restores_lines():
    client = FakeHttpClient(
        {
            "images": [
                {
                    "inferResult": "SUCCESS",
                    "fields": [
                        {"inferText": "한글", "lineBreak": False},
                        {"inferText": "상점", "lineBreak": True},
                        {"inferText": "합계 11,000", "lineBreak": True},
                    ],
                }
            ]
        }
    )
    provider = ClovaOcrProvider("https://ocr.example/infer", "secret", client=client)

    raw_text = provider.extract_text(
        ExtractionRequest(file_data=b"png-bytes", media_type="image/png", filename="receipt.png")
    )

    call = client.calls[0]
    assert call["headers"]["X-OCR-SECRET"] == "secret"
    assert call["json"]["version"] == "V2"
    assert call["json"]["lang"] == "ko"
    assert call["json"]["images"][0]["format"] == "png"
    assert call["json"]["images"][0]["data"]
    assert raw_text == "한글 상점\n합계 11,000"


def test_hyperclova_dash_uses_forced_function_call():
    client = FakeHttpClient(
        {
            "result": {
                "message": {
                    "toolCalls": [
                        {
                            "function": {
                                "name": "extract_bookkeeping_document",
                                "arguments": structured_arguments(),
                            }
                        }
                    ]
                }
            }
        }
    )
    provider = HyperClovaLlmProvider("test-key", client=client)

    result = provider.structure("한글 상점\n합계 11,000")

    call = client.calls[0]
    assert call["url"].endswith("/v3/chat-completions/HCX-DASH-002")
    assert call["headers"]["Authorization"] == "Bearer test-key"
    assert call["json"]["toolChoice"]["function"]["name"] == "extract_bookkeeping_document"
    schema = call["json"]["tools"][0]["function"]["parameters"]
    assert "total_amount" in schema["properties"]
    assert result.vendor_name == "한글 상점"
    assert result.total_amount == 11_000
    assert result.confidence_score == pytest.approx(0.93)
    assert result.raw_text.startswith("한글 상점")


def test_llm_failure_falls_back_to_mock(samples):
    class FailingLlm:
        def structure(self, raw_text: str) -> ExtractedDocument:
            raise ExtractionUnavailableError("provider failed")

    provider = FallbackLlmProvider(FailingLlm(), MockLlmProvider())
    result = provider.structure(samples[0]["raw_text"])
    assert result.vendor_name == "스타벅스 강남점"

    result, fallback_used, provider_name = provider.structure_with_metadata(samples[0]["raw_text"])
    assert result.vendor_name == "스타벅스 강남점"
    assert fallback_used is True
    assert provider_name == "mock"


def test_llm_programming_error_does_not_fall_back(samples):
    class BrokenLlm:
        def structure(self, raw_text: str) -> ExtractedDocument:
            raise RuntimeError("implementation bug")

    provider = FallbackLlmProvider(BrokenLlm(), MockLlmProvider())
    with pytest.raises(RuntimeError, match="implementation bug"):
        provider.structure(samples[0]["raw_text"])


def test_document_pipeline_keeps_ocr_and_llm_independent():
    class StubOcr:
        def extract_text(self, request: ExtractionRequest) -> str:
            assert request.file_data == b"image"
            return "OCR 결과"

    class StubLlm:
        def structure(self, raw_text: str) -> ExtractedDocument:
            assert raw_text == "OCR 결과"
            return ExtractedDocument(
                document_type="unknown",
                transaction_date=None,
                vendor_name=None,
                item_name=None,
                supply_amount=None,
                vat_amount=None,
                total_amount=None,
                payment_method=None,
                confidence_score=0.0,
                missing_fields=["document_type"],
                raw_text=raw_text,
            )

    pipeline = ProviderDocumentExtractor(StubOcr(), StubLlm())
    result = pipeline.extract(ExtractionRequest(file_data=b"image", media_type="image/png"))
    assert result.raw_text == "OCR 결과"


def test_document_pipeline_limits_ocr_text_length():
    class LongOcr:
        def extract_text(self, request: ExtractionRequest) -> str:
            return "가" * 11

    pipeline = ProviderDocumentExtractor(LongOcr(), MockLlmProvider(), max_text_chars=10)
    with pytest.raises(ExtractionUnavailableError, match="길이 제한"):
        pipeline.extract(ExtractionRequest(file_data=b"image", media_type="image/png"))


def test_provider_registry_accepts_additional_llm():
    class CustomLlm(MockLlmProvider):
        pass

    original = LLM_PROVIDER_FACTORIES.get("custom-test")
    register_llm_provider("custom-test", lambda settings, client: CustomLlm())
    try:
        extractor = get_document_extractor(Settings(llm_provider="custom-test"))
        assert extractor.llm.__class__ is CustomLlm
        outcome = extractor.extract_outcome(
            ExtractionRequest(raw_text="[영수증]\n가게\n합계 1,000")
        )
        assert outcome.llm_provider == "custom-test"
    finally:
        if original is None:
            LLM_PROVIDER_FACTORIES.pop("custom-test", None)
        else:
            LLM_PROVIDER_FACTORIES["custom-test"] = original


def test_provider_registry_ids_are_preserved_in_extraction_outcome():
    class CustomOcr:
        def extract_text(self, request: ExtractionRequest) -> str:
            return "[영수증]\n커스텀 상점\n합계 1,000"

    original_ocr = OCR_PROVIDER_FACTORIES.get("custom-ocr")
    register_ocr_provider("custom-ocr", lambda settings, client: CustomOcr())
    try:
        extractor = get_document_extractor(
            Settings(ocr_provider="custom-ocr", llm_provider="mock")
        )
        outcome = extractor.extract_outcome(
            ExtractionRequest(file_data=b"image", media_type="image/png")
        )
        assert outcome.ocr_provider == "custom-ocr"
        assert outcome.llm_provider == "mock"
        assert outcome.fallback_used is False
    finally:
        if original_ocr is None:
            OCR_PROVIDER_FACTORIES.pop("custom-ocr", None)
        else:
            OCR_PROVIDER_FACTORIES["custom-ocr"] = original_ocr


def test_factory_builds_clova_and_hyperclova_providers():
    ocr_client = FakeHttpClient({"images": []})
    llm_client = FakeHttpClient({"result": {}})
    settings = Settings(
        ocr_provider="clova",
        clova_ocr_invoke_url="https://ocr.example/infer",
        clova_ocr_secret="secret",
        llm_provider="hyperclova",
        clova_studio_api_key="key",
    )
    extractor = get_document_extractor(settings, ocr_client=ocr_client, llm_client=llm_client)
    assert extractor.ocr.__class__ is ClovaOcrProvider
    assert extractor.llm.__class__ is FallbackLlmProvider
