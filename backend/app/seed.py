"""Create the first manager account:  python -m app.seed"""
from sqlalchemy import func, select

from . import models
from .config import settings
from .database import SessionLocal
from .security import hash_password, verify_password

_DEFAULT_MANAGER_PASSWORDS = {"changeme123!", "changeme", "change-me", "password", "admin123"}


def ensure_seed_manager(db):
    username = settings.SEED_MANAGER_USERNAME.strip().lower()
    exists = db.scalar(select(models.User).where(func.lower(models.User.username) == username))
    if exists:
        # Detect an account still using the published default password and
        # force a change on the next sign-in. Custom passwords are left alone.
        if (
            not exists.must_change_password
            and settings.SEED_MANAGER_PASSWORD
            and settings.SEED_MANAGER_PASSWORD.strip().lower() in _DEFAULT_MANAGER_PASSWORDS
            and verify_password(settings.SEED_MANAGER_PASSWORD, exists.password_hash)
        ):
            exists.must_change_password = True
            db.commit()
        return False

    if not settings.SEED_MANAGER_PASSWORD.strip():
        raise RuntimeError(
            "SEED_MANAGER_PASSWORD is empty, so the first manager cannot be created. "
            "Set a strong password in backend/.env and restart."
        )

    db.add(models.User(
        username=username,
        password_hash=hash_password(settings.SEED_MANAGER_PASSWORD),
        full_name=settings.SEED_MANAGER_NAME,
        role="manager",
        must_change_password=True,
    ))
    db.commit()
    return True


def main():
    with SessionLocal() as db:
        created = ensure_seed_manager(db)
        if created:
            print(f"Manager '{settings.SEED_MANAGER_USERNAME}' created. Change the password after first login!")
        else:
            print(f"User '{settings.SEED_MANAGER_USERNAME}' already exists - nothing to do.")


if __name__ == "__main__":
    main()
