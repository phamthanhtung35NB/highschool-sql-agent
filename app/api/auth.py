"""Login and signed tokens. The caller's identity always comes from the token."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated

import bcrypt
import jwt
import psycopg
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.config import ROLES, Role, Settings, get_settings

_ALGORITHM = "HS256"
_bearer = HTTPBearer(
    auto_error=False,
    scheme_name="JWT",
    description="Token nhận từ `POST /auth/login` (chỉ dán token, không cần chữ `Bearer`).",
)

# Same cost as a real check, so a wrong username takes as long as a wrong password.
_DUMMY_HASH = bcrypt.hashpw(b"not-a-real-password", bcrypt.gensalt()).decode()

@dataclass(frozen=True)
class CurrentUser:
    user_id: int
    role: Role
    username: str

def _secret(settings: Settings) -> str:
    if settings.jwt_secret is None or not settings.jwt_secret.get_secret_value():
        raise RuntimeError("JWT_SECRET is not set")
    return settings.jwt_secret.get_secret_value()

def authenticate(username: str, password: str, settings: Settings) -> CurrentUser | None:
    """Check a password with the auth_reader login, which can read nothing but users."""
    if settings.auth_reader_password is None:
        raise RuntimeError("AUTH_READER_PASSWORD is not set")
    conninfo = settings.conninfo("auth_reader", settings.auth_reader_password.get_secret_value())
    with psycopg.connect(conninfo) as conn:
        row = conn.execute(
            "SELECT id, password_hash, role, is_active FROM users WHERE username = %s",
            (username.strip().lower(),),
        ).fetchone()
    stored = row[1] if row else _DUMMY_HASH
    valid = bcrypt.checkpw(password.encode(), stored.encode())
    if row is None or not valid or not row[3] or row[2] not in ROLES:
        return None
    return CurrentUser(user_id=row[0], role=row[2], username=username.strip().lower())

def create_token(user: CurrentUser, settings: Settings) -> str:
    now = datetime.now(UTC)
    claims = {
        "sub": str(user.user_id),
        "role": user.role,
        "username": user.username,
        "iat": now,
        "exp": now + timedelta(minutes=settings.jwt_expire_minutes),
    }
    return jwt.encode(claims, _secret(settings), algorithm=_ALGORITHM)

def current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> CurrentUser:
    unauthorized = HTTPException(
        status.HTTP_401_UNAUTHORIZED,
        detail="Phiên đăng nhập không hợp lệ hoặc đã hết hạn.",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if credentials is None:
        raise unauthorized
    try:
        claims = jwt.decode(credentials.credentials, _secret(settings), algorithms=[_ALGORITHM])
        user = CurrentUser(int(claims["sub"]), claims["role"], claims["username"])
    except (jwt.PyJWTError, KeyError, ValueError) as exc:
        raise unauthorized from exc
    if user.role not in ROLES:
        raise unauthorized
    return user

User = Annotated[CurrentUser, Depends(current_user)]
