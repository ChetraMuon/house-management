from datetime import date, datetime
from decimal import Decimal
from io import BytesIO

import pytest
from openpyxl import load_workbook
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import daily_report, models, report_excel
from app.database import Base


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    session = Session()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _summary(**overrides):
    summary = {
        "sales_count": 3,
        "revenue": Decimal("250.50"),
        "discount": Decimal("10.00"),
        "cash_received": Decimal("200.00"),
        "cash_change_given": Decimal("20.00"),
        "cash_net": Decimal("180.00"),
        "by_method": [
            {"method": "CASH", "count": 2, "amount": Decimal("150.50")},
            {"method": "TRANSFER", "count": 1, "amount": Decimal("100.00")},
        ],
        "products": [
            {"name": "Desk Lamp", "qty": 2, "amount": Decimal("150.50")},
            {"name": "Chair", "qty": 1, "amount": Decimal("100.00")},
        ],
    }
    summary.update(overrides)
    return summary


def _patch_senders(monkeypatch, messages, documents):
    monkeypatch.setattr(
        daily_report,
        "_send_telegram_message",
        lambda text, chat_id=None: messages.append(text) or True,
    )
    monkeypatch.setattr(
        daily_report,
        "_send_telegram_document",
        lambda filename, content, caption=None, chat_id=None: documents.append(
            (filename, content, caption)
        ) or True,
    )


def test_build_daily_report_message_includes_sales_details():
    text = daily_report.build_daily_report_message(
        date(2026, 12, 2),
        _summary(),
        low_stock=(1, [("Floor Lamp", 1, 3)]),
    )

    assert "DAILY SALES REPORT" in text
    assert "2026-12-02 (Wednesday)" in text
    assert "Sales: 3" in text
    assert "Revenue: $250.50" in text
    assert "Average sale: $83.50" in text
    assert "Discounts: $10.00" in text
    assert "Cash: 2 sale(s), $150.50" in text
    assert "Transfer: 1 sale(s), $100.00" in text
    assert "Net cash: $180.00" in text
    assert "Desk Lamp" in text
    assert "Floor Lamp: 1 left (min 3)" in text


def test_build_daily_report_message_for_empty_day():
    summary = _summary(
        sales_count=0,
        revenue=Decimal("0.00"),
        discount=Decimal("0.00"),
        cash_received=Decimal("0.00"),
        cash_change_given=Decimal("0.00"),
        cash_net=Decimal("0.00"),
        by_method=[],
        products=[],
    )
    text = daily_report.build_daily_report_message(date(2026, 12, 2), summary, low_stock=(0, []))

    assert "Sales: 0" in text
    assert "No paid sales on this day." in text
    assert "Average sale" not in text
    assert "Low stock: 0 item(s)" in text


def test_report_time_defaults_to_midnight(monkeypatch):
    monkeypatch.setattr(daily_report.settings, "DAILY_REPORT_TIME", "00:00")
    assert daily_report.report_time() == (0, 0)

    monkeypatch.setattr(daily_report.settings, "DAILY_REPORT_TIME", "7:05")
    assert daily_report.report_time() == (7, 5)

    monkeypatch.setattr(daily_report.settings, "DAILY_REPORT_TIME", "not-a-time")
    assert daily_report.report_time() == (0, 0)


def test_build_daily_report_workbook_has_summary_products_and_low_stock():
    content = report_excel.build_daily_report_workbook(
        date(2026, 12, 2),
        _summary(),
        low_stock=(2, [("Floor Lamp", 1, 3), ("Desk Lamp", 2, 5)]),
        generated_at=datetime(2026, 12, 3, 0, 0),
    )

    workbook = load_workbook(BytesIO(content))
    assert workbook.sheetnames == ["Summary", "Top Products", "Low Stock"]

    summary = workbook["Summary"]
    assert summary["B3"].value == "2026-12-02"
    assert summary["B4"].value == "Wednesday"
    assert summary["B8"].value == 3
    assert summary["B9"].value == 250.5
    assert summary["B10"].value == pytest.approx(83.5)
    assert summary["B11"].value == 10
    assert summary["B14"].value == 180
    assert summary["A17"].value == "Method"
    assert summary["A18"].value == "Cash"
    assert summary["C18"].value == 150.5

    products = workbook["Top Products"]
    assert products["A4"].value == "Desk Lamp"
    assert products["B4"].value == 2
    assert products["C4"].value == 150.5

    low_stock = workbook["Low Stock"]
    assert low_stock["A4"].value == "Floor Lamp"
    assert low_stock["D4"].value == 2
    assert low_stock["A5"].value == "Desk Lamp"
    assert low_stock["D5"].value == 3


def test_send_due_daily_report_sends_previous_day_once(monkeypatch, db):
    db.add(models.Product(
        sku="LOW-1",
        name="Desk Lamp",
        unit="pcs",
        price=Decimal("10.00"),
        cost=Decimal("5.00"),
        stock_qty=1,
        min_stock=3,
        is_active=True,
    ))
    db.commit()

    sent: list[str] = []
    documents: list[tuple] = []
    _patch_senders(monkeypatch, sent, documents)
    monkeypatch.setattr(daily_report.settings, "DAILY_REPORT_ENABLED", True)
    monkeypatch.setattr(daily_report.settings, "DAILY_REPORT_TIME", "00:00")

    assert daily_report.send_due_daily_report(datetime(2026, 12, 3, 0, 0), db=db) is True
    assert len(sent) == 1
    assert "2026-12-02" in sent[0]
    assert "No paid sales on this day." in sent[0]
    assert "Desk Lamp: 1 left (min 3)" in sent[0]

    assert len(documents) == 1
    filename, content, caption = documents[0]
    assert filename == "daily-report-2026-12-02.xlsx"
    assert content.startswith(b"PK")
    assert "2026-12-02" in caption
    workbook = load_workbook(BytesIO(content))
    assert "Summary" in workbook.sheetnames

    # The same day is not sent again, even after a restart or a later retry.
    assert daily_report.send_due_daily_report(datetime(2026, 12, 3, 0, 5), db=db) is False
    assert len(sent) == 1
    assert len(documents) == 1

    text_marker = db.get(models.Setting, daily_report.LAST_SENT_KEY)
    assert text_marker is not None
    assert text_marker.setting_value == "2026-12-02"
    excel_marker = db.get(models.Setting, daily_report.LAST_EXCEL_KEY)
    assert excel_marker is not None
    assert excel_marker.setting_value == "2026-12-02"


def test_send_due_daily_report_waits_until_scheduled_time(monkeypatch, db):
    sent: list[str] = []
    documents: list[tuple] = []
    _patch_senders(monkeypatch, sent, documents)
    monkeypatch.setattr(daily_report.settings, "DAILY_REPORT_ENABLED", True)
    monkeypatch.setattr(daily_report.settings, "DAILY_REPORT_TIME", "06:00")

    assert daily_report.send_due_daily_report(datetime(2026, 12, 2, 5, 59), db=db) is False
    assert sent == []
    assert documents == []


def test_send_due_daily_report_retries_after_failure(monkeypatch, db):
    attempts: list[str] = []
    documents: list[tuple] = []

    def failing_send(text, chat_id=None):
        attempts.append(text)
        return False

    monkeypatch.setattr(daily_report, "_send_telegram_message", failing_send)
    monkeypatch.setattr(
        daily_report,
        "_send_telegram_document",
        lambda filename, content, caption=None, chat_id=None: documents.append(
            (filename, content)
        ) or True,
    )
    monkeypatch.setattr(daily_report.settings, "DAILY_REPORT_ENABLED", True)
    monkeypatch.setattr(daily_report.settings, "DAILY_REPORT_TIME", "00:00")

    now = datetime(2026, 12, 3, 0, 0)
    assert daily_report.send_due_daily_report(now, db=db) is False
    assert daily_report.send_due_daily_report(now, db=db) is False
    assert len(attempts) == 2
    assert documents == []
    assert db.get(models.Setting, daily_report.LAST_SENT_KEY) is None
    assert db.get(models.Setting, daily_report.LAST_EXCEL_KEY) is None


def test_send_due_daily_report_retries_only_the_excel_upload(monkeypatch, db):
    sent: list[str] = []
    documents: list[tuple] = []

    _patch_senders(monkeypatch, sent, documents)

    def failing_document(filename, content, caption=None, chat_id=None):
        documents.append((filename, content, caption))
        return False

    monkeypatch.setattr(daily_report, "_send_telegram_document", failing_document)
    monkeypatch.setattr(daily_report.settings, "DAILY_REPORT_ENABLED", True)
    monkeypatch.setattr(daily_report.settings, "DAILY_REPORT_TIME", "00:00")

    now = datetime(2026, 12, 3, 0, 0)
    assert daily_report.send_due_daily_report(now, db=db) is False
    assert len(sent) == 1
    assert len(documents) == 1
    assert db.get(models.Setting, daily_report.LAST_SENT_KEY) is not None

    # The text was already delivered, so a retry only uploads the file.
    assert daily_report.send_due_daily_report(now, db=db) is False
    assert len(sent) == 1
    assert len(documents) == 2

    monkeypatch.setattr(
        daily_report,
        "_send_telegram_document",
        lambda filename, content, caption=None, chat_id=None: documents.append(
            (filename, content, caption)
        ) or True,
    )
    assert daily_report.send_due_daily_report(now, db=db) is True
    assert len(sent) == 1
    assert len(documents) == 3
    assert db.get(models.Setting, daily_report.LAST_EXCEL_KEY) is not None


def test_send_due_daily_report_can_be_disabled(monkeypatch, db):
    sent: list[str] = []
    documents: list[tuple] = []
    _patch_senders(monkeypatch, sent, documents)
    monkeypatch.setattr(daily_report.settings, "DAILY_REPORT_ENABLED", False)

    assert daily_report.send_due_daily_report(datetime(2026, 12, 3, 0, 0), db=db) is False
    assert sent == []
    assert documents == []
