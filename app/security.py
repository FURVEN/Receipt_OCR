import secrets
from hmac import compare_digest

from fastapi import Form, HTTPException, Request


CSRF_SESSION_KEY = "_csrf_token"


def get_csrf_token(request: Request) -> str:
    token = request.session.get(CSRF_SESSION_KEY)
    if not isinstance(token, str) or len(token) < 32:
        token = secrets.token_urlsafe(32)
        request.session[CSRF_SESSION_KEY] = token
    return token


def require_csrf(request: Request, csrf_token: str = Form("")) -> None:
    if request.headers.get("sec-fetch-site") == "cross-site":
        raise HTTPException(status_code=403, detail="cross-site request rejected")
    expected = request.session.get(CSRF_SESSION_KEY)
    if not isinstance(expected, str) or not csrf_token or not compare_digest(expected, csrf_token):
        raise HTTPException(status_code=403, detail="invalid CSRF token")
