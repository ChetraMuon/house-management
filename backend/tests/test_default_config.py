import pytest
from pydantic import ValidationError

from app.config import Settings
from app.security import create_access_token, decode_token


def test_default_database_is_sqlite_for_local_dev():
    settings = Settings(_env_file=None, SECRET_KEY="x" * 40)
    assert settings.DATABASE_URL.startswith("sqlite")


def test_secret_key_must_be_long_and_random():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, SECRET_KEY="")
    with pytest.raises(ValidationError):
        Settings(_env_file=None, SECRET_KEY="short")
    with pytest.raises(ValidationError):
        Settings(_env_file=None, SECRET_KEY="change-this-to-a-long-random-string")
    with pytest.raises(ValidationError):
        Settings(_env_file=None, SECRET_KEY="x" * 31)


def test_token_records_version():
    token = create_access_token(7, "emp", token_version=3)
    payload = decode_token(token)
    assert payload["ver"] == 3
