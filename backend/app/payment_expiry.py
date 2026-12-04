"""Background expiry for abandoned PayWay QRs.

A pending QR reserves stock. If the cashier closes the checkout screen without
cancelling, nothing else would release that stock, so this loop periodically
asks PayWay for the authoritative status and expires genuinely stale payments.
"""
import asyncio
import logging
from datetime import datetime

from sqlalchemy import select

from . import database, models, payway
from .routers.sales import PAYWAY_EXPIRY_GRACE, _sync_payway_payment

logger = logging.getLogger("house.payway_expiry")
CHECK_INTERVAL_SECONDS = 60
BATCH_SIZE = 100


def expire_stale_payway_payments(now: datetime | None = None) -> int:
    """Resolve pending payments whose QR lifetime + grace has passed.

    Returns the number of payments that are no longer pending. A gateway
    failure leaves the row untouched; the next loop retries it rather than
    releasing stock while the QR might still be payable.
    """
    now = now or datetime.now()
    cutoff = now - PAYWAY_EXPIRY_GRACE

    with database.SessionLocal() as db:
        payment_ids = list(db.scalars(
            select(models.Payment.id)
            .where(
                models.Payment.provider == "PAYWAY",
                models.Payment.status == "PENDING",
                models.Payment.expires_at.is_not(None),
                models.Payment.expires_at < cutoff,
            )
            .order_by(models.Payment.expires_at)
            .limit(BATCH_SIZE)
        ).all())

    resolved = 0
    for payment_id in payment_ids:
        with database.SessionLocal() as db:
            payment = db.get(models.Payment, payment_id)
            if payment is None or payment.status != "PENDING":
                continue
            sale = db.get(models.Sale, payment.sale_id)
            user = db.get(models.User, payment.received_by)
            if sale is None or user is None:
                continue
            try:
                state = _sync_payway_payment(db, sale, payment, user, force=True)
            except payway.PaywayError:
                db.rollback()
                logger.warning(
                    "Could not resolve expired PayWay payment %s; will retry",
                    payment.provider_txn_id,
                )
                continue
            if state != "PENDING":
                resolved += 1
    return resolved


async def payment_expiry_loop() -> None:
    while True:
        try:
            await asyncio.to_thread(expire_stale_payway_payments)
        except asyncio.CancelledError:
            raise
        except Exception:  # never let one bad row stop the scheduler
            logger.exception("PayWay expiry sweep failed")
        await asyncio.sleep(CHECK_INTERVAL_SECONDS)
