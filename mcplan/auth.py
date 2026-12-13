"""Who is using the web app.

At home there is one user, LOCAL: whoever gets past the reverse proxy. On Google Cloud the app sits
behind Identity-Aware Proxy (infra/web.tf), which lets only invited Google accounts through and signs
their identity in a header. With MCPLAN_IAP_AUDIENCE set (/projects/NUMBER/locations/REGION/services/NAME)
every request must carry a valid signature: the plain x-goog-authenticated-user-* headers are never
read, because anyone reaching the app by another way could write them.
"""
from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from functools import lru_cache

import jwt
from fastapi import HTTPException, Request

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


def multi_user() -> bool:
    return bool(AUDIENCE)


def check_config() -> None:
    """Refuse to start on Cloud Run (K_SERVICE) without the audience: everybody would be LOCAL and
    would see every calculation."""
    if os.environ.get("K_SERVICE") and not AUDIENCE:
        raise RuntimeError("MCPLAN_IAP_AUDIENCE is required on Cloud Run")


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
    try:
        claims = verify(request.headers.get(HEADER, ""))
    except jwt.PyJWKClientConnectionError:
        raise HTTPException(503, "non riesco a verificare l'accesso: riprova fra poco") from None
    except jwt.PyJWTError:
        raise HTTPException(401, "accesso non valido: ricarica la pagina") from None
    # "sub" identifies the account for good, an address can change hands
    uid = hashlib.sha256(claims["sub"].encode()).hexdigest()[:16]
    return User(uid, claims["email"].lower())
