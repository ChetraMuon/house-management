from decimal import Decimal

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_WEAK_SECRETS = {
    "dev-secret-change-me",
    "change-this-to-a-long-random-string",
    "changeme",
    "change-me",
    "secret",
    "secret-key",
    "your-secret-key",
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    DATABASE_URL: str = "sqlite:///./house_management.db"
    SECRET_KEY: str = ""
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 480
    CORS_ORIGINS: str = "http://localhost:5173"
    APPROVAL_THRESHOLD: Decimal = Decimal("10000.00")
    PRODUCT_IMAGE_DIR: str = "uploads/products"
    # Sign-in and audit rows older than this many days are removed automatically.
    LOG_RETENTION_DAYS: int = 7

    # Basic in-process brute-force protection for POST /auth/login.
    LOGIN_MAX_ATTEMPTS: int = 5
    LOGIN_LOCKOUT_MINUTES: int = 15

    TELEGRAM_BOT_TOKEN: str = ""
    TELEGRAM_CHAT_ID: str = ""
    # Send alerts from a small worker pool so a slow Telegram API never holds
    # a request or a database transaction open.
    TELEGRAM_BACKGROUND_SENDS: bool = True

    # Daily sales report sent to Telegram at the configured local time.
    DAILY_REPORT_ENABLED: bool = True
    DAILY_REPORT_TIME: str = "00:00"
    # Optional separate chat; falls back to TELEGRAM_CHAT_ID.
    DAILY_REPORT_CHAT_ID: str = ""

    # ABA PayWay (QR / ABA Pay). Leave PAYWAY_ENABLED=false to keep manual
    # card/transfer recording only.
    PAYWAY_ENABLED: bool = False
    PAYWAY_MERCHANT_ID: str = ""
    PAYWAY_API_KEY: str = ""
    PAYWAY_BASE_URL: str = "https://checkout-sandbox.payway.com.kh"
    # Public HTTPS URL of POST /api/payments/payway/webhook. Optional: the
    # checkout screen also polls the status API, so local dev works without it.
    PAYWAY_CALLBACK_URL: str = ""
    PAYWAY_QR_LIFETIME_MINUTES: int = 10
    PAYWAY_QR_IMAGE_TEMPLATE: str = "template3_color"
    PAYWAY_CURRENCY: str = "USD"
    # Sandbox-only helper that marks a pending test QR as paid without moving
    # real money. Never available when the production PayWay URL is configured.
    PAYWAY_SIMULATOR_ENABLED: bool = False

    SEED_MANAGER_USERNAME: str = "manager"
    SEED_MANAGER_PASSWORD: str = ""
    SEED_MANAGER_NAME: str = "Store Manager"

    @field_validator("SECRET_KEY")
    @classmethod
    def _validate_secret_key(cls, value: str) -> str:
        secret = value.strip()
        if len(secret) < 32 or secret.lower() in _WEAK_SECRETS:
            raise ValueError(
                "SECRET_KEY must be a random string of at least 32 characters; "
                "generate one with: python -c \"import secrets; print(secrets.token_urlsafe(48))\""
            )
        return secret

    @property
    def cors_list(self) -> list[str]:
        return [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]


settings = Settings()
