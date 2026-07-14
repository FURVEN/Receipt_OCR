from app.models import ExtractedDocument, VoucherAnalysisResult
from app.services.account_recommender import AccountRecommender
from app.services.amount_validator import AmountValidator
from app.services.mock_extractor import MockExtractor
from app.services.voucher_generator import VoucherGenerator


def analyze_extracted(extracted: ExtractedDocument) -> VoucherAnalysisResult:
    recommendation = AccountRecommender().recommend(extracted)
    validation = AmountValidator().validate(extracted)
    voucher = VoucherGenerator().generate(extracted, recommendation, validation)
    return VoucherAnalysisResult(
        extracted=extracted,
        recommendation=recommendation,
        validation=validation,
        voucher=voucher,
    )


def analyze(raw_text: str) -> VoucherAnalysisResult:
    if not raw_text or not raw_text.strip():
        raise ValueError("raw_text is empty")
    return analyze_extracted(MockExtractor().extract(raw_text))
