from sqlalchemy import create_engine, event, inspect, select, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from .config import settings

_is_sqlite = settings.DATABASE_URL.startswith("sqlite")
connect_args = {"check_same_thread": False} if _is_sqlite else {}
engine = create_engine(
    settings.DATABASE_URL,
    pool_pre_ping=not _is_sqlite,
    pool_recycle=3600,
    connect_args=connect_args,
)

if _is_sqlite:
    @event.listens_for(engine, "connect")
    def _set_sqlite_pragmas(dbapi_connection, _connection_record):
        """Make SQLite enforce foreign keys and survive short write contention."""
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA busy_timeout=5000")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA synchronous=NORMAL")
        finally:
            cursor.close()
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def _migrate_schema() -> None:
    from . import models  # noqa: F401

    inspector = inspect(engine)
    tables = set(inspector.get_table_names())

    with engine.begin() as conn:
        if "sales" in tables:
            sales_columns = {column["name"] for column in inspector.get_columns("sales")}
            if "customer_id" not in sales_columns:
                conn.execute(text("ALTER TABLE sales ADD COLUMN customer_id INTEGER NULL"))
            if "customer_name" not in sales_columns:
                conn.execute(text("ALTER TABLE sales ADD COLUMN customer_name VARCHAR(120) NULL"))

        if "products" in tables:
            product_columns = {column["name"] for column in inspector.get_columns("products")}
            if "image_url" not in product_columns:
                conn.execute(text("ALTER TABLE products ADD COLUMN image_url VARCHAR(255) NULL"))

        if "payments" in tables:
            payment_columns = {column["name"] for column in inspector.get_columns("payments")}
            additions = {
                "provider": "VARCHAR(30) NULL",
                "provider_txn_id": "VARCHAR(40) NULL",
                "provider_ref": "VARCHAR(60) NULL",
                "provider_qr": "TEXT NULL",
                "status": "VARCHAR(20) NOT NULL DEFAULT 'SUCCEEDED'",
                "stock_reserved": "BOOLEAN NOT NULL DEFAULT 0",
                "expires_at": "DATETIME NULL",
                "raw_response": "TEXT NULL",
            }
            for name, ddl in additions.items():
                if name not in payment_columns:
                    conn.execute(text(f"ALTER TABLE payments ADD COLUMN {name} {ddl}"))

        if "audit_logs" in tables:
            audit_columns = {column["name"] for column in inspector.get_columns("audit_logs")}
            if "username" not in audit_columns:
                conn.execute(text("ALTER TABLE audit_logs ADD COLUMN username VARCHAR(50) NULL"))
            if "ip_address" not in audit_columns:
                conn.execute(text("ALTER TABLE audit_logs ADD COLUMN ip_address VARCHAR(45) NULL"))
            if "users" in tables:
                # Backfill the username for entries written before this column existed.
                conn.execute(text(
                    "UPDATE audit_logs SET username = "
                    "(SELECT users.username FROM users WHERE users.id = audit_logs.actor_id) "
                    "WHERE username IS NULL AND actor_id IS NOT NULL"
                ))

        if "users" in tables:
            user_columns = {column["name"] for column in inspector.get_columns("users")}
            if "token_version" not in user_columns:
                conn.execute(text("ALTER TABLE users ADD COLUMN token_version INTEGER NOT NULL DEFAULT 0"))
            if "must_change_password" not in user_columns:
                conn.execute(text("ALTER TABLE users ADD COLUMN must_change_password BOOLEAN NOT NULL DEFAULT 0"))

    if not settings.DATABASE_URL.startswith("sqlite"):
        return

    # create_all() only adds indexes to fresh databases. Keep existing SQLite
    # installs in step with the model indexes without duplicating them.
    index_columns = {
        "sales": ("created_by", "created_at", "paid_at", "status"),
        "sale_items": ("sale_id", "product_id"),
        "payments": ("provider_txn_id", "status", "expires_at"),
        "approvals": ("status", "requested_at"),
        "stock_movements": ("product_id", "sale_id", "created_at"),
        "login_logs": ("event", "created_at"),
        "audit_logs": ("created_at",),
    }
    with engine.begin() as conn:
        for table, columns in index_columns.items():
            if table not in tables:
                continue
            for column in columns:
                conn.execute(text(
                    f'CREATE INDEX IF NOT EXISTS "ix_{table}_{column}" '
                    f'ON "{table}" ("{column}")'
                ))

    with SessionLocal() as db:
        legacy_sales = db.scalars(
            select(models.Sale).where(models.Sale.customer_id.is_(None), models.Sale.customer_name.is_not(None))
        ).all()
        for sale in legacy_sales:
            name = (sale.customer_name or "").strip()
            if not name:
                continue
            customer = db.scalar(select(models.Customer).where(models.Customer.full_name == name))
            if customer is None:
                customer = models.Customer(phone=f"legacy-{sale.id:06d}", full_name=name)
                db.add(customer)
                db.flush()
            sale.customer_id = customer.id
        db.commit()


def init_db() -> None:
    from . import models  # noqa: F401

    Base.metadata.create_all(bind=engine)
    _migrate_schema()


def _migrate_sqlite_schema() -> None:
    """Backwards-compatible alias (older tests and scripts call this name)."""
    _migrate_schema()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
