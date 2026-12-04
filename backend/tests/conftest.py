import os

# app.config refuses to start without a strong secret. Make the suite
# self-contained so it also works in CI where backend/.env is absent.
os.environ.setdefault("SECRET_KEY", "test-only-secret-key-that-is-long-enough-1234567890")

import pytest  # noqa: E402

from app.config import settings  # noqa: E402


@pytest.fixture(autouse=True)
def _disable_real_telegram():
    """Never send real Telegram messages while running the test suite.

    Tests that exercise the Telegram client patch these values back to fake
    credentials inside the test body. The scheduled daily report is disabled
    too so its background thread cannot interfere with test database sessions.
    """
    original_token = settings.TELEGRAM_BOT_TOKEN
    original_chat = settings.TELEGRAM_CHAT_ID
    original_daily = settings.DAILY_REPORT_ENABLED
    original_background = settings.TELEGRAM_BACKGROUND_SENDS
    settings.TELEGRAM_BOT_TOKEN = ""
    settings.TELEGRAM_CHAT_ID = ""
    settings.DAILY_REPORT_ENABLED = False
    settings.TELEGRAM_BACKGROUND_SENDS = False
    try:
        yield
    finally:
        settings.TELEGRAM_BOT_TOKEN = original_token
        settings.TELEGRAM_CHAT_ID = original_chat
        settings.DAILY_REPORT_ENABLED = original_daily
        settings.TELEGRAM_BACKGROUND_SENDS = original_background
