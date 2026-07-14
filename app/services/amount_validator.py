from app.models import AmountValidationResult, ExtractedDocument


class AmountValidator:
    def validate(self, extracted: ExtractedDocument) -> AmountValidationResult:
        fields = {
            "supply_amount": extracted.supply_amount,
            "vat_amount": extracted.vat_amount,
            "total_amount": extracted.total_amount,
        }
        missing = [name for name, value in fields.items() if value is None]
        if missing:
            return AmountValidationResult(
                is_valid=None,
                status="unverifiable",
                expected_total=None,
                actual_total=extracted.total_amount,
                difference=None,
                message="금액 누락으로 검증 불가: " + ", ".join(missing),
            )

        expected = int(extracted.supply_amount) + int(extracted.vat_amount)
        actual = int(extracted.total_amount)
        difference = actual - expected
        if difference == 0:
            return AmountValidationResult(
                is_valid=True,
                status="valid",
                expected_total=expected,
                actual_total=actual,
                difference=0,
                message="금액 검증 통과: 공급가액 + 부가세 = 합계금액",
            )
        return AmountValidationResult(
            is_valid=False,
            status="mismatch",
            expected_total=expected,
            actual_total=actual,
            difference=difference,
            message=f"금액 불일치: 기대 합계 {expected}, 실제 {actual} (차이 {difference})",
        )
