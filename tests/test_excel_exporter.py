from pathlib import Path
from io import BytesIO

from openpyxl import load_workbook

from app.services.analyzer import analyze
from app.services.excel_exporter import ExcelExporter, HEADERS


def test_excel_file_created(samples, tmp_path):
    path = Path(ExcelExporter().export(analyze(samples[0]["raw_text"]), output_dir=tmp_path))
    assert path.exists()
    assert path.name.startswith("voucher_result_")
    assert path.suffix == ".xlsx"


def test_excel_headers(samples, tmp_path):
    path = ExcelExporter().export(analyze(samples[0]["raw_text"]), output_dir=tmp_path)
    sheet = load_workbook(path)["전표마감"]
    assert [cell.value for cell in sheet[1]] == HEADERS


def test_excel_data_row_exists(samples, tmp_path):
    path = ExcelExporter().export(analyze(samples[0]["raw_text"]), output_dir=tmp_path)
    sheet = load_workbook(path)["전표마감"]
    assert sheet.cell(2, 3).value == "스타벅스 강남점"
    assert sheet.cell(2, 7).value == 20000
    assert sheet.cell(2, 10).value == "정상"


def test_excel_formula_injection_is_escaped(samples):
    result = analyze(samples[0]["raw_text"])
    result.extracted.vendor_name = "  =HYPERLINK(\"https://evil.example\")"
    result.extracted.item_name = "+cmd|' /C calc'!A0"
    result.recommendation.reason = "@SUM(1+1)\x00"

    sheet = load_workbook(BytesIO(ExcelExporter().export_bytes(result)))["전표마감"]

    for cell in (sheet.cell(2, 3), sheet.cell(2, 4), sheet.cell(2, 9)):
        assert cell.data_type == "s"
        assert cell.value.startswith("'")
    assert "\x00" not in sheet.cell(2, 9).value
