"""Excel workbook attached to the Telegram daily sales report.

The workbook mirrors the Telegram message and the Reports page: a summary
sheet with totals and payment methods, a top-products sheet, and a low-stock
sheet. It is generated in memory and uploaded to Telegram as an .xlsx file.
"""
from datetime import date, datetime
from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

MONEY_FORMAT = '"$"#,##0.00'

_HEADER_FILL = PatternFill("solid", fgColor="1F4E78")
_HEADER_FONT = Font(bold=True, color="FFFFFF")
_TITLE_FONT = Font(bold=True, size=15, color="1F4E78")
_LABEL_FONT = Font(bold=True)
_TOTAL_FONT = Font(bold=True)
_BORDER = Border(bottom=Side(style="thin", color="D9D9D9"))

_METHOD_LABELS = {"CASH": "Cash", "CARD": "Card", "TRANSFER": "Transfer"}


def daily_report_filename(day: date) -> str:
    return f"daily-report-{day.isoformat()}.xlsx"


def _write_title(ws, title: str, columns: int) -> None:
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=columns)
    cell = ws.cell(row=1, column=1, value=title)
    cell.font = _TITLE_FONT
    cell.alignment = Alignment(vertical="center")
    ws.row_dimensions[1].height = 24


def _header_row(ws, row: int, labels: list[str]) -> None:
    for column, label in enumerate(labels, start=1):
        cell = ws.cell(row=row, column=column, value=label)
        cell.fill = _HEADER_FILL
        cell.font = _HEADER_FONT
        cell.alignment = Alignment(horizontal="center")
        cell.border = _BORDER


def _set_widths(ws, widths: list[int]) -> None:
    for column, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(column)].width = width


def _money(value) -> float:
    return float(value or 0)


def _safe_text(value) -> str:
    """Keep spreadsheet formulas from being injected through product names."""
    text = "" if value is None else str(value)
    if text.startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + text
    return text


def _summary_sheet(ws, day: date, summary: dict, generated_at: datetime) -> None:
    _write_title(ws, "DAILY SALES REPORT", 3)
    ws["A3"] = "Date"
    ws["B3"] = day.isoformat()
    ws["A4"] = "Day"
    ws["B4"] = day.strftime("%A")
    ws["A5"] = "Generated"
    ws["B5"] = generated_at.strftime("%Y-%m-%d %H:%M")
    for row in range(3, 6):
        ws.cell(row=row, column=1).font = _LABEL_FONT

    count = int(summary.get("sales_count") or 0)
    revenue = _money(summary.get("revenue"))
    discount = _money(summary.get("discount"))
    cash_received = _money(summary.get("cash_received"))

    ws["A7"] = "Key figures"
    ws["A7"].font = _LABEL_FONT
    metrics = [
        ("Paid sales", count, None),
        ("Revenue", revenue, MONEY_FORMAT),
        ("Average sale", revenue / count if count else 0, MONEY_FORMAT),
        ("Discounts", discount, MONEY_FORMAT),
        ("Cash received", cash_received, MONEY_FORMAT),
        ("Change given", _money(summary.get("cash_change_given")), MONEY_FORMAT),
        ("Net cash", _money(summary.get("cash_net")), MONEY_FORMAT),
    ]
    for offset, (label, value, number_format) in enumerate(metrics, start=8):
        ws.cell(row=offset, column=1, value=label)
        cell = ws.cell(row=offset, column=2, value=value)
        if number_format:
            cell.number_format = number_format

    methods = summary.get("by_method") or []
    method_title_row = 8 + len(metrics) + 1
    ws.cell(row=method_title_row, column=1, value="Payment methods").font = _LABEL_FONT
    _header_row(ws, method_title_row + 1, ["Method", "Sales", "Amount"])

    row = method_title_row + 2
    if methods:
        for method in methods:
            ws.cell(row=row, column=1, value=_METHOD_LABELS.get(method["method"], method["method"]))
            ws.cell(row=row, column=2, value=int(method["count"]))
            amount = ws.cell(row=row, column=3, value=_money(method["amount"]))
            amount.number_format = MONEY_FORMAT
            row += 1
        ws.cell(row=row, column=1, value="Total").font = _TOTAL_FONT
        ws.cell(row=row, column=2, value=sum(int(m["count"]) for m in methods)).font = _TOTAL_FONT
        total = ws.cell(
            row=row,
            column=3,
            value=sum(_money(m["amount"]) for m in methods),
        )
        total.font = _TOTAL_FONT
        total.number_format = MONEY_FORMAT
    else:
        ws.cell(row=row, column=1, value="No paid sales on this day.")

    _set_widths(ws, [24, 18, 18])


def _products_sheet(ws, products: list[dict]) -> None:
    _write_title(ws, "TOP PRODUCTS", 3)
    _header_row(ws, 3, ["Product", "Quantity", "Revenue"])
    ws.freeze_panes = "A4"

    row = 4
    for product in products:
        ws.cell(row=row, column=1, value=_safe_text(product["name"]))
        ws.cell(row=row, column=2, value=int(product["qty"]))
        amount = ws.cell(row=row, column=3, value=_money(product["amount"]))
        amount.number_format = MONEY_FORMAT
        row += 1

    if products:
        ws.cell(row=row, column=1, value="Total").font = _TOTAL_FONT
        ws.cell(row=row, column=2, value=sum(int(p["qty"]) for p in products)).font = _TOTAL_FONT
        total = ws.cell(row=row, column=3, value=sum(_money(p["amount"]) for p in products))
        total.font = _TOTAL_FONT
        total.number_format = MONEY_FORMAT
    else:
        ws.cell(row=row, column=1, value="No paid sales on this day.")

    _set_widths(ws, [36, 14, 18])


def _low_stock_sheet(ws, low_stock: tuple[int, list[tuple[str, int, int]]] | None) -> None:
    _write_title(ws, "LOW STOCK", 4)
    _header_row(ws, 3, ["Product", "In stock", "Minimum", "Shortfall"])
    ws.freeze_panes = "A4"

    total, items = low_stock or (0, [])
    row = 4
    for name, stock_qty, min_stock in items:
        ws.cell(row=row, column=1, value=_safe_text(name))
        ws.cell(row=row, column=2, value=int(stock_qty))
        ws.cell(row=row, column=3, value=int(min_stock))
        ws.cell(row=row, column=4, value=max(int(min_stock) - int(stock_qty), 0))
        row += 1

    if not items:
        ws.cell(row=row, column=1, value="No low-stock items.")
    elif total > len(items):
        ws.cell(row=row, column=1, value=f"...and {total - len(items)} more item(s)").font = _TOTAL_FONT

    _set_widths(ws, [36, 14, 14, 14])


def build_daily_report_workbook(
    day: date,
    summary: dict,
    low_stock: tuple[int, list[tuple[str, int, int]]] | None = None,
    generated_at: datetime | None = None,
) -> bytes:
    """Return an .xlsx workbook for one day's sales summary."""
    generated_at = generated_at or datetime.now()
    workbook = Workbook()

    summary_sheet = workbook.active
    summary_sheet.title = "Summary"
    _summary_sheet(summary_sheet, day, summary, generated_at)

    _products_sheet(workbook.create_sheet("Top Products"), summary.get("products") or [])
    _low_stock_sheet(workbook.create_sheet("Low Stock"), low_stock)

    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()
