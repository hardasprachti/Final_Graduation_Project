"""One shared password, a signed cookie, and a bearer token for the scheduled run."""

import hmac
import time

from fastapi import APIRouter, HTTPException, Request, Response
from itsdangerous import BadSignature, TimestampSigner
from pydantic import BaseModel, Field

from backend.settings import get_settings

router = APIRouter()
COOKIE = "session"
SESSION_SECONDS = 12 * 3600
MAX_FAILURES = 5
WINDOW_SECONDS = 15 * 60


class Login(BaseModel):
    password: str = Field(max_length=200)


def _signer() -> TimestampSigner:
    secret = get_settings().session_secret.get_secret_value()
    if not secret or not get_settings().app_password.get_secret_value():
        raise HTTPException(503, "login is not configured")
    return TimestampSigner(secret)


def _same(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())


def _visitor(request: Request) -> str:
    """Who to count wrong passwords against. Behind a proxy, only the address it appended is trusted."""
    forwarded = ",".join(request.headers.getlist("x-forwarded-for"))
    if get_settings().trust_proxy and forwarded:
        return forwarded.rsplit(",", 1)[-1].strip()
    return request.client.host if request.client else "unknown"


@router.post("/auth/login")
def login(body: Login, request: Request, response: Response):
    signer = _signer()
    client = _visitor(request)
    now = time.monotonic()
    failures = [t for t in request.app.state.failures.get(client, []) if now - t < WINDOW_SECONDS]
    if len(failures) >= MAX_FAILURES:
        raise HTTPException(429, "too many attempts; try again later")
    if not _same(body.password, get_settings().app_password.get_secret_value()):
        request.app.state.failures[client] = [*failures, now]
        raise HTTPException(401, "wrong password")
    request.app.state.failures.pop(client, None)
    response.set_cookie(
        COOKIE,
        signer.sign("user").decode(),
        max_age=SESSION_SECONDS,
        httponly=True,
        samesite="strict",
        secure=request.url.scheme == "https",
    )
    return {"ok": True}


def require_user(request: Request) -> None:
    try:
        _signer().unsign(request.cookies.get(COOKIE, ""), max_age=SESSION_SECONDS)
    except BadSignature:
        raise HTTPException(401, "sign in first") from None


def require_user_or_cron(request: Request) -> None:
    token = get_settings().cron_token.get_secret_value()
    header = request.headers.get("authorization", "")
    if token and _same(header, f"Bearer {token}"):
        return
    require_user(request)
