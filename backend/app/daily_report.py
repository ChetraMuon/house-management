"""Daily sales report sent to Telegram.

The report covers the previous local calendar day and is sent at
DAILY_REPORT_TIME (default 00:00, server local time) as a text message plus
an Excel workbook. Marker rows in the settings table make each part
idempotent, so restarting the server does not send the same day twice.
Failed sends are retried by the background loop.
"""
import asyncio
import logging
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import database, models
from .config import settings
from .report_excel import build_daily_report_workbook, daily_report_filename
from .reporting import sales_summary
from .telegram import _send_telegram_document, _send_telegram_message

logger = logging.getLogger("house.daily_report")
LAST_SENT_KEY = "daily_report_last_sent_day"
LAST_EXCEL_KEY = "daily_report_last_excel_day"
CHECK_INTERVAL_SECONDS = 60
LOW_STOCK_LIMIT = 5
TOP_PRODUCT_LIMIT = 5

_METHOD_LABELS = {"CASH": "Cash", "CARD": "Card", "TRANSFER": "Transfer"}


def _money(value) -> str:
    return f"${float(value or 0):,.2f}"


def report_time() -> tuple[int, int]:
    """Return (hour, minute) for DAILY_REPORT_TIME, falling back to midnight."""
    raw = (settings.DAILY_REPORT_TIME or "").strip()
    try:
        hour_text, minute_text = raw.split(":", 1)
        hour, minute = int(hour_text), int(minute_text)
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            return hour, minute
    except (TypeError, ValueError):
        pass
    logger.warning("Invalid DAILY_REPORT_TIME %r; using 00:00", raw)
    return 0, 0


def low_stock_items(db: Session, limit: int | None = LOW_STOCK_LIMIT) -> tuple[int, list[tuple[str, int, int]]]:
    """Return the total low-stock count plus the most urgent items.

    Pass ``limit=None`` to get every item (used by the Excel attachment).
    """
    rows = [
        tuple(row)
        for row in db.execute(
            select(models.Product.name, models.Product.stock_qty, models.Product.min_stock)
            .where(
                models.Product.is_active.is_(True),
                models.Product.stock_qty <= models.Product.min_stock,
            )
            .order_by(models.Product.stock_qty.asc(), models.Product.name.asc())
        ).all()
    ]
    return len(rows), (rows if limit is None else rows[:limit])


def build_daily_report_message(
    day: date,
    summary: dict,
    low_stock: tuple[int, list[tuple[str, int, int]]] | None = None,
) -> str:
    count = int(summary.get("sales_count") or 0)
    revenue = summary.get("revenue") or 0
    discount = summary.get("discount") or 0

    lines = [
        "📊 DAILY SALES REPORT",
        f"Date: {day.isoformat()} ({day.strftime('%A')})",
        "",
        f"Sales: {count}",
        f"Revenue: {_money(revenue)}",
    ]
    if count:
        lines.append(f"Average sale: {_money(float(revenue) / count)}")
    if float(discount or 0):
        lines.append(f"Discounts: {_money(discount)}")

    methods = summary.get("by_method") or []
    lines += ["", "💳 Payment methods"]
    if methods:
        for row in methods:
            label = _METHOD_LABELS.get(row["method"], row["method"])
            lines.append(
                f"• {label}: {int(row['count'])} sale(s), {_money(row['amount'])}"
            )
    else:
        lines.append("• none")

    cash_received = summary.get("cash_received") or 0
    if float(cash_received or 0):
        lines += [
            "",
            "🧾 Cash",
            f"Received: {_money(cash_received)}",
            f"Change given: {_money(summary.get('cash_change_given'))}",
            f"Net cash: {_money(summary.get('cash_net'))}",
        ]

    products = summary.get("products") or []
    if products:
        lines += ["", "🏆 Top products"]
        for index, product in enumerate(products[:TOP_PRODUCT_LIMIT], start=1):
            lines.append(
                f"{index}. {product['name']} — {int(product['qty'])} pcs, "
                f"{_money(product['amount'])}"
            )
        remaining = len(products) - TOP_PRODUCT_LIMIT
        if remaining > 0:
            lines.append(f"…and {remaining} more product(s)")

    if low_stock is not None:
        total, items = low_stock
        lines += ["", f"⚠️ Low stock: {total} item(s)"]
        if items:
            for name, stock_qty, min_stock in items:
                lines.append(f"• {name}: {stock_qty} left (min {min_stock})")
            remaining = total - len(items)
            if remaining > 0:
                lines.append(f"…and {remaining} more low-stock item(s)")
        else:
            lines.append("• none — all stocked items are above their minimum")

    if count == 0:
        lines += ["", "No paid sales on this day."]

    text = "\n".join(lines)
    # Telegram rejects messages longer than 4096 characters.
    if len(text) > 4000:
        text = text[:3990].rstrip() + "\n…"
    return text


def _already_sent(session: Session, key: str, day: date) -> bool:
    marker = session.get(models.Setting, key)
    return marker is not None and marker.setting_value == day.isoformat()


def _mark_sent(session: Session, key: str, day: date) -> None:
    marker = session.get(models.Setting, key)
    if marker is None:
        session.add(models.Setting(setting_key=key, setting_value=day.isoformat()))
    else:
        marker.setting_value = day.isoformat()
    session.commit()


def send_due_daily_report(now: datetime | None = None, db: Session | None = None) -> bool:
    """Send the previous day's report once, if the schedule time has passed.

    The text summary and the Excel attachment are tracked separately, so a
    failed upload is retried without sending the text message twice. Returns
    True only when both parts were delivered.
    """
    if not settings.DAILY_REPORT_ENABLED:
        return False

    now = now or datetime.now()
    hour, minute = report_time()
    if (now.hour, now.minute) < (hour, minute):
        return False

    report_day = now.date() - timedelta(days=1)
    owns_session = db is None
    session = db or database.SessionLocal()
    try:
        text_sent = _already_sent(session, LAST_SENT_KEY, report_day)
        excel_sent = _already_sent(session, LAST_EXCEL_KEY, report_day)
        if text_sent and excel_sent:
            return False

        summary = sales_summary(session, report_day, report_day, None)
        low_stock_total, low_stock_all = low_stock_items(session, limit=None)
        chat_id = settings.DAILY_REPORT_CHAT_ID.strip() or None

        if not text_sent:
            text = build_daily_report_message(
                report_day,
                summary,
                (low_stock_total, low_stock_all[:LOW_STOCK_LIMIT]),
            )
            if not _send_telegram_message(text, chat_id=chat_id):
                return False
            _mark_sent(session, LAST_SENT_KEY, report_day)

        if not excel_sent:
            workbook = build_daily_report_workbook(
                report_day,
                summary,
                (low_stock_total, low_stock_all),
            )
            caption = (
                f"📊 Daily sales report — {report_day.isoformat()} "
                f"({report_day.strftime('%A')})"
            )
            if not _send_telegram_document(
                daily_report_filename(report_day),
                workbook,
                caption=caption,
                chat_id=chat_id,
            ):
                return False
            _mark_sent(session, LAST_EXCEL_KEY, report_day)

        logger.info("Sent daily sales report for %s", report_day)
        return True
    except Exception:
        session.rollback()
        logger.exception("Could not send the daily sales report")
        return False
    finally:
        if owns_session:
            session.close()


async def daily_report_loop() -> None:
    """Check once a minute so missed or failed sends are retried."""
    while True:
        try:
            await asyncio.to_thread(send_due_daily_report)
        except asyncio.CancelledError:
            raise
        except Exception:  # never let the scheduler stop the app
            logger.exception("Daily sales report check failed")
        await asyncio.sleep(CHECK_INTERVAL_SECONDS)
