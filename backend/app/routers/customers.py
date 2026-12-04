import re

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from .. import models, schemas
from ..database import get_db
from ..deps import get_current_user, require_roles


def normalize_customer_phone(value: str | None) -> str | None:
    if value is None:
        return None
    digits = re.sub(r"\D+", "", value.strip())
    if not digits:
        return None
    return digits

router = APIRouter(prefix="/customers", tags=["customers"])
management = require_roles("manager", "admin")


@router.get("", response_model=list[schemas.CustomerOut])
def list_customers(
    phone: str | None = Query(default=None),
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    normalized_phone = normalize_customer_phone(phone)
    if normalized_phone:
        # Cashiers need this exact-match lookup to auto-fill a returning
        # customer on the checkout screen.
        stmt = (
            select(models.Customer)
            .where(models.Customer.phone == normalized_phone)
            .order_by(models.Customer.created_at.desc())
        )
        return db.scalars(stmt).all()

    # Employees must not be able to browse the customer list.
    if user.role == "emp":
        raise HTTPException(403, "Enter a phone number to look up a customer")
    return db.scalars(
        select(models.Customer).order_by(models.Customer.created_at.desc())
    ).all()


@router.get("/{customer_id}/history", response_model=schemas.CustomerHistoryOut)
def customer_history(customer_id: int, db: Session = Depends(get_db), _=Depends(management)):
    customer = db.get(models.Customer, customer_id)
    if customer is None:
        raise HTTPException(404, "Customer not found")
    purchases = db.scalars(
        select(models.Sale)
        .options(selectinload(models.Sale.items))
        .where(models.Sale.customer_id == customer_id)
        .order_by(models.Sale.created_at.desc())
    ).all()
    return {
        "customer": customer,
        "purchases": [
            {
                "id": sale.id,
                "receipt_no": sale.receipt_no,
                "subtotal": sale.subtotal,
                "discount": sale.discount,
                "total": sale.total,
                "created_at": sale.created_at,
                "status": sale.status,
                "items": [
                    {
                        "id": item.id,
                        "product_id": item.product_id,
                        "product_name": item.product_name,
                        "unit_price": item.unit_price,
                        "quantity": item.quantity,
                        "line_total": item.line_total,
                    }
                    for item in sale.items
                ],
            }
            for sale in purchases
        ],
        "total_spent": sum((sale.total for sale in purchases), 0),
    }
