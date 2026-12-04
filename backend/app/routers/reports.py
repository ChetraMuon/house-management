"""Reports.
- emp      : daily + range report of their OWN sales
- admin    : view all reports
- manager  : view / generate all reports (+ CSV export)
"""
import csv
import io
from datetime import date

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from .. import models
from ..database import get_db
from ..deps import get_current_user, require_roles
from ..reporting import bounds, sales_summary

router = APIRouter(prefix="/reports", tags=["reports"])
staff = require_roles("manager", "admin")


def _scope(user: models.User, user_id: int | None) -> int | None:
    """emp is always limited to own data; manager/admin may filter by user."""
    return user.id if user.role == "emp" else user_id


def _csv_safe(value) -> str:
    """Prevent customer/product names from becoming spreadsheet formulas."""
    text = "" if value is None else str(value)
    if text.startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + text
    return text


@router.get("/daily")
def daily(day: date | None = None, user_id: int | None = None,
          db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    day = day or date.today()
    return sales_summary(db, day, day, _scope(user, user_id))


@router.get("/sales")
def sales_range(start: date, end: date, user_id: int | None = None,
                db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    return sales_summary(db, start, end, _scope(user, user_id))


@router.get("/sales.csv")
def sales_csv(start: date, end: date, user_id: int | None = None,
              db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    s, e = bounds(start, end)
    stmt = (
        select(models.Sale)
        .options(selectinload(models.Sale.payment), selectinload(models.Sale.cashier))
        .where(models.Sale.status == "PAID", models.Sale.paid_at >= s, models.Sale.paid_at < e)
        .order_by(models.Sale.paid_at)
    )
    scoped = _scope(user, user_id)
    if scoped:
        stmt = stmt.where(models.Sale.created_by == scoped)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["receipt_no", "paid_at", "cashier", "customer", "subtotal", "discount", "total", "method", "received", "change"])
    for sale in db.scalars(stmt).all():
        p = sale.payment
        w.writerow([_csv_safe(sale.receipt_no), sale.paid_at,
                    _csv_safe(sale.cashier.full_name if sale.cashier else ""),
                    _csv_safe(sale.customer_name or ""),
                    sale.subtotal, sale.discount, sale.total,
                    _csv_safe(p.method if p else ""),
                    p.amount_received if p else "", p.change_given if p else ""])
    buf.seek(0)
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": f'attachment; filename="sales_{start}_{end}.csv"'})


@router.get("/stock")
def stock_report(db: Session = Depends(get_db), _=Depends(staff)):
    products = db.scalars(select(models.Product).where(models.Product.is_active.is_(True))
                          .order_by(models.Product.name)).all()
    rows = [{
        "id": p.id, "sku": p.sku, "name": p.name, "stock_qty": p.stock_qty, "min_stock": p.min_stock,
        "low": p.stock_qty <= p.min_stock, "price": p.price, "cost": p.cost,
        "stock_value": p.cost * p.stock_qty, "retail_value": p.price * p.stock_qty,
    } for p in products]
    return {
        "total_items": len(rows),
        "total_units": sum(r["stock_qty"] for r in rows),
        "total_cost_value": sum(r["stock_value"] for r in rows),
        "total_retail_value": sum(r["retail_value"] for r in rows),
        "low_stock": [r for r in rows if r["low"]],
        "products": rows,
    }
