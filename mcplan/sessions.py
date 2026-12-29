"""Browsers that use the web app without an account (MCPLAN_ACCESS=anonymous).

A browser is known by a random secret in a cookie. Here there is one file per secret, named after its
SHA-256: whoever reads the files cannot make the cookie again. The file says which user the browser is;
the user is a separate identifier, so that one day more browsers can share it. Its modification time is the
last use: KEEP_DAYS after that the session is gone.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import threading
import time
from datetime import date
from pathlib import Path

from . import jobs
from .files import replacing

SESSIONS = jobs.OUT / "sessions"
COOKIE = "__Host-mcplan"        # the prefix: browsers take it only over HTTPS, from this host, for every path
KEEP_DAYS = int(os.environ.get("MCPLAN_KEEP_DAYS", 0))
TOUCH_EVERY_S = 86400
# one address, or one /64 network with IPv6: calculations in an hour and in a day, new sessions in a day.
# Generous: a school or a mobile operator puts many people behind one address
MAX_IP_HOUR = int(os.environ.get("MCPLAN_MAX_IP_HOUR", 5))
MAX_IP_DAY = int(os.environ.get("MCPLAN_MAX_IP_DAY", 20))
MAX_IP_SESSIONS = int(os.environ.get("MCPLAN_MAX_IP_SESSIONS", 30))


def _path(token: str) -> Path:
    return SESSIONS / f"{hashlib.sha256(token.encode()).hexdigest()}.json"


def _age_s(p: Path) -> float:
    return time.time() - p.stat().st_mtime


def _uid(p: Path) -> str | None:
    """User of a session file, None when it is unreadable or expired."""
    try:
        if _age_s(p) >= KEEP_DAYS * 86400:
            return None
        uid = json.loads(p.read_text())["uid"]
        return uid if isinstance(uid, str) and uid else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def find(token: str) -> str | None:
    return _uid(_path(token)) if token else None


def create() -> tuple[str, str]:
    """(secret for the cookie, identifier of the new user)."""
    token, uid = secrets.token_urlsafe(32), secrets.token_hex(8)
    with replacing(_path(token)) as tmp:
        tmp.write_text(json.dumps({"uid": uid}))
    return token, uid


def touch(token: str, always: bool = False) -> bool:
    """Mark the session as used. True when it did, and the cookie has to be sent again to last as long."""
    p = _path(token)
    try:
        if not always and _age_s(p) < TOUCH_EVERY_S:
            return False
        os.utime(p)
        return True
    except OSError:
        return False


def delete_user(uid: str) -> None:
    for p in SESSIONS.glob("*.json"):
        if _uid(p) == uid:
            p.unlink(missing_ok=True)


def purge() -> set[str]:
    """Delete the expired sessions and return the users that still have one."""
    alive = set()
    for p in SESSIONS.glob("*"):
        uid = _uid(p) if p.suffix == ".json" else None
        if uid:
            alive.add(uid)
            continue
        try:
            if _age_s(p) >= 86400:           # not a file being written now
                p.unlink()
        except OSError:
            pass
    return alive


def cookie(token: str | None) -> str:
    """Set-Cookie value. None deletes it. Lax and not Strict: a sharing link opened from a chat must find
    the user it belongs to."""
    age = KEEP_DAYS * 86400 if token else 0
    return f"{COOKIE}={token or ''}; Max-Age={age}; Path=/; Secure; HttpOnly; SameSite=Lax"


class IpLimits:
    """What each address did today. In memory only and under a key that changes every day: no file ever holds an
    address, and a restart forgets them (the limit of the whole service is kept in a file)."""

    def __init__(self):
        self.lock = threading.Lock()
        self.day, self.key = None, b""
        self.calcs: dict[bytes, list[float]] = {}
        self.sessions: dict[bytes, int] = {}

    def _id(self, ip: str) -> bytes:
        today = date.today()
        if self.day != today:
            self.day, self.key = today, secrets.token_bytes(32)
            self.calcs, self.sessions = {}, {}
        try:
            a = ipaddress.ip_address(ip)
            if a.version == 6:
                a = a.ipv4_mapped or ipaddress.ip_network((int(a), 64), strict=False).network_address
            ip = str(a)
        except ValueError:
            pass                                    # not an address: counted as it is
        return hmac.digest(self.key, ip.encode(), "sha256")

    def refusal(self, ip: str) -> str | None:
        """Why no calculation can start from this address now."""
        with self.lock:
            done = self.calcs.get(self._id(ip), [])
            if len(done) >= MAX_IP_DAY:
                return "dalla tua connessione sono partiti troppi calcoli oggi: riprova domani"
            if sum(time.time() - t < 3600 for t in done) >= MAX_IP_HOUR:
                return "dalla tua connessione sono partiti troppi calcoli nell'ultima ora: riprova più tardi"
        return None

    def count(self, ip: str) -> None:
        with self.lock:
            self.calcs.setdefault(self._id(ip), []).append(time.time())

    def uncount(self, ip: str) -> None:
        with self.lock:
            done = self.calcs.get(self._id(ip))
            if done:
                done.pop()

    def new_session(self, ip: str) -> bool:
        """Count a new session, False when the address made too many."""
        with self.lock:
            k = self._id(ip)
            if self.sessions.get(k, 0) >= MAX_IP_SESSIONS:
                return False
            self.sessions[k] = self.sessions.get(k, 0) + 1
            return True


ips = IpLimits()
