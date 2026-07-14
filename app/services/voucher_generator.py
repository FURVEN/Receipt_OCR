from app.models import (
    AccountRecommendation,
    AmountValidationResult,
    ExtractedDocument,
    VoucherDraft,
    VoucherLine,
)


class VoucherGenerator:
    def generate(
        self,
        extracted: ExtractedDocument,
        recommendation: AccountRecommendation,
        validation: AmountValidationResult,
    ) -> VoucherDraft:
        supply = extracted.supply_amount or 0
        vat = extracted.vat_amount or 0
        total = extracted.total_amount or 0
        description = f"{extracted.vendor_name or '거래처미상'} / {extracted.item_name or '품목미상'}"
        lines = [VoucherLine(line_type="debit", account_title=recommendation.account_title, amount=supply, description=description)]
        if vat:
            lines.append(VoucherLine(line_type="debit", account_title="부가세대급금", amount=vat, description=description))
        lines.append(VoucherLine(line_type="credit", account_title="미지급금", amount=total, description=description))

        if validation.status == "mismatch":
            memo = "금액 불일치 확인 필요"
        elif validation.status == "unverifiable":
            memo = "누락 필드 확인 필요: " + ", ".join(extracted.missing_fields)
        elif extracted.missing_fields:
            memo = "누락 필드: " + ", ".join(extracted.missing_fields)
        else:
            memo = ""

        evidence_types = {"receipt": "영수증", "tax_invoice": "전자세금계산서", "unknown": "기타증빙"}
        return VoucherDraft(
            voucher_date=extracted.transaction_date,
            vendor_name=extracted.vendor_name,
            description=description,
            debit_account=recommendation.account_title,
            credit_account="미지급금",
            supply_amount=supply,
            vat_amount=vat,
            total_amount=total,
            evidence_type=evidence_types[extracted.document_type],
            validation_status=validation.status,
            memo=memo,
            lines=lines,
        )
