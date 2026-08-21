from app.models import ExtractedDocument
from app.services.account_recommender import AccountRecommender
from app.services.mock_extractor import MockExtractor


def _document(vendor_name=None, item_name=None, raw_text=""):
    return ExtractedDocument(
        document_type="unknown", transaction_date=None, vendor_name=vendor_name,
        item_name=item_name, supply_amount=None, vat_amount=None, total_amount=None,
        payment_method=None, confidence_score=0, missing_fields=[], raw_text=raw_text,
    )


def test_recommend_welfare_from_cafe(samples):
    result = AccountRecommender().recommend(MockExtractor().extract(samples[0]["raw_text"]))
    assert result.account_title == "복리후생비"
    assert result.confidence_score == 0.9
    assert result.alternative_accounts == ["접대비"]
    assert "스타벅스" in result.reason


def test_recommend_travel_from_taxi(samples):
    result = AccountRecommender().recommend(MockExtractor().extract(samples[2]["raw_text"]))
    assert result.account_title == "여비교통비"
    assert result.confidence_score == 0.7


def test_recommend_fees_from_saas(samples):
    result = AccountRecommender().recommend(MockExtractor().extract(samples[3]["raw_text"]))
    assert result.account_title == "지급수수료"
    assert result.alternative_accounts == ["소프트웨어비"]


def test_recommend_supplies():
    assert AccountRecommender().recommend(_document(item_name="사무용품 문구 구매")).account_title == "소모품비"


def test_recommend_unclassified():
    result = AccountRecommender().recommend(_document("ABC상사", "알 수 없는 품목"))
    assert result.account_title == "미분류"
    assert result.confidence_score == 0.3
    assert result.alternative_accounts == []


def test_recommend_none_fields_no_crash():
    assert AccountRecommender().recommend(_document()).account_title == "미분류"
