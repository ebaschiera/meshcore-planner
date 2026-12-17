"""Users, private and shared calculations, limits: through real HTTP requests to the app, with tokens
signed like IAP does."""
import asyncio
import hashlib
import json
import time
from datetime import datetime, timedelta

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec

from mcplan import auth, jobs, webapp

AUD = "/projects/1/locations/europe-west1/services/mcplan-web"
KEY, OTHER_KEY = ec.generate_private_key(ec.SECP256R1()), ec.generate_private_key(ec.SECP256R1())
POINT = {"name": "Arrivo", "lat": 46.0, "lon": 12.0}


def token(who, key=KEY, kid="k1", alg="ES256", **claims):
    now = int(time.time())
    body = {"iss": auth.ISSUER, "aud": AUD, "iat": now, "exp": now + 600,
            "sub": f"accounts.google.com:{who}", "email": f"{who}@example.com", **claims}
    return jwt.encode({k: v for k, v in body.items() if v is not None}, key, algorithm=alg, headers={"kid": kid})


def call(method, path, who=None, body=None, headers=None):
    """(status, parsed body or text, headers) of one request. ``who``: signed in as that user."""
    hs = {"content-type": "application/json", **({auth.HEADER: token(who)} if who else {}), **(headers or {})}
    sent = []

    async def receive():
        return {"type": "http.request", "body": json.dumps(body).encode() if body is not None else b""}

    async def send(m):
        sent.append(m)

    path, _, query = path.partition("?")
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method, "path": path,
             "raw_path": path.encode(), "root_path": "", "scheme": "http", "query_string": query.encode(),
             "headers": [(k.encode(), v.encode()) for k, v in hs.items()],
             "client": ("127.0.0.1", 1), "server": ("test", 80)}
    asyncio.run(webapp.app(scope, receive, send))
    text = b"".join(m.get("body", b"") for m in sent[1:]).decode()
    out = {k.decode(): v.decode() for k, v in sent[0]["headers"]}
    return sent[0]["status"], json.loads(text) if "json" in out.get("content-type", "") else text, out


@pytest.fixture(autouse=True)
def storage(monkeypatch, tmp_path):
    monkeypatch.setattr(jobs, "JOBS", tmp_path / "jobs")
    monkeypatch.setattr(webapp, "USERS", tmp_path / "users")
    monkeypatch.setattr(webapp, "_finished", {})
    monkeypatch.setattr(webapp.launcher, "start", lambda jid: None)


@pytest.fixture
def cloud(monkeypatch):
    """The app behind IAP: Google's key list is replaced by one with KEY."""
    client = jwt.PyJWKClient(auth.KEYS_URL)
    jwk = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(KEY.public_key()))
    monkeypatch.setattr(client, "fetch_data", lambda: {"keys": [{**jwk, "kid": "k1", "use": "sig", "alg": "ES256"}]})
    monkeypatch.setattr(auth, "AUDIENCE", AUD)
    monkeypatch.setattr(auth, "_keys", lambda: client)


def start(who):
    status, body, _ = call("POST", "/api/jobs", who, POINT)
    assert status == 200, body
    return body["id"]


def uid(who):
    return hashlib.sha256(f"accounts.google.com:{who}".encode()).hexdigest()[:16]


def share(jid, who="ann"):
    """Share as its owner: the key of the link."""
    status, body, _ = call("PUT", f"/api/jobs/{jid}/shared", who, {"shared": True})
    assert status == 200 and body["shared"] is True, body
    assert body["link"] == f"/?calcolo={jid}&chiave={body['link'].split('chiave=')[1]}"
    return body["link"].split("chiave=")[1]


def open_link(jid, key, who):
    return call("POST", f"/api/jobs/{jid}/open", who, {"key": key})


def finish(jid, status="done"):
    jobs.save(jid, status=status)
    (jobs.JOBS / jid / "report.html").write_text("<p>report</p>")
    (jobs.JOBS / jid / "log.txt").write_text("riga di log\n")


def test_every_route_needs_a_valid_user(cloud):
    for r in webapp.app.routes:
        for method in r.methods - {"HEAD"}:
            path = r.path.replace("{jid}", "abc")
            assert call(method, path)[0] == 401, (method, path)
    assert {"/", "/api/repeaters", "/r/{jid}"} <= {r.path for r in webapp.app.routes}


@pytest.mark.parametrize("bad", [
    lambda: "", lambda: "not-a-token",
    lambda: token("eve", key=OTHER_KEY),                                   # right key id, wrong signature
    lambda: token("eve", kid="unknown"),
    lambda: token("eve", aud="/projects/1/locations/europe-west1/services/other"),
    lambda: token("eve", iss="https://example.com"),
    lambda: token("eve", exp=int(time.time()) - 120),
    lambda: token("eve", email=None),
    lambda: token("eve", key="k" * 32, alg="HS256"),                       # algorithm chosen by the caller
])
def test_forged_or_expired_tokens_are_refused(cloud, bad):
    assert call("GET", "/api/jobs", headers={auth.HEADER: bad()})[0] == 401


def test_unsigned_identity_headers_are_ignored(cloud):
    plain = {"x-goog-authenticated-user-email": "accounts.google.com:ann@example.com"}
    assert call("GET", "/api/jobs", headers=plain)[0] == 401


def test_cloud_run_without_the_audience_does_not_start(monkeypatch):
    monkeypatch.setenv("K_SERVICE", "mcplan-web")
    with pytest.raises(RuntimeError, match="MCPLAN_IAP_AUDIENCE"):
        auth.check_config()


def test_a_private_calculation_does_not_exist_for_the_others(cloud):
    jid = start("ann")
    finish(jid)
    assert [j["id"] for j in call("GET", "/api/jobs", "ann")[1]] == [jid]
    assert call("GET", "/api/jobs", "bob")[1] == []
    for method, path, body in (("GET", f"/api/jobs/{jid}", None), ("GET", f"/api/jobs/{jid}/params", None),
                               ("GET", f"/r/{jid}", None), ("DELETE", f"/api/jobs/{jid}", None),
                               ("PUT", f"/api/jobs/{jid}/shared", {"shared": True}),
                               ("POST", f"/api/jobs/{jid}/open", {"key": "x" * 22})):
        mine = call(method, path, "bob", body)
        missing = call(method, path.replace(jid, "0000000000"), "bob", body)
        assert mine[0] == 404 and mine[:2] == missing[:2], path            # same answer as a wrong id
    assert call("GET", f"/r/{jid}", "ann")[0] == 200


def test_sharing_lets_others_read_but_not_change(cloud):
    jid = start("ann")
    assert call("PUT", f"/api/jobs/{jid}/shared", "ann", {"shared": True})[0] == 409    # not finished
    finish(jid)
    assert call("PUT", "/api/me", "ann", {"name": "  IU3  ANN "})[1] == {"name": "IU3 ANN"}
    key = share(jid)
    assert call("GET", "/api/jobs", "bob")[1] == [] and call("GET", f"/r/{jid}", "bob")[0] == 404   # no link yet
    assert open_link(jid, key, "bob")[0] == 200
    seen, = call("GET", "/api/jobs", "bob")[1]
    assert seen["by"] == "IU3 ANN" and seen["mine"] is False
    assert "ann@" not in json.dumps(seen) and "owner" not in seen and key not in json.dumps(seen)
    assert call("GET", f"/r/{jid}", "bob")[0] == 200
    assert call("GET", f"/api/jobs/{jid}/params", "bob")[1]["lat"] == 46.0
    assert call("GET", f"/api/jobs/{jid}", "bob")[1]["log"] == []          # the log stays with the owner
    assert call("GET", f"/api/jobs/{jid}", "ann")[1]["log"] == ["riga di log"]
    assert call("DELETE", f"/api/jobs/{jid}", "bob")[0] == 403
    assert call("PUT", f"/api/jobs/{jid}/shared", "bob", {"shared": False})[0] == 403
    assert call("PUT", f"/api/jobs/{jid}/shared", "ann", {"shared": False})[0] == 200
    assert call("GET", f"/r/{jid}", "bob")[0] == 404 and call("GET", "/api/jobs", "bob")[1] == []


def test_owner_without_a_name_is_anonymous_and_addresses_are_refused_as_names(cloud):
    jid = start("ann")
    finish(jid)
    open_link(jid, share(jid), "bob")
    assert call("GET", "/api/jobs", "bob")[1][0]["by"] == "un altro utente"
    assert call("PUT", "/api/me", "ann", {"name": "ann@example.com"})[0] == 422


def test_calculations_without_an_owner_are_hidden_in_the_cloud(cloud):
    jobs.JOBS.mkdir()
    (jobs.JOBS / "old0000000").mkdir()
    jobs.save("old0000000", id="old0000000", status="done", name="x", lat=46, lon=12, created="2026-12-01")
    assert call("GET", "/api/jobs", "ann")[1] == [] and call("GET", "/api/jobs/old0000000", "ann")[0] == 404


def test_one_calculation_at_a_time_per_user(cloud):
    jid = start("ann")
    status, body, _ = call("POST", "/api/jobs", "ann", POINT)
    assert status == 429 and "già un calcolo" in body["detail"]
    start("bob")                                                           # others are not affected
    finish(jid, "nochain")
    start("ann")


def test_total_limit(cloud, monkeypatch):
    monkeypatch.setattr(webapp, "MAX_ACTIVE", 2)
    start("ann"), start("bob")
    assert call("POST", "/api/jobs", "cat", POINT)[0] == 429


def test_daily_limit_survives_deletion_and_resets_the_next_day(cloud, monkeypatch):
    monkeypatch.setattr(webapp, "MAX_PER_DAY", 2)
    for _ in range(2):
        jid = start("ann")
        finish(jid)
        assert call("DELETE", f"/api/jobs/{jid}", "ann")[0] == 200
    status, body, _ = call("POST", "/api/jobs", "ann", POINT)
    assert status == 429 and "2 calcoli al giorno" in body["detail"]
    assert call("GET", "/api/me", "ann")[1]["used_today"] == 2
    prof = webapp.USERS / f"{uid('ann')}.json"
    prof.write_text(json.dumps({**json.loads(prof.read_text()), "day": "2026-01-01"}))
    start("ann")


def test_a_refused_request_does_not_count(cloud):
    start("ann")
    call("POST", "/api/jobs", "ann", POINT)
    assert call("GET", "/api/me", "ann")[1]["used_today"] == 1


def test_at_home_one_user_sees_everything_with_no_limits():
    assert call("GET", "/api/me")[1] == {"multi": False}
    jobs.JOBS.mkdir()
    (jobs.JOBS / "old0000000").mkdir()
    jobs.save("old0000000", id="old0000000", status="done", name="x", lat=46, lon=12, created="2026-12-01")
    ids = [start(None) for _ in range(5)]
    seen = call("GET", "/api/jobs")[1]
    assert {j["id"] for j in seen} == {*ids, "old0000000"} and all(j["mine"] for j in seen)
    assert seen[-1]["id"] == "old0000000"                                  # newest first
    assert not webapp.USERS.exists()
    assert call("DELETE", "/api/jobs/old0000000")[0] == 200


def test_a_shared_report_invites_to_try_another_point(cloud):
    jid = start("ann")
    finish(jid)
    assert open_link(jid, share(jid), "bob")[0] == 200
    invite = f'href="/?riusa={jid}"'
    assert invite in call("GET", f"/r/{jid}", "bob")[1]
    assert invite not in call("GET", f"/r/{jid}", "ann")[1]        # not to the one who made it
    assert "<p>report</p>" in call("GET", f"/r/{jid}", "bob")[1]


def test_reports_are_isolated_from_the_app(cloud):
    jid = start("ann")
    finish(jid)
    headers = call("GET", f"/r/{jid}", "ann")[2]
    csp = headers["content-security-policy"]
    assert csp.startswith("sandbox") and "allow-same-origin" not in csp and "no-cache" in headers["cache-control"]


def test_finished_calculations_are_read_once(cloud, monkeypatch):
    done, active = start("ann"), start("bob")
    finish(done)
    read, real = [], jobs.load
    monkeypatch.setattr(jobs, "load", lambda jid: read.append(jid) or real(jid))
    for _ in range(3):
        assert [j["id"] for j in call("GET", "/api/jobs", "ann")[1]] == [done]
    assert read.count(done) == 1 and read.count(active) == 3


def test_the_list_follows_sharing_and_deletion_at_once(cloud):
    jid = start("ann")
    finish(jid)
    for shared in (True, False, True):
        call("GET", "/api/jobs", "bob")                                    # the state is in memory
        if shared:
            open_link(jid, share(jid), "bob")
        else:
            call("PUT", f"/api/jobs/{jid}/shared", "ann", {"shared": False})
        assert bool(call("GET", "/api/jobs", "bob")[1]) is shared
    call("DELETE", f"/api/jobs/{jid}", "ann")
    assert call("GET", "/api/jobs", "bob")[1] == [] == call("GET", "/api/jobs", "ann")[1]


def test_a_list_read_during_a_change_does_not_keep_the_old_state(cloud, monkeypatch):
    jid = start("ann")
    finish(jid)
    open_link(jid, share(jid), "bob")
    real = webapp._with_sharing

    def slow(*a):
        st = real(*a)                                                      # still shared...
        monkeypatch.setattr(webapp, "_with_sharing", real)
        call("PUT", f"/api/jobs/{jid}/shared", "ann", {"shared": False})   # ...while Ann takes it back
        return st

    monkeypatch.setattr(webapp, "_with_sharing", slow)
    call("GET", "/api/jobs", "bob")
    assert call("GET", "/api/jobs", "bob")[1] == []


def test_opening_a_calculation_never_trusts_the_memory(cloud):
    jid = start("ann")
    finish(jid)
    open_link(jid, share(jid), "bob")
    call("GET", "/api/jobs", "bob")
    (jobs.JOBS / jid / "sharing.json").write_text('{"shared": false}')     # changed by another instance
    for path in (f"/api/jobs/{jid}", f"/r/{jid}", f"/api/jobs/{jid}/params"):
        assert call("GET", path, "bob")[0] == 404


def test_the_list_stays_fast_with_slow_files(cloud, monkeypatch):
    for i in range(48):
        jobs.folder(f"j{i}").mkdir(parents=True)
        jobs.save(f"j{i}", id=f"j{i}", owner=uid("ann"), status="done", name="x", source=None,
                  lat=46, lon=12, created=f"2026-12-01T00:00:{i:02d}")
    real = jobs.load
    monkeypatch.setattr(jobs, "load", lambda jid: time.sleep(0.1) or real(jid))
    t = time.monotonic()
    assert len(call("GET", "/api/jobs", "ann")[1]) == 48
    first = time.monotonic() - t
    t = time.monotonic()
    call("GET", "/api/jobs", "ann")
    assert first < 2 and time.monotonic() - t < 0.1                        # one at a time: 4.8 s


def test_sharing_does_not_lengthen_the_life_of_a_calculation(cloud):
    """The bucket deletes a file KEEP_DAYS after it was last written: only sharing.json may be rewritten,
    and it says nothing about who or where."""
    jid = start("ann")
    finish(jid)
    d = jobs.JOBS / jid
    before = {f.name: (f.stat().st_mtime_ns, f.stat().st_ino) for f in d.iterdir()}
    for shared in (True, False, True):
        call("PUT", f"/api/jobs/{jid}/shared", "ann", {"shared": shared})
    after = {f.name: (f.stat().st_mtime_ns, f.stat().st_ino) for f in d.iterdir()}
    assert after.pop("sharing.json") and after == before
    sharing = json.loads((d / "sharing.json").read_text())
    assert sharing["shared"] is True and set(sharing) == {"shared", "key"}
    open_link(jid, sharing["key"], "bob")
    for f in before:                                                       # the others have gone
        (d / f).unlink()
    assert call("GET", "/api/jobs", "bob")[1] == [] and call("GET", f"/r/{jid}", "bob")[0] == 404


def test_shared_before_the_links_and_unreadable_ones(cloud):
    """Shared with every invited user, before the links existed: private again, also for the owner."""
    jid = start("ann")
    finish(jid)
    jobs.save(jid, shared=True)
    assert call("GET", f"/api/jobs/{jid}", "bob")[0] == 404
    assert call("GET", f"/api/jobs/{jid}", "ann")[1]["shared"] is False
    (jobs.JOBS / jid / "sharing.json").write_text('{"shared": true}')
    assert call("GET", "/api/jobs", "bob")[1] == [] and call("GET", f"/api/jobs/{jid}", "ann")[1]["shared"] is False
    key = share(jid)
    open_link(jid, key, "bob")
    for text in ("", "[]", '{"shared": "yes"}', '{}', '{"shared": true, "key": 3}', '{"shared": true, "key": "short"}',
                 json.dumps({"shared": "yes", "key": key})):               # in doubt, private
        (jobs.JOBS / jid / "sharing.json").write_text(text)
        assert call("GET", f"/api/jobs/{jid}", "bob")[0] == 404
    call("PUT", f"/api/jobs/{jid}/shared", "ann", {"shared": False})
    assert call("GET", f"/api/jobs/{jid}", "bob")[0] == 404 and call("GET", f"/api/jobs/{jid}", "ann")[0] == 200


def test_an_expired_calculation_is_gone_for_everybody(cloud, monkeypatch):
    monkeypatch.setattr(webapp, "KEEP_DAYS", 120)
    old, young = start("ann"), start("bob")
    for jid, who, other in ((old, "ann", "bob"), (young, "bob", "ann")):
        finish(jid)
        open_link(jid, share(jid, who), other)
    age = lambda jid, **kw: jobs.save(jid, created=(datetime.now() - timedelta(**kw)).isoformat(timespec="seconds"))
    age(young, days=119, hours=23)
    expires = call("GET", f"/api/jobs/{young}", "ann")[1]["expires"]
    assert expires == (datetime.now() + timedelta(hours=1)).date().isoformat()
    assert len(call("GET", "/api/jobs", "ann")[1]) == 2                    # both are in memory now
    age(old, days=120, seconds=1)
    for path in (f"/api/jobs/{old}", f"/r/{old}", f"/api/jobs/{old}/params"):
        assert call("GET", path, "ann")[0] == 404 == call("GET", path, "bob")[0]
    monkeypatch.setitem(webapp._finished, old, jobs.load(old))             # expired while in memory
    for who in ("ann", "bob"):
        assert [j["id"] for j in call("GET", "/api/jobs", who)[1]] == [young]


def test_at_home_calculations_never_expire():
    jid = start(None)
    finish(jid)
    jobs.save(jid, created="2020-01-01T00:00:00")
    assert "expires" not in call("GET", f"/api/jobs/{jid}")[1]


def test_privacy_notice_tells_the_real_duration_and_contact(cloud, monkeypatch):
    monkeypatch.setattr(webapp, "KEEP_DAYS", 77)
    page = call("GET", "/privacy", "ann")[1]
    assert "77 giorni" in page and "Da completare" in page and "__" not in page
    monkeypatch.setattr(webapp, "CONTACT", "Ann <ann@example.com>")
    page = call("GET", "/privacy", "ann")[1]
    assert "Ann &lt;ann@example.com&gt;" in page and "Da completare" not in page
    assert call("GET", "/privacy")[0] == 401


def test_no_privacy_notice_at_home():
    assert call("GET", "/privacy")[0] == 404


def test_a_link_opens_only_with_its_key_and_dies_when_made_private(cloud):
    jid = start("ann")
    finish(jid)
    key = share(jid)
    assert share(jid) == key                                               # shared again: same link
    for wrong in ("", "x" * len(key), key[:-1], key + "x", "è" * 10):
        assert open_link(jid, wrong, "bob")[:2] == open_link("0000000000", key, "bob")[:2]
        assert open_link(jid, wrong, "bob")[0] == 404
    status, body, _ = open_link(jid, key, "bob")
    assert status == 200 and body["mine"] is False and "link" not in body and "key" not in body
    assert call("GET", f"/r/{jid}", "bob")[0] == 200 and call("GET", f"/r/{jid}", "cat")[0] == 404
    assert open_link(jid, key, "ann")[1]["mine"] is True                   # the owner's own link
    call("PUT", f"/api/jobs/{jid}/shared", "ann", {"shared": False})
    assert open_link(jid, key, "cat")[0] == 404 and call("GET", f"/r/{jid}", "bob")[0] == 404
    new = share(jid)
    assert new != key and open_link(jid, key, "cat")[0] == 404
    assert call("GET", f"/r/{jid}", "bob")[0] == 404                       # the old link is dead for good
    assert call("GET", "/api/jobs", "bob")[1] == []
    open_link(jid, new, "bob")
    assert [j["id"] for j in call("GET", "/api/jobs", "bob")[1]] == [jid]


def test_opening_links_does_not_touch_the_profile(cloud):
    """The profile holds the address: it must go KEEP_DAYS after the last calculation, not the last link."""
    jid = start("ann")
    finish(jid)
    key = share(jid)
    call("PUT", "/api/me", "bob", {"name": "Bob"})
    prof = webapp.USERS / f"{uid('bob')}.json"
    before = (prof.stat().st_mtime_ns, prof.stat().st_ino)
    open_link(jid, key, "bob")
    assert (prof.stat().st_mtime_ns, prof.stat().st_ino) == before
    opened = json.loads((webapp.USERS / f"{uid('bob')}.opened.json").read_text())
    assert opened == {jid: key} and "@" not in json.dumps(opened)


def test_the_opened_list_keeps_the_newest(cloud, monkeypatch):
    monkeypatch.setattr(webapp, "OPENED_MAX", 2)
    user = auth.User(uid("bob"))
    for i in range(3):
        webapp._remember_opened(user, f"j{i}", "k" * 22)
    webapp._remember_opened(user, "j1", "k" * 22)                          # already there: nothing written
    assert list(webapp._opened(user)) == ["j1", "j2"]


def test_daily_limit_of_the_whole_service(cloud, monkeypatch):
    monkeypatch.setattr(webapp, "MAX_TOTAL_PER_DAY", 2)
    for who in ("ann", "bob"):
        jid = start(who)
        finish(jid)
        call("DELETE", f"/api/jobs/{jid}", who)                            # deleting does not give it back
    status, body, _ = call("POST", "/api/jobs", "cat", POINT)
    assert status == 429 and "riprova domani" in body["detail"]
    (webapp.USERS / webapp.SERVICE_DAY).write_text(json.dumps({"day": "2026-01-01", "count": 2}))
    start("cat")
    assert json.loads((webapp.USERS / webapp.SERVICE_DAY).read_text())["count"] == 1


def test_a_calculation_that_cannot_start_does_not_count_for_the_service(cloud, monkeypatch):
    def fail(jid):
        raise webapp.launch.LaunchError("no")

    monkeypatch.setattr(webapp.launcher, "start", fail)
    assert call("POST", "/api/jobs", "ann", POINT)[0] == 503
    assert webapp._service_today() == 0 and call("GET", "/api/me", "ann")[1]["used_today"] == 0


def test_privacy_notice_says_who_may_enter(cloud, monkeypatch):
    monkeypatch.setattr(webapp, "KEEP_DAYS", 120)
    assert "riservato a chi ha ricevuto un invito" in call("GET", "/privacy", "ann")[1]
    monkeypatch.setattr(webapp, "OPEN_TO_ALL", True)
    assert "aperto a chiunque abbia un account Google" in call("GET", "/privacy", "ann")[1]


def test_a_sharing_link_goes_straight_to_the_report(cloud):
    """The link is a page address: a good one redirects to the report, so nothing on the page (a calculation
    being followed, for one) can hide it, and the key leaves the address bar."""
    jid = start("ann")
    finish(jid)
    key = share(jid)
    status, _, headers = call("GET", f"/?calcolo={jid}&chiave={key}", "bob")
    assert status == 303 and headers["location"] == f"/r/{jid}"
    assert call("GET", f"/r/{jid}", "bob")[0] == 200
    assert [j["id"] for j in call("GET", "/api/jobs", "bob")[1]] == [jid]
    assert call("GET", f"/?calcolo={jid}&chiave={key}", "ann")[2]["location"] == f"/r/{jid}"   # the owner too
    for bad in (f"calcolo={jid}&chiave=wrong", f"calcolo=0000000000&chiave={key}", f"calcolo={jid}&chiave=" + "x" * 200,
                f"calcolo=../x&chiave={key}"):
        status, page, _ = call("GET", "/?" + bad, "cat")
        assert status == 200 and "Link non valido" in page                 # the page, which tells
    assert call("GET", f"/r/{jid}", "cat")[0] == 404
