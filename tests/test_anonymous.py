"""Users without an account: a browser is its cookie. Through real HTTP requests to the app."""
import gzip
import json
import os
import time
from datetime import datetime, timedelta

import pytest

from mcplan import auth, jobs, sessions, solar, webapp
from test_sharing import POINT, call as plain_call

PAGE = {"x-requested-with": "XMLHttpRequest", "host": "planner.example", "origin": "https://planner.example"}


@pytest.fixture(autouse=True)
def anonymous(monkeypatch, tmp_path):
    monkeypatch.setattr(jobs, "JOBS", tmp_path / "jobs")
    monkeypatch.setattr(webapp, "USERS", tmp_path / "users")
    monkeypatch.setattr(webapp, "SOLAR", tmp_path / "solar")
    monkeypatch.setattr(webapp, "_finished", {})
    monkeypatch.setattr(webapp.launcher, "start", lambda jid: None)
    monkeypatch.setattr(sessions, "SESSIONS", tmp_path / "sessions")
    monkeypatch.setattr(sessions, "ips", sessions.IpLimits())
    monkeypatch.setattr(auth, "ACCESS", "anonymous")
    for module in (sessions, webapp):
        monkeypatch.setattr(module, "KEEP_DAYS", 365)
    monkeypatch.setattr(webapp, "MIN_FREE_GB", 0)
    monkeypatch.setattr(webapp, "MAX_TOTAL_PER_DAY", 100)
    monkeypatch.setattr(webapp, "MAX_ACTIVE", 10)
    jobs.JOBS.mkdir()


class Browser:
    """Keeps the cookie like a browser. ``ip``: where it connects from."""

    def __init__(self, monkeypatch, ip="203.0.113.1"):
        self.cookie, self.ip, self.set, self.mp = "", ip, "", monkeypatch

    def __call__(self, method, path, body=None, **headers):
        self.mp.setattr(auth, "client_ip", lambda request: self.ip)
        hs = {**PAGE, **headers, **({"cookie": f"{sessions.COOKIE}={self.cookie}"} if self.cookie else {})}
        status, out, got = plain_call(method, path, None, body, {k: v for k, v in hs.items() if v is not None})
        self.set = got.get("set-cookie", "")
        if self.set:
            self.cookie = self.set.split(";")[0].split("=", 1)[1]
        return status, out

    def start(self):
        status, body = self("POST", "/api/jobs", POINT)
        assert status == 200, body
        return body["id"]


@pytest.fixture
def ann(monkeypatch):
    return Browser(monkeypatch)


@pytest.fixture
def bob(monkeypatch):
    return Browser(monkeypatch, "203.0.113.2")


def done(jid):
    jobs.save(jid, status="done")
    (jobs.JOBS / jid / "report.html").write_text("<p>report</p>")
    jobs.compress(jobs.JOBS / jid / "report.html")
    (jobs.JOBS / jid / "log.txt").write_text("riga di log\n")
    return jid


def aged(path, days):
    os.utime(path, (time.time() - days * 86400,) * 2)


# ---------- the session ----------
def test_looking_leaves_nothing(ann):
    for path in ("/", "/privacy", "/api/me", "/api/jobs"):
        assert ann("GET", path)[0] == 200 and not ann.set
    assert ann("GET", "/api/me")[1]["known"] is False
    assert not sessions.SESSIONS.exists() and not webapp.USERS.exists()


def test_the_first_calculation_starts_a_session(ann):
    jid = ann.start()
    assert all(x in ann.set for x in ("__Host-mcplan=", "Secure", "HttpOnly", "SameSite=Lax", "Path=/", f"Max-Age={365 * 86400}"))
    assert "domain" not in ann.set.lower()
    assert [j["id"] for j in ann("GET", "/api/jobs")[1]] == [jid] and ann("GET", "/api/me")[1]["used_today"] == 1
    kept = "".join(p.name + p.read_text() for p in sessions.SESSIONS.iterdir())
    assert len(ann.cookie) >= 43 and ann.cookie not in kept         # not to be made again from the files
    assert "email" not in "".join(p.read_text() for p in webapp.USERS.iterdir())


def test_a_calculation_does_not_exist_for_other_browsers(ann, bob):
    jid = done(ann.start())
    bob.start()
    guest = Browser(ann.mp, "203.0.113.3")
    for who in (bob, guest):
        for method, path, body in (("GET", f"/r/{jid}", None), ("GET", f"/r/{jid}?scarica=1", None), ("GET", f"/api/jobs/{jid}", None),
                                   ("GET", f"/api/jobs/{jid}/params", None), ("DELETE", f"/api/jobs/{jid}", None),
                                   ("PUT", f"/api/jobs/{jid}/shared", {"shared": True})):
            assert who(method, path, body)[0] == 404, (method, path)
        assert jid not in str(who("GET", "/api/jobs")[1])
    assert ann("GET", f"/r/{jid}")[0] == 200


def test_calculations_without_an_owner_belong_to_nobody(ann):
    jobs.folder("old1").mkdir()
    jobs.save("old1", id="old1", status="done", created="2026-12-01T10:00:00")
    assert ann("GET", "/api/jobs/old1")[0] == 404 and ann("GET", "/api/jobs")[1] == []


def test_without_the_cookie_the_history_is_lost(ann):
    jid = done(ann.start())
    ann.cookie = ""
    assert ann("GET", "/api/jobs")[1] == [] and ann("GET", f"/r/{jid}")[0] == 404
    ann.cookie = "x" * 43
    assert ann("GET", f"/r/{jid}")[0] == 404


def test_a_link_opens_once_and_dies_when_revoked(ann, bob):
    jid = done(ann.start())
    link = ann("PUT", f"/api/jobs/{jid}/shared", {"shared": True})[1]["link"]
    assert bob("GET", link[:-1] + "x")[0] == 200 and not bob.set               # wrong key: the page, no session
    assert bob("GET", link)[0] == 303 and bob.set
    assert bob("GET", f"/r/{jid}")[0] == 200 and bob("GET", f"/api/jobs/{jid}")[1]["log"] == []
    assert bob("DELETE", f"/api/jobs/{jid}")[0] == 403
    ann("PUT", f"/api/jobs/{jid}/shared", {"shared": False})
    assert bob("GET", f"/r/{jid}")[0] == 404


def test_a_session_lasts_from_its_last_use(ann):
    jid = done(ann.start())
    path, = sessions.SESSIONS.iterdir()
    ann("GET", "/api/jobs")
    assert not ann.set                                                          # not at every request
    aged(path, 300)
    assert ann("GET", "/api/me")[1]["known"] and ann.set and time.time() - path.stat().st_mtime < 60
    aged(path, 366)
    assert ann("GET", "/api/me")[1]["known"] is False and ann("GET", f"/r/{jid}")[0] == 404


@pytest.mark.parametrize("headers", [
    {"x-requested-with": None}, {"origin": "https://evil.example"}, {"origin": "null"},     # null: a sandboxed report
    {"origin": "https://planner.example.evil.example"},
])
def test_requests_from_other_sites_change_nothing(ann, headers):
    jid = done(ann.start())
    for method, path, body in (("POST", "/api/jobs", POINT), ("DELETE", f"/api/jobs/{jid}", None), ("DELETE", "/api/me", None),
                               ("PUT", "/api/me", {"name": "x"}), ("PUT", f"/api/jobs/{jid}/shared", {"shared": True})):
        assert ann(method, path, body, **headers)[0] == 403
    assert len(ann("GET", "/api/jobs")[1]) == 1


def test_deleting_everything(ann, bob):
    jid, other = ann.start(), done(bob.start())
    assert ann("DELETE", "/api/me")[0] == 409                                   # still in progress
    done(jid)
    ann("PUT", "/api/me", {"name": "Ann"})
    link = ann("PUT", f"/api/jobs/{jid}/shared", {"shared": True})[1]["link"]
    old = ann.cookie
    assert ann("DELETE", "/api/me")[0] == 200 and "Max-Age=0" in ann.set
    assert not jobs.folder(jid).exists() and jobs.folder(other).exists()
    assert len(list(sessions.SESSIONS.iterdir())) == 1 and "Ann" not in "".join(p.read_text() for p in webapp.USERS.iterdir())
    ann.cookie = old
    assert ann("GET", "/api/me")[1]["known"] is False and bob("GET", link)[0] == 200
    assert bob("GET", f"/r/{other}")[0] == 200


# ---------- limits ----------
def test_a_new_cookie_does_not_get_around_the_address(ann, bob, monkeypatch):
    for _ in range(5):
        ann.cookie = ""
        ann.start()
    ann.cookie = ""
    status, body = ann("POST", "/api/jobs", POINT)
    assert status == 429 and "connessione" in body["detail"] and not ann.set
    assert ann("GET", "/")[0] == 200
    bob.start()                                                                 # another address
    assert "203.0.113" not in "".join(p.read_text() for p in jobs.JOBS.parent.rglob("*.json"))


def test_the_daily_limit_of_an_address_and_its_reset(monkeypatch):
    ips = sessions.IpLimits()
    monkeypatch.setattr(sessions, "MAX_IP_HOUR", 100)
    for _ in range(20):
        assert ips.refusal("2001:db8:1:2::1") is None
        ips.count("2001:db8:1:2::1")
    assert "oggi" in ips.refusal("2001:db8:1:2:ffff::9")                        # same /64 network
    assert ips.refusal("2001:db8:1:3::1") is None
    ips.uncount("2001:db8:1:2::1")
    assert ips.refusal("2001:db8:1:2::1") is None
    ips.count("198.51.100.7")
    assert ips.calcs[ips._id("::ffff:198.51.100.7")]
    old = ips.key
    ips.day -= timedelta(days=1)
    assert ips.refusal("2001:db8:1:2::1") is None and ips.key != old and not ips.calcs


def test_an_address_cannot_make_sessions_for_ever(ann, bob, monkeypatch):
    monkeypatch.setattr(sessions, "MAX_IP_SESSIONS", 3)
    link = ann("PUT", f"/api/jobs/{done(ann.start())}/shared", {"shared": True})[1]["link"]
    for i in range(5):
        bob.cookie = ""
        assert bob("GET", link)[0] == (303 if i < 3 else 429)
    assert len(list(sessions.SESSIONS.iterdir())) == 4


def test_the_whole_service_has_limits(ann, bob, monkeypatch):
    ann.start()
    assert "già un calcolo" in ann("POST", "/api/jobs", POINT)[1]["detail"]
    monkeypatch.setattr(webapp, "MAX_ACTIVE", 1)
    assert bob("POST", "/api/jobs", POINT)[0] == 429
    monkeypatch.setattr(webapp, "MAX_ACTIVE", 10)
    monkeypatch.setattr(webapp, "MAX_TOTAL_PER_DAY", 1)
    assert "domani" in bob("POST", "/api/jobs", POINT)[1]["detail"]
    monkeypatch.setattr(webapp, "MAX_TOTAL_PER_DAY", 100)
    monkeypatch.setattr(webapp, "MIN_FREE_GB", 1e9)
    assert bob("POST", "/api/jobs", POINT)[0] == 503 and not bob.set


# ---------- expiry, reports ----------
def test_expired_data_are_deleted(ann, bob):
    old, new = done(ann.start()), done(bob.start())
    jobs.save(old, created=(datetime.now() - timedelta(days=366)).isoformat())
    mine, = [p for p in sessions.SESSIONS.iterdir() if json.loads(p.read_text())["uid"] == jobs.load(old)["owner"]]
    aged(mine, 366)
    for p in webapp.USERS.iterdir():
        aged(p, 366)
    webapp.SOLAR.mkdir()
    for name, days in (("a.json", 366), ("b.json", 10)):
        (webapp.SOLAR / name).write_text("{}")
        aged(webapp.SOLAR / name, days)
    jobs.folder("broken").mkdir()                                               # being created now
    webapp._purge()
    assert {p.name for p in jobs.JOBS.iterdir()} == {new, "broken"}
    assert [p.name for p in webapp.SOLAR.iterdir()] == ["b.json"] and not mine.exists()
    assert {p.name for p in webapp.USERS.iterdir()} == {webapp.SERVICE_DAY, f"{jobs.load(new)['owner']}.json"}


def test_the_solar_folder_is_the_one_of_the_planner(monkeypatch):
    monkeypatch.undo()
    assert webapp.SOLAR == solar.CACHE


def test_old_reports_say_so(ann, bob):
    jid = done(ann.start())
    link = ann("PUT", f"/api/jobs/{jid}/shared", {"shared": True})[1]["link"]
    bob("GET", link)
    assert "Rifai" not in ann("GET", f"/r/{jid}")[1]
    jobs.save(jid, created=(datetime.now() - timedelta(days=61)).isoformat())
    webapp._changed(jid)
    assert f"/?rifai={jid}" in ann("GET", f"/r/{jid}")[1]
    other = bob("GET", f"/r/{jid}")[1]
    assert "conviene rifarlo" in other and "rifai=" not in other and "riusa=" in other
    kept = ann("GET", f"/r/{jid}?scarica=1")[1]
    assert "rifai=" not in kept and "<p>report</p>" in kept


def test_reports_are_compressed_and_the_old_ones_still_open(ann):
    jid = done(ann.start())
    folder = jobs.folder(jid)
    assert not (folder / "report.html").exists() and b"<p>report" in gzip.decompress((folder / "report.html.gz").read_bytes())
    (folder / "report.html.gz").unlink()
    assert ann("GET", f"/r/{jid}")[0] == 404
    (folder / "report.html").write_text("vecchio è")
    assert "vecchio è" in ann("GET", f"/r/{jid}")[1]


# ---------- configuration ----------
def test_the_notice_describes_this_mode(ann, monkeypatch):
    monkeypatch.setattr(webapp, "CONTACT", "Ann <x>")
    monkeypatch.setattr(webapp, "HOSTING", "Un server")
    page = ann("GET", "/privacy")[1]
    assert "365 giorni" in page and "Ann &lt;x&gt;" in page and "Un server" in page and "__" not in page
    assert "account Google" not in page


def test_it_does_not_start_half_configured(monkeypatch):
    monkeypatch.delenv("K_SERVICE", raising=False)
    for value in (None, "*", "10.0.0.1,*"):
        monkeypatch.delenv("FORWARDED_ALLOW_IPS", raising=False)
        if value:
            monkeypatch.setenv("FORWARDED_ALLOW_IPS", value)
        with pytest.raises(RuntimeError, match="FORWARDED_ALLOW_IPS"):
            auth.check_config()
    monkeypatch.setenv("FORWARDED_ALLOW_IPS", "10.0.0.1")
    auth.check_config()
    with pytest.raises(RuntimeError, match="MCPLAN_CONTACT, MCPLAN_HOSTING"):
        webapp._startup()
    monkeypatch.setenv("K_SERVICE", "web")
    with pytest.raises(RuntimeError, match="Cloud Run"):
        auth.check_config()
    monkeypatch.delenv("K_SERVICE")
    for wrong in ("open", "iap"):
        monkeypatch.setattr(auth, "ACCESS", wrong)
        with pytest.raises(RuntimeError, match="MCPLAN_"):
            auth.check_config()


def test_the_address_comes_only_from_the_trusted_proxy():
    import asyncio
    from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware
    seen = []

    async def app(scope, receive, send):
        from starlette.requests import Request
        seen.append(Request(scope).client.host)

    proxy = ProxyHeadersMiddleware(app, "10.0.0.1")
    forged = [(b"x-forwarded-for", b"1.1.1.1, 198.51.100.7")]                   # the first one written by the client
    for peer in ("10.0.0.1", "192.0.2.5"):
        asyncio.run(proxy({"type": "http", "client": (peer, 1), "headers": list(forged), "scheme": "http"}, None, None))
    assert seen == ["198.51.100.7", "192.0.2.5"]
