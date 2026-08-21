from app.models import VoucherAnalysisResult
from app.services.account_recommender import AccountRecommender
from app.services.amount_validator import AmountValidator
from app.services.mock_extractor import MockExtractor
from app.services.voucher_generator import VoucherGenerator


def analyze(raw_text: str) -> VoucherAnalysisResult:
    if not raw_text or not raw_text.strip():
        raise ValueError("raw_text is empty")
    extracted = MockExtractor().extract(raw_text)
    recommendation = AccountRecommender().recommend(extracted)
    validation = AmountValidator().validate(extracted)
    voucher = VoucherGenerator().generate(extracted, recommendation, validation)
    return VoucherAnalysisResult(
        extracted=extracted,
        recommendation=recommendation,
        validation=validation,
        voucher=voucher,
    )
