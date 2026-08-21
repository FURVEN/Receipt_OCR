import pytest

from app.services.mock_extractor import MockExtractor, classify_document_type, parse_amount


def test_classify_receipt(samples):
    assert classify_document_type(samples[0]["raw_text"]) == "receipt"


def test_classify_tax_invoice(samples):
    assert classify_document_type(samples[4]["raw_text"]) == "tax_invoice"


def test_classify_unknown():
    assert classify_document_type("안녕하세요 이 문서는 회의록입니다") == "unknown"


def test_parse_amount_comma():
    assert parse_amount("18,182") == 18182


def test_parse_amount_won_symbol():
    assert parse_amount("₩20,000") == 20000


def test_parse_amount_won_suffix():
    assert parse_amount("500000원") == 500000


def test_parse_amount_empty_returns_none():
    assert parse_amount("") is None
    assert parse_amount("금액없음") is None


def test_extract_transaction_date(samples):
    assert MockExtractor().extract(samples[0]["raw_text"]).transaction_date == "2026-07-01"


def test_extract_vendor_name(samples):
    assert MockExtractor().extract(samples[0]["raw_text"]).vendor_name == "스타벅스 강남점"


def test_extract_vendor_from_supplier_label(samples):
    assert MockExtractor().extract(samples[4]["raw_text"]).vendor_name == "주식회사 테스트소프트"


def test_extract_item_name(samples):
    assert MockExtractor().extract(samples[0]["raw_text"]).item_name == "커피, 샌드위치"


def test_extract_amounts(samples):
    result = MockExtractor().extract(samples[0]["raw_text"])
    assert (result.supply_amount, result.vat_amount, result.total_amount) == (18182, 1818, 20000)


def test_extract_vat_from_tax_label(samples):
    assert MockExtractor().extract(samples[4]["raw_text"]).vat_amount == 50000


def test_extract_payment_method(samples):
    assert MockExtractor().extract(samples[0]["raw_text"]).payment_method == "법인카드"


def test_missing_payment_method_tracked(samples):
    result = MockExtractor().extract(samples[4]["raw_text"])
    assert result.payment_method is None
    assert "payment_method" in result.missing_fields
    assert result.confidence_score == pytest.approx(0.88, abs=0.01)


def test_extract_all_samples_match_expected(samples):
    for sample in samples:
        result = MockExtractor().extract(sample["raw_text"])
        expected = sample["expected"]
        for field in (
            "document_type", "vendor_name", "transaction_date", "item_name",
            "supply_amount", "vat_amount", "total_amount", "payment_method",
        ):
            assert getattr(result, field) == expected[field]
