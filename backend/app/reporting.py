"""Shared sales reporting queries.

Used by the reports API and by the scheduled Telegram daily report so both
always show the same numbers.
"""
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import models


def bounds(start: date, end: date) -> tuple[datetime, datetime]:
    """Return the half-open datetime range for an inclusive date range."""
    return (
        datetime.combine(start, datetime.min.time()),
        datetime.combine(end + timedelta(days=1), datetime.min.time()),
    )


def sales_summary(db: Session, start: date, end: date, user_id: int | None = None) -> dict:
    """Totals for PAID sales in the inclusive local-date range."""
    s, e = bounds(start, end)
    base = [models.Sale.status == "PAID", models.Sale.paid_at >= s, models.Sale.paid_at < e]
    if user_id:
        base.append(models.Sale.created_by == user_id)

    count, revenue, discount = db.execute(
        select(
            func.count(models.Sale.id),
            func.coalesce(func.sum(models.Sale.total), 0),
            func.coalesce(func.sum(models.Sale.discount), 0),
        ).where(*base)
    ).one()

    by_method = db.execute(
        select(
            models.Payment.method,
            func.count(models.Payment.id),
            func.coalesce(func.sum(models.Payment.amount_due), 0),
        )
        .join(models.Sale, models.Sale.id == models.Payment.sale_id)
        .where(*base)
        .group_by(models.Payment.method)
    ).all()

    cash = db.execute(
        select(
            func.coalesce(func.sum(models.Payment.amount_received), 0),
            func.coalesce(func.sum(models.Payment.change_given), 0),
        )
        .join(models.Sale, models.Sale.id == models.Payment.sale_id)
        .where(*base, models.Payment.method == "CASH")
    ).one()

    products = db.execute(
        select(
            models.SaleItem.product_name,
            func.sum(models.SaleItem.quantity),
            func.sum(models.SaleItem.line_total),
        )
        .join(models.Sale, models.Sale.id == models.SaleItem.sale_id)
        .where(*base)
        .group_by(models.SaleItem.product_name)
        .order_by(func.sum(models.SaleItem.line_total).desc())
    ).all()

    per_day = db.execute(
        select(
            func.date(models.Sale.paid_at),
            func.count(models.Sale.id),
            func.sum(models.Sale.total),
        )
        .where(*base)
        .group_by(func.date(models.Sale.paid_at))
        .order_by(func.date(models.Sale.paid_at))
    ).all()

    return {
        "start": start,
        "end": end,
        "sales_count": count,
        "revenue": revenue,
        "discount": discount,
        "cash_received": cash[0],
        "cash_change_given": cash[1],
        "cash_net": Decimal(cash[0]) - Decimal(cash[1]),
        "by_method": [{"method": m, "count": c, "amount": a} for m, c, a in by_method],
        "products": [{"name": n, "qty": int(qty), "amount": a} for n, qty, a in products],
        "per_day": [{"date": str(d), "count": c, "amount": a} for d, c, a in per_day],
    }
