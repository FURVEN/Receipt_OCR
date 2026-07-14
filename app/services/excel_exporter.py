from datetime import datetime
from io import BytesIO
from pathlib import Path
import re

from openpyxl import Workbook
from openpyxl.styles import Font

from app.models import VoucherAnalysisResult


HEADERS = [
    "문서유형", "거래일자", "거래처", "품목", "공급가액", "부가세", "합계금액",
    "추천 계정과목", "추천 사유", "검증결과", "메모",
]
ILLEGAL_EXCEL_CHARACTERS = re.compile(r"[\x00-\x08\x0B\x0C\x0E-\x1F]")


def safe_excel_text(value: str) -> str:
    cleaned = ILLEGAL_EXCEL_CHARACTERS.sub("", value)
    if cleaned.lstrip().startswith(("=", "+", "-", "@")):
        return f"'{cleaned}"
    return cleaned


class ExcelExporter:
    def export_bytes(self, result: VoucherAnalysisResult) -> bytes:
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "전표마감"
        sheet.append(HEADERS)
        for cell in sheet[1]:
            cell.font = Font(bold=True)

        status_labels = {"valid": "정상", "mismatch": "불일치", "unverifiable": "검증불가"}
        sheet.append([
            safe_excel_text(result.voucher.evidence_type),
            safe_excel_text(result.extracted.transaction_date or ""),
            safe_excel_text(result.extracted.vendor_name or ""),
            safe_excel_text(result.extracted.item_name or ""),
            result.extracted.supply_amount if result.extracted.supply_amount is not None else "",
            result.extracted.vat_amount if result.extracted.vat_amount is not None else "",
            result.extracted.total_amount if result.extracted.total_amount is not None else "",
            safe_excel_text(result.recommendation.account_title),
            safe_excel_text(result.recommendation.reason),
            safe_excel_text(status_labels[result.validation.status]),
            safe_excel_text(result.voucher.memo),
        ])
        for column in range(5, 8):
            sheet.cell(row=2, column=column).number_format = "#,##0"
        widths = {5: 14, 6: 14, 7: 14, 9: 30, 11: 30}
        for column in range(1, 12):
            sheet.column_dimensions[chr(64 + column)].width = widths.get(column, 16)

        buffer = BytesIO()
        workbook.save(buffer)
        return buffer.getvalue()

    def export(self, result: VoucherAnalysisResult, output_dir: str | Path = "outputs") -> str:
        directory = Path(output_dir)
        directory.mkdir(parents=True, exist_ok=True)
        filename = f"voucher_result_{datetime.now():%Y%m%d_%H%M%S}.xlsx"
        path = directory / filename
        path.write_bytes(self.export_bytes(result))
        return str(path)
