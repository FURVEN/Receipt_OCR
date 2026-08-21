import re

from app.models import DocumentType, ExtractedDocument


def parse_amount(text: str) -> int | None:
    digits = re.sub(r"\D", "", text or "")
    return int(digits) if digits else None


def classify_document_type(raw_text: str) -> DocumentType:
    if "세금계산서" in raw_text:
        return "tax_invoice"
    if "영수증" in raw_text:
        return "receipt"
    return "unknown"


def _label_value(lines: list[str], labels: tuple[str, ...]) -> str | None:
    for line in lines:
        label, separator, value = line.partition(":")
        if separator and label.strip() in labels:
            value = value.strip()
            return value or None
    return None


class MockExtractor:
    def extract(self, raw_text: str) -> ExtractedDocument:
        raw_text = raw_text or ""
        lines = raw_text.splitlines()
        document_type = classify_document_type(raw_text)

        date_match = re.search(r"(\d{4})[-./](\d{1,2})[-./](\d{1,2})", raw_text)
        transaction_date = None
        if date_match:
            year, month, day = date_match.groups()
            transaction_date = f"{year}-{int(month):02d}-{int(day):02d}"

        vendor_name = _label_value(lines, ("공급자",))
        if vendor_name is None:
            vendor_name = next(
                (
                    line.strip()
                    for line in lines
                    if line.strip() and not line.lstrip().startswith("[") and ":" not in line
                ),
                None,
            )

        item_name = _label_value(lines, ("품목",))
        supply_amount = parse_amount(_label_value(lines, ("공급가액",)) or "")
        vat_amount = parse_amount(_label_value(lines, ("부가세", "세액")) or "")
        total_amount = parse_amount(_label_value(lines, ("합계금액", "합계", "총액")) or "")
        payment_method = _label_value(lines, ("결제수단",))

        values = {
            "document_type": None if document_type == "unknown" else document_type,
            "transaction_date": transaction_date,
            "vendor_name": vendor_name,
            "item_name": item_name,
            "supply_amount": supply_amount,
            "vat_amount": vat_amount,
            "total_amount": total_amount,
            "payment_method": payment_method,
        }
        missing_fields = [name for name, value in values.items() if value is None]
        return ExtractedDocument(
            document_type=document_type,
            transaction_date=transaction_date,
            vendor_name=vendor_name,
            item_name=item_name,
            supply_amount=supply_amount,
            vat_amount=vat_amount,
            total_amount=total_amount,
            payment_method=payment_method,
            confidence_score=round((8 - len(missing_fields)) / 8, 2),
            missing_fields=missing_fields,
            raw_text=raw_text,
        )
