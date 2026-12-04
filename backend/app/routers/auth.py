import threading
import time

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import models, schemas
from ..config import settings
from ..database import get_db
from ..deps import audit, client_info, get_current_user
from ..security import create_access_token, hash_password, verify_password

router = APIRouter(prefix="/auth", tags=["auth"])

# In-process login throttle. One uvicorn worker is the documented deployment;
# a multi-worker setup should move this to Redis.
_attempts: dict[str, list[float]] = {}
_attempts_lock = threading.Lock()


def _attempt_key(ip: str | None, username: str) -> str:
    return f"{ip or '-'}:{username}"


def _check_login_allowed(key: str) -> None:
    if settings.LOGIN_MAX_ATTEMPTS <= 0:
        return
    now = time.monotonic()
    window = max(1, settings.LOGIN_LOCKOUT_MINUTES) * 60
    with _attempts_lock:
        recent = [stamp for stamp in _attempts.get(key, []) if now - stamp < window]
        if recent:
            _attempts[key] = recent
        else:
            _attempts.pop(key, None)
        if len(recent) >= settings.LOGIN_MAX_ATTEMPTS:
            retry_after = max(1, int(window - (now - recent[0])) + 1)
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS,
                "Too many failed sign-in attempts. Please wait and try again.",
                headers={"Retry-After": str(retry_after)},
            )


def _record_login_failure(key: str) -> None:
    now = time.monotonic()
    with _attempts_lock:
        _attempts.setdefault(key, []).append(now)


def _clear_login_failures(key: str) -> None:
    with _attempts_lock:
        _attempts.pop(key, None)


@router.post("/login", response_model=schemas.TokenOut)
def login(data: schemas.LoginIn, request: Request, db: Session = Depends(get_db)):
    ip, ua = client_info(request)
    username = data.username.strip().lower()
    attempt_key = _attempt_key(ip, username)
    _check_login_allowed(attempt_key)

    user = db.scalar(select(models.User).where(func.lower(models.User.username) == username))

    if user is None or not user.is_active or not verify_password(data.password, user.password_hash):
        _record_login_failure(attempt_key)
        db.add(models.LoginLog(
            user_id=user.id if user else None, username=username[:50],
            event="LOGIN_FAILED", ip_address=ip, user_agent=ua,
        ))
        db.commit()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid username or password")

    _clear_login_failures(attempt_key)
    db.add(models.LoginLog(user_id=user.id, username=user.username, event="LOGIN", ip_address=ip, user_agent=ua))
    db.commit()
    return schemas.TokenOut(
        access_token=create_access_token(user.id, user.role, user.token_version),
        user=user,
    )


@router.post("/logout", status_code=204)
def logout(request: Request, user: models.User = Depends(get_current_user), db: Session = Depends(get_db)):
    ip, ua = client_info(request)
    db.add(models.LoginLog(user_id=user.id, username=user.username, event="LOGOUT", ip_address=ip, user_agent=ua))
    db.commit()


@router.get("/me", response_model=schemas.UserOut)
def me(user: models.User = Depends(get_current_user)):
    return user


@router.post("/change-password", status_code=204)
def change_password(
    data: schemas.PasswordChange,
    request: Request,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if not verify_password(data.old_password, user.password_hash):
        raise HTTPException(400, "Old password is incorrect")
    if verify_password(data.new_password, user.password_hash):
        raise HTTPException(400, "The new password must be different from the current password")
    user.password_hash = hash_password(data.new_password)
    user.token_version = int(user.token_version or 0) + 1
    user.must_change_password = False
    audit(db, user.id, "PASSWORD_CHANGED", "user", user.id,
          request=request, username=user.username)
    db.commit()
