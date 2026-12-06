"""Simple username/password login with JWT tokens. Two roles: admin (full access) and demo (chat + view evals)."""
import hmac
import time
from collections import defaultdict
from datetime import date

import jwt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .config import get_settings

bearer = HTTPBearer(auto_error=False)
_daily_counts: dict[tuple[str, date], int] = defaultdict(int)


def _same(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())


def login(username: str, password: str) -> dict:
    s = get_settings()
    role = None
    if _same(username, s.admin_username) and _same(password, s.admin_password):
        role = "admin"
    elif s.demo_password and _same(username, s.demo_username) and _same(password, s.demo_password):
        role = "demo"
    if role is None:
        raise HTTPException(401, "Wrong username or password")
    token = jwt.encode(
        {"sub": username, "role": role, "exp": int(time.time()) + 12 * 3600}, s.jwt_secret, algorithm="HS256"
    )
    return {"token": token, "username": username, "role": role}


def current_user(creds: HTTPAuthorizationCredentials | None = Depends(bearer)) -> dict:
    if creds is None:
        raise HTTPException(401, "Please log in")
    try:
        data = jwt.decode(creds.credentials, get_settings().jwt_secret, algorithms=["HS256"])
    except jwt.PyJWTError:
        raise HTTPException(401, "Session expired, please log in again")
    return {"username": data["sub"], "role": data["role"]}


def admin_only(user: dict = Depends(current_user)) -> dict:
    if user["role"] != "admin":
        raise HTTPException(403, "Admin only")
    return user


def check_demo_limit(user: dict) -> None:
    if user["role"] != "demo":
        return
    key = (user["username"], date.today())
    if _daily_counts[key] >= get_settings().demo_daily_limit:
        raise HTTPException(429, "Daily demo limit reached. Please try again tomorrow.")
    _daily_counts[key] += 1
