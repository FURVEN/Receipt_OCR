from app.models import ExtractedDocument
from app.services.amount_validator import AmountValidator


def _document(supply, vat, total):
    return ExtractedDocument(
        document_type="receipt", transaction_date=None, vendor_name=None, item_name=None,
        supply_amount=supply, vat_amount=vat, total_amount=total, payment_method=None,
        confidence_score=0, missing_fields=[], raw_text="",
    )


def test_validate_valid_amounts():
    result = AmountValidator().validate(_document(18182, 1818, 20000))
    assert result.is_valid is True
    assert result.status == "valid"
    assert (result.difference, result.expected_total, result.actual_total) == (0, 20000, 20000)


def test_validate_mismatch():
    result = AmountValidator().validate(_document(10000, 1000, 12000))
    assert result.is_valid is False
    assert result.status == "mismatch"
    assert result.difference == 1000
    assert "불일치" in result.message


def test_validate_unverifiable_missing_vat():
    result = AmountValidator().validate(_document(10000, None, 11000))
    assert result.is_valid is None
    assert result.status == "unverifiable"
    assert "vat_amount" in result.message


def test_validate_unverifiable_all_missing():
    result = AmountValidator().validate(_document(None, None, None))
    assert result.is_valid is None
    assert result.status == "unverifiable"
