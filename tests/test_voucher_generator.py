from app.models import ExtractedDocument
from app.services.account_recommender import AccountRecommender
from app.services.amount_validator import AmountValidator
from app.services.mock_extractor import MockExtractor
from app.services.voucher_generator import VoucherGenerator


def _pipeline(raw_text):
    extracted = MockExtractor().extract(raw_text)
    recommendation = AccountRecommender().recommend(extracted)
    validation = AmountValidator().validate(extracted)
    return extracted, recommendation, validation, VoucherGenerator().generate(extracted, recommendation, validation)


def _document(supply=10000, vat=0, total=10000):
    return ExtractedDocument(
        document_type="receipt", transaction_date="2026-07-01", vendor_name="테스트",
        item_name="품목", supply_amount=supply, vat_amount=vat, total_amount=total,
        payment_method="현금", confidence_score=1, missing_fields=[], raw_text="",
    )


def test_debit_account_from_recommendation(samples):
    *_, voucher = _pipeline(samples[0]["raw_text"])
    assert voucher.debit_account == "복리후생비"
    assert voucher.lines[0].line_type == "debit"
    assert voucher.lines[0].account_title == "복리후생비"
    assert voucher.lines[0].amount == 18182


def test_vat_line_included_when_vat_positive(samples):
    *_, voucher = _pipeline(samples[0]["raw_text"])
    assert len(voucher.lines) == 3
    assert voucher.lines[1].account_title == "부가세대급금"
    assert voucher.lines[1].amount == 1818


def test_no_vat_line_when_vat_zero():
    extracted = _document()
    recommendation = AccountRecommender().recommend(extracted)
    validation = AmountValidator().validate(extracted)
    voucher = VoucherGenerator().generate(extracted, recommendation, validation)
    assert len(voucher.lines) == 2
    assert all(line.account_title != "부가세대급금" for line in voucher.lines)


def test_credit_account_corporate_card(samples):
    *_, voucher = _pipeline(samples[0]["raw_text"])
    assert voucher.credit_account == "미지급금"
    assert voucher.lines[-1].line_type == "credit"
    assert voucher.lines[-1].amount == 20000


def test_debit_credit_balance(samples):
    *_, voucher = _pipeline(samples[0]["raw_text"])
    debit = sum(line.amount for line in voucher.lines if line.line_type == "debit")
    credit = sum(line.amount for line in voucher.lines if line.line_type == "credit")
    assert debit == credit == 20000


def test_memo_on_mismatch():
    extracted = _document(total=12000, vat=1000)
    recommendation = AccountRecommender().recommend(extracted)
    validation = AmountValidator().validate(extracted)
    voucher = VoucherGenerator().generate(extracted, recommendation, validation)
    assert voucher.memo == "금액 불일치 확인 필요"
    assert voucher.validation_status == "mismatch"
