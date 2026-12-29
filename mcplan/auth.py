"""Who is using the web app.

At home there is one user, LOCAL: whoever gets past the reverse proxy. On Google Cloud the app sits
behind Identity-Aware Proxy (infra/web.tf), which lets only invited Google accounts through and signs
their identity in a header. With MCPLAN_IAP_AUDIENCE set (/projects/NUMBER/locations/REGION/services/NAME)
every request must carry a valid signature: the plain x-goog-authenticated-user-* headers are never
read, because anyone reaching the app by another way could write them.

With MCPLAN_ACCESS=anonymous there are no accounts: a user is a browser with our cookie (sessions.py). Who
only looks is GUEST and leaves nothing here; the session starts with the first thing to remember
(remembered_user).
"""
from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from functools import lru_cache
from urllib.parse import urlsplit

import jwt
from fastapi import HTTPException, Request

from . import sessions

ACCESS = os.environ.get("MCPLAN_ACCESS", "")          # home, anonymous or iap; empty: iap with an audience, else home
AUDIENCE = os.environ.get("MCPLAN_IAP_AUDIENCE", "")
HEADER = "x-goog-iap-jwt-assertion"
ISSUER = "https://cloud.google.com/iap"
KEYS_URL = "https://www.gstatic.com/iap/verify/public_key-jwk"
LEEWAY_S = 30                 # clock skew Google tells to allow


@dataclass(frozen=True)
class User:
    uid: str                  # stored with the calculations: does not reveal the address
    email: str = ""


LOCAL = User("local")
GUEST = User("")              # anonymous, no session yet: owns nothing, nothing may be saved for it


def mode() -> str:
    return ACCESS or ("iap" if AUDIENCE else "home")


def multi_user() -> bool:
    return mode() != "home"


def anonymous() -> bool:
    return mode() == "anonymous"


def check_config() -> None:
    """Refuse to start on Cloud Run (K_SERVICE) without the audience: everybody would be LOCAL and
    would see every calculation. Anywhere, refuse a mode that is unknown or only half configured."""
    if os.environ.get("K_SERVICE") and not (AUDIENCE and mode() == "iap"):
        raise RuntimeError("MCPLAN_IAP_AUDIENCE is required on Cloud Run, and no other access than iap")
    if mode() not in ("home", "anonymous", "iap"):
        raise RuntimeError(f"unknown MCPLAN_ACCESS: {ACCESS}")
    if mode() == "iap" and not AUDIENCE:
        raise RuntimeError("MCPLAN_ACCESS=iap needs MCPLAN_IAP_AUDIENCE")
    if anonymous():
        if AUDIENCE:
            raise RuntimeError("MCPLAN_IAP_AUDIENCE is set: the access cannot be anonymous")
        # read by uvicorn: the proxies whose X-Forwarded-For is believed. With * anyone could write there an
        # address of their choice and get around the limits
        proxies = os.environ.get("FORWARDED_ALLOW_IPS", "").strip()
        if not proxies or "*" in proxies:
            raise RuntimeError("MCPLAN_ACCESS=anonymous needs FORWARDED_ALLOW_IPS: the address of the reverse proxy, not *")


@lru_cache(maxsize=1)
def _keys() -> jwt.PyJWKClient:
    return jwt.PyJWKClient(KEYS_URL, timeout=10)


def verify(token: str) -> dict:
    """Claims of an IAP token. Raises jwt.PyJWTError when it is not valid for this service."""
    key = _keys().get_signing_key_from_jwt(token).key
    return jwt.decode(token, key, algorithms=["ES256"], audience=AUDIENCE, issuer=ISSUER, leeway=LEEWAY_S,
                      options={"require": ["exp", "iat", "aud", "iss", "sub", "email"]})


def current_user(request: Request) -> User:
    """FastAPI dependency: the user of the request, or 401."""
    if not multi_user():
        return LOCAL
    if anonymous():
        return _browser(request)
    try:
        claims = verify(request.headers.get(HEADER, ""))
    except jwt.PyJWKClientConnectionError:
        raise HTTPException(503, "non riesco a verificare l'accesso: riprova fra poco") from None
    except jwt.PyJWTError:
        raise HTTPException(401, "accesso non valido: ricarica la pagina") from None
    # "sub" identifies the account for good, an address can change hands
    uid = hashlib.sha256(claims["sub"].encode()).hexdigest()[:16]
    return User(uid, claims["email"].lower())


# ---------- without accounts ----------
def client_ip(request: Request) -> str:
    """Address of the browser: uvicorn takes it from the proxies in FORWARDED_ALLOW_IPS."""
    return request.client.host if request.client else ""


def _set_cookie(request: Request, token: str | None) -> None:
    """Leave the cookie to CookieMiddleware: a dependency cannot add it to an answer made by the endpoint."""
    request.scope.setdefault("state", {})["mcplan_cookie"] = sessions.cookie(token)


def _browser(request: Request) -> User:
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        # a page of another site cannot send this header, nor hide where it comes from
        origin = request.headers.get("origin")
        if (request.headers.get("x-requested-with") != "XMLHttpRequest"
                or (origin is not None and urlsplit(origin).netloc != request.headers.get("host"))):
            raise HTTPException(403, "richiesta non valida: ricarica la pagina")
    token = request.cookies.get(sessions.COOKIE, "")
    uid = sessions.find(token)
    if uid is None:
        return GUEST
    if sessions.touch(token):
        _set_cookie(request, token)
    return User(uid)


def remembered_user(request: Request, user: User) -> User:
    """The user something is about to be saved for: a guest gets a session now."""
    if user != GUEST:
        if anonymous() and sessions.touch(token := request.cookies.get(sessions.COOKIE, ""), always=True):
            _set_cookie(request, token)
        return user
    if not sessions.ips.new_session(client_ip(request)):
        raise HTTPException(429, "troppi nuovi utenti dalla tua connessione: riprova domani")
    token, uid = sessions.create()
    _set_cookie(request, token)
    return User(uid)


def forget(request: Request, user: User) -> None:
    sessions.delete_user(user.uid)
    _set_cookie(request, None)


class CookieMiddleware:
    """Adds the cookie left by _set_cookie to whatever the answer is."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        state = scope.setdefault("state", {})

        async def with_cookie(message):
            if message["type"] == "http.response.start" and (value := state.get("mcplan_cookie")):
                message = {**message, "headers": [*message.get("headers", []), (b"set-cookie", value.encode()),
                                                  (b"cache-control", b"no-store")]}
            await send(message)

        await self.app(scope, receive, with_cookie)
