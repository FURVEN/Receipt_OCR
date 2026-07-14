from app.models import AccountRecommendation, ExtractedDocument


ACCOUNT_RULES: list[dict[str, object]] = [
    {"account_title": "복리후생비", "keywords": ["커피", "카페", "스타벅스", "식당", "음식", "점심", "저녁", "식대", "샌드위치"], "alternatives": ["접대비"]},
    {"account_title": "여비교통비", "keywords": ["택시", "버스", "지하철", "교통", "주차", "KTX"], "alternatives": []},
    {"account_title": "지급수수료", "keywords": ["소프트웨어", "SaaS", "구독", "라이선스", "유지보수"], "alternatives": ["소프트웨어비"]},
    {"account_title": "소모품비", "keywords": ["사무용품", "문구", "프린터", "토너", "용지"], "alternatives": []},
    {"account_title": "교육훈련비", "keywords": ["교육", "강의", "세미나", "수강"], "alternatives": []},
    {"account_title": "통신비", "keywords": ["통신", "인터넷", "휴대폰"], "alternatives": []},
]


class AccountRecommender:
    def recommend(self, extracted: ExtractedDocument) -> AccountRecommendation:
        haystack = f"{extracted.vendor_name or ''} {extracted.item_name or ''} {extracted.raw_text}".lower()
        best_rule: dict[str, object] | None = None
        best_matches: list[str] = []
        for rule in ACCOUNT_RULES:
            matches = [keyword for keyword in rule["keywords"] if str(keyword).lower() in haystack]
            if len(matches) > len(best_matches):
                best_rule = rule
                best_matches = matches

        if best_rule is None:
            return AccountRecommendation(
                account_title="미분류",
                reason="매칭되는 키워드 없음",
                confidence_score=0.3,
                alternative_accounts=[],
            )
        return AccountRecommendation(
            account_title=str(best_rule["account_title"]),
            reason="키워드 매칭: " + ", ".join(best_matches),
            confidence_score=0.9 if len(best_matches) >= 2 else 0.7,
            alternative_accounts=list(best_rule["alternatives"]),
        )
