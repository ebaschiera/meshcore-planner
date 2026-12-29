"""Web app: pick a target on the map, start the planner, view the report.

Run: uvicorn mcplan.webapp:app --host 0.0.0.0 --port 8099
The calculations run in a process of their own (jobs.py) started by launch.py: one at a time at home, as
Cloud Run jobs on Google Cloud. Their files are in out/jobs/<id>/.

One user at home, many behind Google's IAP or with a cookie and no account (auth.py). With many users a calculation belongs to who
started it and is private until its owner shares it. Sharing makes a link with a secret key: whoever
opens the link may read the calculation from then on, until the owner makes it private again (a new share
makes a new key). Nobody else sees it, not even in a list: to them it does not exist (404). Calculations with no owner, saved before this rule, belong to the home user.
Where MCPLAN_KEEP_DAYS is set, a calculation that old is gone for everybody: the bucket deletes its files, or _purge() where there is no bucket.
"""
from __future__ import annotations

import hmac
import html
import json
import logging
import math
import os
import secrets
import shutil
import threading
import time
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from pydantic import BaseModel, Field, field_validator, model_validator

from .antennas import resolve as resolve_antenna
from . import ENGINE_VERSION
from . import auth, jobs, launch, sessions, tilestore
from .files import Unavailable, replacing
from . import nodes as nodes_mod

SOLAR = jobs.ROOT / "cache" / "solar"          # solar.CACHE, without loading numpy
USERS = jobs.OUT / "users"      # <uid>.json: address, chosen name, calculations started today
# <uid>.opened.json: the calculations of others the user opened by a link, with their key. Apart from the
# profile: opening one must not lengthen the life of the address (KEEP_DAYS)
OPENED_MAX = 200
SERVICE_DAY = "_service.json"        # in USERS: calculations started today by everybody, no personal data
# limits with many users (none at home): calculations in progress per user and in total, and started
# in a day by one user
MAX_ACTIVE_PER_USER = int(os.environ.get("MCPLAN_MAX_ACTIVE_PER_USER", 1))
MAX_ACTIVE = int(os.environ.get("MCPLAN_MAX_ACTIVE", 3))
MAX_PER_DAY = int(os.environ.get("MCPLAN_MAX_PER_DAY", 10))
# calculations started in a day by everybody together, 0 = no limit. With accounts anyone can create,
# the only cap on what the jobs cost in a day
MAX_TOTAL_PER_DAY = int(os.environ.get("MCPLAN_MAX_TOTAL_PER_DAY", 0))
# open to every Google account instead of by invitation: only changes the words of the privacy notice
OPEN_TO_ALL = os.environ.get("MCPLAN_OPEN_TO_ALL", "") == "1"
# Days a calculation lasts, 0 = for ever (home). The files are deleted by a rule of the bucket
# (infra/modules/planner/data.tf, the same number), each one that long after it was last written and
# not at once: the app only stops showing the calculation, so that nobody finds one half deleted
KEEP_DAYS = sessions.KEEP_DAYS
# who answers for the data of the users, shown in the privacy notice. Personal: never in the code
CONTACT = os.environ.get("MCPLAN_CONTACT", "").strip()
# without accounts: who runs the server and where, for the same notice
HOSTING = os.environ.get("MCPLAN_HOSTING", "").strip()
# without accounts: no new calculations with less free disk than this
MIN_FREE_GB = float(os.environ.get("MCPLAN_MIN_FREE_GB", 5))
# a report this old says to run the calculation again before going there: repeaters come and go
OLD_REPORT_DAYS = 60
# one answer for the map: the page asks for its view enlarged to a grid (see loadRepeaters)
MAX_MAP_DEG2 = 14
MAX_MAP_REPEATERS = 4000
LIST_MAX = 50                       # calculations listed, own and shared separately
# a departure this close to the arrival is a mistake in the form (e.g. the departure's coordinates
# typed in the arrival's fields), not a planning question
MIN_ENDPOINT_KM = 1.0
# raised step by step and measured in the container (LONG_RANGE_PLAN step E): 120 km until engine
# 4.0, 300 km with the tile cache, the ribbon corridor and the adaptive budget (engine 4.3)
MAX_ENDPOINT_KM = 300.0
# new nodes: no limit to choose. The search raises the budget until the cheapest chain appears and
# looks for alternatives EXTRA_NEW nodes beyond it ([search].extra_new), up to MAX_NEW_NODES
MAX_NEW_NODES = 6
EXTRA_NEW = 1
# the corridor for new sites is searched this narrow (km on each side) first, and up to the radius of the
# form when the chains found are not cheap or have no alternative (search.narrow_is_enough)
CORRIDOR_START_KM = 15.0
# margin around departure and arrival for the existing network (~30 km; 1.4x in longitude at 45 N)
NETWORK_PAD_DEG = 0.3
WEB = Path(__file__).with_name("web")
# coordinates accepted: Europe, where the MeshCore EU preset (869.618 MHz) applies
LAT_RANGE, LON_RANGE = (34.0, 72.0), (-25.0, 45.0)

# the dependency on the whole app: no page or API answers a request without a valid user
app = FastAPI(title="MeshCore planner", dependencies=[Depends(auth.current_user)],
              docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(auth.CookieMiddleware)
launcher = launch.choose()
_lock = threading.Lock()
_create_lock = threading.Lock()     # the limits are checked and the calculation saved in one step


KEY = r"^[0-9a-fA-F]{8,64}$"     # public key prefix of a mapped repeater


class SourceParams(BaseModel):
    """The departure: a mapped repeater the user's node reaches (``repeater``), or a point: a low
    companion by default, a fixed station of the user with ``companion`` off."""
    name: str = Field("Partenza", max_length=60)
    lat: float = Field(..., ge=LAT_RANGE[0], le=LAT_RANGE[1])
    lon: float = Field(..., ge=LON_RANGE[0], le=LON_RANGE[1])
    repeater: str | None = Field(None, pattern=KEY)
    companion: bool = True
    h_agl: float = Field(1.5, ge=0.5, le=30)
    ant_dbi: float = Field(2.0, ge=-5, le=15)
    loss_db: float = Field(0.5, ge=0, le=10)


def _km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """As search._km: importing the planner would make the web app slower to start and heavier."""
    p1, p2, dl = math.radians(lat1), math.radians(lat2), math.radians(lon2 - lon1)
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(h))


class JobParams(BaseModel):
    source: SourceParams | None = None
    name: str = Field("Arrivo", max_length=60)
    lat: float = Field(..., ge=LAT_RANGE[0], le=LAT_RANGE[1])
    lon: float = Field(..., ge=LON_RANGE[0], le=LON_RANGE[1])
    # the arrival: a mapped repeater, or a point (a low companion; off: a solar station of its own)
    target_repeater: str | None = Field(None, pattern=KEY)
    target_companion: bool = True
    h_agl: float = Field(1.5, ge=0.5, le=30)
    target_position_uncertainty_m: float = Field(15.0, ge=0, le=500)
    repeater_micrositing_radius_m: float = Field(30.0, ge=0, le=500)
    target_ant_preset: str = Field("custom", pattern="^(custom|p1pro_stock)$")
    target_ant_dbi: float = Field(2.0, ge=-5, le=15)
    target_loss_db: float = Field(0.5, ge=0, le=10)
    target_beamwidth_deg: float = Field(0.0, ge=0, le=180)
    target_tilt_deg: float = Field(0.0, ge=-45, le=45)
    repeater_ant_preset: str = Field("p1pro_stock", pattern="^(custom|p1pro_stock)$")
    # a new repeater on a short pole or cairn: 3 m above ground is rarely feasible on a summit
    repeater_h_agl: float = Field(1.5, ge=0.5, le=30)
    repeater_ant_dbi: float = Field(2.0, ge=-5, le=15)
    repeater_loss_db: float = Field(0.5, ge=0, le=10)
    repeater_beamwidth_deg: float = Field(0.0, ge=0, le=180)
    repeater_tilt_deg: float = Field(0.0, ge=-45, le=45)
    sector_from: float = Field(0, ge=0, le=360)
    sector_to: float = Field(360, ge=0, le=360)
    max_walk_min: int = Field(120, ge=15, le=300)
    max_new_nodes: int | None = Field(None, ge=1, le=MAX_NEW_NODES)   # None: MAX_NEW_NODES
    min_link_margin_db: float = Field(10.0, ge=0, le=30)
    max_sac: str = Field("mountain_hiking", pattern="^(hiking|mountain_hiking|demanding_mountain_hiking)$")
    discreet: bool = False
    prefer_discreet: bool = True
    rf_exclude: bool = False
    rx_filter: bool = False
    radius_km: float = Field(30, ge=10, le=45)
    active_days: int = Field(14, ge=1, le=90)
    dormant_days: int = Field(180, ge=2, le=730)

    @model_validator(mode="after")
    def validate_job(self):
        if self.active_days > self.dormant_days:
            raise ValueError("active_days non può superare dormant_days")
        if self.source:
            km = _km(self.source.lat, self.source.lon, self.lat, self.lon)
            if km < MIN_ENDPOINT_KM:
                raise ValueError(f"Partenza e arrivo sono a {km * 1000:.0f} m: devono avere coordinate "
                                 f"diverse, ad almeno {MIN_ENDPOINT_KM:.0f} km. Controlla le coordinate "
                                 "dell'arrivo")
            if km > MAX_ENDPOINT_KM:
                raise ValueError(f"Partenza e arrivo sono a {km:.0f} km: oggi il calcolo regge al massimo "
                                 f"{MAX_ENDPOINT_KM:.0f} km in linea d'aria. Scegli una partenza più vicina "
                                 "all'arrivo")
        return self


def _snap(v: float, step: float = 0.05, up: bool = False) -> float:
    return round((math.ceil(v / step) if up else math.floor(v / step)) * step, 2)


def make_cfg(p: JobParams) -> dict:
    dlat = p.radius_km / 111.0
    dlon = p.radius_km / (111.0 * math.cos(math.radians(p.lat)))
    gap = [_snap(p.lat - dlat), _snap(p.lon - dlon), _snap(p.lat + dlat, up=True), _snap(p.lon + dlon, up=True)]
    sector = [p.sector_from, p.sector_to] if (p.sector_to - p.sector_from) % 360 != 0 else [0, 360]
    target_ant = resolve_antenna(p.target_ant_preset, p.target_ant_dbi, p.target_loss_db,
                                 p.target_beamwidth_deg, p.target_tilt_deg)
    repeater_ant = resolve_antenna(p.repeater_ant_preset, p.repeater_ant_dbi, p.repeater_loss_db,
                                   p.repeater_beamwidth_deg, p.repeater_tilt_deg)
    target_clutter = 0.0 if p.target_companion else 15.0      # a rooftop station clears its roof
    cfg = {
        "title": f"Rete verificata → {p.name}"[:60],
        "target": {"name": p.name, "lat": p.lat, "lon": p.lon, "h_agl": p.h_agl, "clutter_r_m": target_clutter,
                   "position_uncertainty_m": p.target_position_uncertainty_m,
                   "sector_deg": sector, "hardware": "target", "companion": p.target_companion},
        # the verified network: what the meshcore-bot hears regularly and, farther than 100 km from
        # it, what the MeshCore Italia analyzer hears regularly; read around the arrival and the
        # nearest verified repeater (search.auto_backbone_bbox), not a fixed regional list
        "backbone": {"auto": {"pad_deg": NETWORK_PAD_DEG, "max_km": MAX_ENDPOINT_KM}, "freshness": ["active"], "proven": [],
                     "proven_from_bot": True, "proven_from_analyzer": True},
        "freshness": {"active_days": p.active_days, "dormant_days": p.dormant_days,
                      "future_tolerance_days": 2},
        # new sites: the corridor between the closest repeaters of the two networks, widened by the
        # radius (search.ribbon, a band along the segment); the circle around the arrival is only
        # the fallback
        "gap": {"bbox": gap, "auto": {"pad_km": p.radius_km, "start_km": CORRIDOR_START_KM}},
        "constraints": {"max_walk_min": p.max_walk_min, "max_offtrail_m": 150, "max_sac": p.max_sac,
                        "max_link_km": 60, "max_new_nodes": p.max_new_nodes or MAX_NEW_NODES,
                        "min_margin_db": p.min_link_margin_db, "max_tree_frac": 0.3},
        "hardware": {"target": {"tx_dbm": 22.0, "h_agl": p.h_agl,
                                  "clutter_r_m": target_clutter,
                                  "position_uncertainty_m": p.target_position_uncertainty_m, **target_ant},
                     "p1pro": {"tx_dbm": 22.0, "h_agl": p.repeater_h_agl,
                                "micrositing_radius_m": p.repeater_micrositing_radius_m,
                                "clutter_r_m": 0.0, **repeater_ant},
                     "existing": {"tx_dbm": 22.0, "ant_dbi": 3.0, "loss_db": 1.0, "h_agl": 3.0,
                                  "clutter_r_m": 60.0,
                                  "ant_beamwidth_deg": None, "ant_tilt_deg": 0.0,
                                  "position_uncertainty_m": 60.0, "ant_preset": "unknown",
                                  "ant_source_type": "assumed", "ant_source": "sconosciuta, stimata"}},
    }
    cfg["search"] = {"extra_new": EXTRA_NEW}
    cfg["rf"] = {"exclude": p.rf_exclude}
    cfg["hardware"]["p1pro"]["rx_filter"] = p.rx_filter
    cfg["discreet"] = {"enabled": p.discreet, "prefer": p.prefer_discreet, "dem_points": True,
                       "kinds": ["peak", "dem_point"], "exclude_protected": True, "min_infra_m": 300}
    if p.target_repeater:
        cfg["target"] = {"repeater": p.target_repeater, "name": p.name, "sector_deg": sector}
    if p.source:
        source = p.source
        cfg["title"] = f"{source.name} → {p.name}"
        if source.repeater:
            cfg["source"] = {"repeater": source.repeater, "name": source.name}
        else:
            cfg["source"] = {"name": source.name, "lat": source.lat, "lon": source.lon,
                             "h_agl": source.h_agl, "hardware": "source", "companion": source.companion}
            cfg["hardware"]["source"] = {
                "tx_dbm": 22.0, "h_agl": source.h_agl, "clutter_r_m": 0.0 if source.companion else 15.0,
                "position_uncertainty_m": 15.0,
                **resolve_antenna("custom", source.ant_dbi, source.loss_db),
            }
        cfg["gap"]["bbox"] = [min(gap[0], _snap(source.lat)), min(gap[1], _snap(source.lon)),
                              max(gap[2], _snap(source.lat, up=True)), max(gap[3], _snap(source.lon, up=True))]
        # existing repeaters (cheap: the map) around both ends, wider than the area for new sites
        la0, la1 = sorted((source.lat, p.lat))
        lo0, lo1 = sorted((source.lon, p.lon))
        cfg["network"] = {"bbox": [min(gap[0], _snap(la0 - NETWORK_PAD_DEG)),
                                   min(gap[1], _snap(lo0 - NETWORK_PAD_DEG * 1.4)),
                                   max(gap[2], _snap(la1 + NETWORK_PAD_DEG, up=True)),
                                   max(gap[3], _snap(lo1 + NETWORK_PAD_DEG * 1.4, up=True))]}
        del cfg["backbone"]
    return cfg


# ---------- job store ----------
def _with_source(st: dict, d: Path) -> dict:
    """Fill the departure name of jobs saved before it was stored in the state."""
    if "source" not in st:
        try:
            st["source"] = (json.loads((d / "params.json").read_text()).get("source") or {}).get("name")
        except (OSError, ValueError):
            st["source"] = None
    return st


KEY_BYTES = 16                       # of the secret in a sharing link: 128 bits, not to be guessed


def _with_sharing(st: dict, d: Path) -> dict:
    """Whether a finished calculation is shared, and its key. In a file of its own: written in the state,
    it would make the state, with the owner and the coordinates, outlive the other files (KEEP_DAYS)."""
    if st.get("status") not in jobs.ACTIVE:
        try:
            s = json.loads((d / "sharing.json").read_text())
            st["shared"], st["key"] = s["shared"] is True, s.get("key")
        except FileNotFoundError:
            pass                                 # never changed, or shared before this file existed
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            st["shared"] = False
    # shared with every invited user, before the links: private again, a new share gives a link
    if not (st.get("shared") and isinstance(st.get("key"), str) and len(st["key"]) >= KEY_BYTES):
        st["shared"], st["key"] = False, None
    return st


def _expires(st: dict) -> datetime | None:
    """When a calculation stops existing, None = never."""
    if not KEEP_DAYS or not st.get("created"):
        return None
    return datetime.fromisoformat(st["created"]) + timedelta(days=KEEP_DAYS)


def _expired(st: dict) -> bool:
    end = _expires(st)
    return end is not None and datetime.now() >= end


def _load(jid: str) -> dict:
    """State of a calculation as it is now in its files. jobs.NotFound also when it has expired."""
    st = launcher.refresh(jobs.load(jid))
    if _expired(st):
        raise jobs.NotFound(jid)
    return _with_sharing(_with_source(st, jobs.folder(jid)), jobs.folder(jid))


def _state(jid: str) -> dict:
    try:
        return _load(jid)
    except jobs.NotFound:
        raise HTTPException(404, "calcolo non trovato") from None


def _owner(st: dict) -> str:
    return st.get("owner") or auth.LOCAL.uid


def _opened_by_link(st: dict, opened: dict) -> bool:
    """Whether a calculation of another user is still shared with the key the user received."""
    return bool(st.get("shared")) and opened.get(st.get("id")) == st.get("key")


def _readable(jid: str, user: auth.User) -> dict:
    """State of a calculation the user may open: their own, or one shared with them by a link."""
    st = _state(jid)
    if _owner(st) != user.uid and not _opened_by_link(st, _opened(user)):
        raise HTTPException(404, "calcolo non trovato")      # not 403: it would confirm it exists
    return st


def _owned(jid: str, user: auth.User) -> dict:
    """State of a calculation the user may change: only their own."""
    st = _readable(jid, user)
    if _owner(st) != user.uid:
        raise HTTPException(403, "solo chi ha fatto il calcolo può modificarlo")
    return st


def _view(st: dict, user: auth.User, names: dict | None = None) -> dict:
    """What a user sees of a calculation: never the owner's identifier, only their chosen name. ``names``:
    names already read, when there are many calculations."""
    out = {k: v for k, v in st.items() if k not in ("owner", "key")}
    out["mine"] = _owner(st) == user.uid
    out["shared"] = bool(st.get("shared"))
    if out["mine"] and out["shared"]:
        out["link"] = f"/?calcolo={st['id']}&chiave={st['key']}"
    if end := _expires(st):
        out["expires"] = end.date().isoformat()
    if not out["mine"]:
        names, uid = {} if names is None else names, _owner(st)
        if uid not in names:
            names[uid] = _profile(uid).get("name") or "un altro utente"
        out["by"] = names[uid]
    return out


# States of finished calculations: only the web app changes them, with _changed(). Used to list and count,
# never to decide who may open a calculation: _state() always reads the file.
_finished: dict[str, dict] = {}
_changes = 0
_finished_lock = threading.Lock()


def _changed(jid: str) -> None:
    """To be called after the web app changed or deleted a finished calculation."""
    global _changes
    with _finished_lock:
        _finished.pop(jid, None)
        _changes += 1


def _all_states() -> list[dict]:
    """Every calculation, newest first. On Google Cloud a file takes a tenth of a second or more to read:
    only those not finished yet, or never seen, are read, and many at a time."""
    def read(jid: str) -> dict | None:
        try:
            return _load(jid)
        except (OSError, ValueError, jobs.NotFound):
            return None                                      # deleted, being written, or not a calculation

    ids = {p.name for p in jobs.JOBS.iterdir()} if jobs.JOBS.exists() else set()
    with _finished_lock:
        before = _changes
        out = [st for jid, st in _finished.items() if jid in ids]
    missing = sorted(ids - {st["id"] for st in out})
    out = [st for st in out if not _expired(st)]
    if missing:
        with ThreadPoolExecutor(min(16, len(missing))) as ex:
            new = [st for st in ex.map(read, missing) if st and "id" in st]
        with _finished_lock:
            if _changes == before:        # otherwise one of these may have been read before the change
                _finished.update({st["id"]: st for st in new if st.get("status") not in jobs.ACTIVE})
        out += new
    return sorted(out, key=lambda st: st.get("created") or "", reverse=True)


# ---------- users ----------
def _profile(uid: str) -> dict:
    try:
        return json.loads((USERS / f"{uid}.json").read_text())
    except (OSError, ValueError):
        return {}


def _save_profile(user: auth.User, **kw) -> dict:
    with _lock:
        prof = {**_profile(user.uid), **({"email": user.email} if user.email else {}), **kw}
        USERS.mkdir(parents=True, exist_ok=True)
        p = USERS / f"{user.uid}.json"
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(prof, ensure_ascii=False))
        tmp.replace(p)
        return prof


def _opened(user: auth.User) -> dict:
    """{calculation id: key} of the links the user opened."""
    try:
        d = json.loads((USERS / f"{user.uid}.opened.json").read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _remember_opened(user: auth.User, jid: str, key: str) -> None:
    with _lock:
        opened = _opened(user)
        if opened.get(jid) == key:
            return
        opened.pop(jid, None)
        opened[jid] = key                                    # newest last: the oldest go first
        USERS.mkdir(parents=True, exist_ok=True)
        with replacing(USERS / f"{user.uid}.opened.json") as tmp:
            tmp.write_text(json.dumps(dict(list(opened.items())[-OPENED_MAX:])))


def _service_today() -> int:
    try:
        d = json.loads((USERS / SERVICE_DAY).read_text())
        return int(d["count"]) if d.get("day") == date.today().isoformat() else 0
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return 0


def _count_service(delta: int) -> None:
    USERS.mkdir(parents=True, exist_ok=True)
    with replacing(USERS / SERVICE_DAY) as tmp:
        tmp.write_text(json.dumps({"day": date.today().isoformat(), "count": max(0, _service_today() + delta)}))


def _used_today(user: auth.User) -> int:
    prof = _profile(user.uid)
    return int(prof.get("day_count", 0)) if prof.get("day") == date.today().isoformat() else 0


def _check_limits(user: auth.User, ip: str) -> None:
    """429 when the user, or the service, has no room for another calculation."""
    if auth.anonymous():        # deleting the cookie makes a new user: the address does not change
        if why := sessions.ips.refusal(ip):
            raise HTTPException(429, why)
        if shutil.disk_usage(jobs.JOBS).free < MIN_FREE_GB * 1e9:
            print("disk almost full: calculations refused", flush=True)
            raise HTTPException(503, "il servizio ha finito lo spazio per nuovi calcoli: riprova più avanti")
    active = [st for st in _all_states() if st.get("status") in jobs.ACTIVE]
    if sum(_owner(st) == user.uid for st in active) >= MAX_ACTIVE_PER_USER:
        raise HTTPException(429, "hai già un calcolo in corso: aspetta che finisca")
    if _used_today(user) >= MAX_PER_DAY:
        raise HTTPException(429, f"hai raggiunto il limite di {MAX_PER_DAY} calcoli al giorno: riprova domani")
    if MAX_TOTAL_PER_DAY and _service_today() >= MAX_TOTAL_PER_DAY:
        raise HTTPException(429, "oggi il servizio ha già fatto tutti i calcoli che può permettersi: riprova domani")
    if len(active) >= MAX_ACTIVE:
        raise HTTPException(429, "ci sono già troppi calcoli in corso: riprova fra qualche minuto")


@app.on_event("startup")
def _startup():
    auth.check_config()
    if auth.anonymous():
        missing = [name for name, value in (("MCPLAN_CONTACT", CONTACT), ("MCPLAN_HOSTING", HOSTING),
                   ("MCPLAN_KEEP_DAYS", KEEP_DAYS), ("MCPLAN_MAX_TOTAL_PER_DAY", MAX_TOTAL_PER_DAY)) if not value]
        if missing:
            raise RuntimeError(f"MCPLAN_ACCESS=anonymous needs {', '.join(missing)}")
        logging.getLogger("uvicorn.access").disabled = True     # addresses, and the keys of the sharing links
    jobs.JOBS.mkdir(parents=True, exist_ok=True)
    launcher.startup()
    if isinstance(launcher, launch.Local):      # on Cloud Run no thread works between two requests
        threading.Thread(target=_analyzer_refresher, daemon=True).start()
        if KEEP_DAYS:                           # and there the bucket deletes
            threading.Thread(target=_purger, daemon=True).start()


@app.on_event("shutdown")
def _shutdown():
    launcher.shutdown()


def _purger():
    while True:
        try:
            _purge()
        except Exception:   # never let the thread die
            traceback.print_exc()
        time.sleep(6 * 3600)


def _purge() -> None:
    """Delete what is older than KEEP_DAYS. Files of the last day are never touched when they look out of
    place: they may be on their way."""
    def older(p: Path, days: float) -> bool:
        try:
            return time.time() - p.stat().st_mtime >= days * 86400
        except OSError:
            return False

    for d in list(jobs.JOBS.glob("*")):
        try:
            st = jobs.load(d.name)
            gone = _expired(st) and st.get("status") not in jobs.ACTIVE
        except (OSError, ValueError, jobs.NotFound):
            gone = older(d, max(1, KEEP_DAYS))              # not a calculation any more
        if gone:
            shutil.rmtree(d, ignore_errors=True)
            _changed(d.name)
    for p in list(SOLAR.glob("*")):
        if p.is_file() and older(p, KEEP_DAYS):             # coordinates of the sites proposed
            p.unlink(missing_ok=True)
    if auth.anonymous():
        alive = sessions.purge()
        for p in list(USERS.glob("*")):
            if p.name != SERVICE_DAY and p.name.split(".")[0] not in alive and older(p, 1):
                p.unlink(missing_ok=True)


def _analyzer_refresher():
    """Keep the analyzer history growing by one snapshot a day, even when no job runs: the
    'heard on 3 of the last 7 days' rule needs a daily refresh (analyzer.MAX_AGE_H)."""
    from . import analyzer
    while True:
        try:
            analyzer.refresh(log=lambda m: print(m, flush=True))
        except Exception:   # never let the thread die
            traceback.print_exc()
        time.sleep(3600)


# ---------- API ----------
@app.get("/", response_class=HTMLResponse)
def index(request: Request, calcolo: str = "", chiave: str = "", user: auth.User = Depends(auth.current_user)):
    """The app, or a sharing link (/?calcolo=ID&chiave=KEY): a good one goes straight to the report, and
    the key leaves the address bar. A bad one gets the page, which says so."""
    if calcolo and chiave:
        try:
            _open(calcolo, chiave[:64], user, request)
            return RedirectResponse(f"/r/{calcolo}", status_code=303)
        except HTTPException as e:
            if e.status_code != 404:
                raise
    return (WEB / "index.html").read_text().replace("__ENGINE__", ENGINE_VERSION)


@app.get("/leaflet-1.9.4.{ext}")
def leaflet(ext: Literal["js", "css"]):
    """The map library, from here: with a CDN out of service the page would not work at all."""
    return FileResponse(WEB / f"leaflet-1.9.4.{ext}", headers={"Cache-Control": "private, max-age=604800"})


@app.get("/privacy", response_class=HTMLResponse)
def privacy():
    """What is kept of the users and for how long. Only where there are users: not at home."""
    if not auth.multi_user() or not KEEP_DAYS:
        raise HTTPException(404)
    if auth.anonymous():
        return ((WEB / "privacy_anonymous.html").read_text().replace("__DAYS__", str(KEEP_DAYS))
                .replace("__CONTACT__", html.escape(CONTACT)).replace("__HOSTING__", html.escape(HOSTING)))
    contact = html.escape(CONTACT) or "<b>[Da completare prima del primo invito: nome del gestore e contatto.]</b>"
    who = "aperto a chiunque abbia un account Google" if OPEN_TO_ALL else "riservato a chi ha ricevuto un invito"
    return ((WEB / "privacy.html").read_text().replace("__DAYS__", str(KEEP_DAYS)).replace("__CONTACT__", contact)
            .replace("__WHO__", who))


@app.get("/api/repeaters")
def repeaters(s: float, w: float, n: float, e: float):
    if (n - s) * (e - w) > MAX_MAP_DEG2:
        return []
    try:
        index = nodes_mod.repeater_index()
    except Unavailable as err:
        raise HTTPException(503, str(err)) from None
    out = []
    for r in nodes_mod.repeaters((s, w, n, e),
                                 include_freshness={"active", "dormant", "unknown"}, nodes=index):
        out.append({"key": r["public_key"][:16], "name": r["adv_name"].replace("�", ""),
                    "lat": r["adv_lat"], "lon": r["adv_lon"],
                    "freshness": r["freshness"], "last": r["last_heard"][:10]})
    return out[:MAX_MAP_REPEATERS]


READY_MAX_AGE_S = 60
_ready: tuple[float, dict] = (-math.inf, {})       # when the ready tiles were listed, and the answer


@app.get("/api/ready")
def ready():
    """The tiles with their sites prepared. All of them, and the page looks for the ones around the
    arrival: a question about one place would leave it in the server logs."""
    global _ready
    if time.monotonic() - _ready[0] > READY_MAX_AGE_S:
        _ready = (time.monotonic(), {"tile": tilestore.TILE, "seconds": tilestore.TILE_SECONDS,
                                     "tiles": tilestore.ready_tiles()})
    return _ready[1]


class Profile(BaseModel):
    """The name other users see next to a shared calculation."""
    name: str = Field("", max_length=40)

    @field_validator("name")
    @classmethod
    def clean(cls, v: str) -> str:
        v = " ".join(v.split())
        if "@" in v:
            raise ValueError("il nome lo vedono gli altri utenti: non usare un indirizzo email")
        return v


@app.get("/api/me")
def me(user: auth.User = Depends(auth.current_user)):
    if not auth.multi_user():
        return {"multi": False}
    return {"multi": True, "anonymous": auth.anonymous(), "known": user != auth.GUEST, "days": KEEP_DAYS,
            "name": _profile(user.uid).get("name", ""), "used_today": _used_today(user), "max_per_day": MAX_PER_DAY}


@app.put("/api/me")
def set_me(request: Request, p: Profile, user: auth.User = Depends(auth.current_user)):
    return {"name": _save_profile(auth.remembered_user(request, user), name=p.name)["name"]}


@app.delete("/api/me")
def delete_me(request: Request, user: auth.User = Depends(auth.current_user)):
    """Everything kept of a user without an account: calculations, profile, session."""
    if not auth.anonymous():
        raise HTTPException(404)
    if user == auth.GUEST:
        return {"ok": True}
    with _create_lock:
        mine = [st for st in _all_states() if _owner(st) == user.uid]
        if any(st.get("status") in jobs.ACTIVE for st in mine):
            raise HTTPException(409, "hai un calcolo in corso: aspetta che finisca")
        for st in mine:
            shutil.rmtree(jobs.folder(st["id"]))
            _changed(st["id"])
        with _lock:
            for name in (f"{user.uid}.json", f"{user.uid}.opened.json"):
                (USERS / name).unlink(missing_ok=True)
        auth.forget(request, user)
    return {"ok": True}


@app.post("/api/jobs")
def create_job(request: Request, p: JobParams, user: auth.User = Depends(auth.current_user)):
    ip = auth.client_ip(request)
    with _create_lock:
        if auth.multi_user():
            _check_limits(user, ip)
            user = auth.remembered_user(request, user)
            sessions.ips.count(ip)
            # counted apart from the calculations: deleting one does not give it back
            _save_profile(user, day=date.today().isoformat(), day_count=_used_today(user) + 1)
            _count_service(+1)
        jid = uuid.uuid4().hex[:10]
        d = jobs.folder(jid)
        d.mkdir(parents=True)
        (d / "params.json").write_text(p.model_dump_json())
        (d / "config.json").write_text(json.dumps(make_cfg(p), ensure_ascii=False, indent=1))
        jobs.save(jid, id=jid, owner=user.uid, shared=False, status="queued", name=p.name,
                  source=p.source.name if p.source else None, lat=p.lat, lon=p.lon, discreet=p.discreet,
                  created=datetime.now().isoformat(timespec="seconds"))
    try:
        launcher.start(jid)
    except launch.LaunchError as e:
        print(f"cannot start {jid}: {e}", flush=True)
        with _create_lock:                      # as if it had never been asked
            shutil.rmtree(d)
            if auth.multi_user():
                _save_profile(user, day_count=max(0, _used_today(user) - 1))
                _count_service(-1)
                sessions.ips.uncount(ip)
        raise HTTPException(503, "non riesco ad avviare il calcolo: riprova fra poco") from None
    return {"id": jid}


@app.get("/api/jobs")
def list_jobs(user: auth.User = Depends(auth.current_user)):
    """The user's calculations, then those of others the user opened by a link, each newest first."""
    states, opened = _all_states(), _opened(user)
    mine = [st for st in states if _owner(st) == user.uid]
    others = [st for st in states if _owner(st) != user.uid and _opened_by_link(st, opened)]
    names: dict[str, str] = {}
    return [_view(st, user, names) for st in mine[:LIST_MAX] + others[:LIST_MAX]]


@app.get("/api/jobs/{jid}")
def job(jid: str, user: auth.User = Depends(auth.current_user)):
    st = _view(_readable(jid, user), user)
    lp = jobs.folder(jid) / "log.txt"
    st["log"] = lp.read_text().splitlines()[-40:] if st["mine"] and lp.exists() else []
    st["ahead"] = launcher.ahead(jid)
    return st


class Sharing(BaseModel):
    shared: bool


@app.put("/api/jobs/{jid}/shared")
def share_job(jid: str, p: Sharing, user: auth.User = Depends(auth.current_user)):
    """Make a link to a finished calculation, or make it private again. Sharing an already shared one
    keeps its link; sharing it after making it private makes a new one, so the old link stays dead."""
    st = _owned(jid, user)
    if p.shared and st.get("status") != "done":
        raise HTTPException(409, "si può condividere solo un calcolo riuscito")
    key = (st.get("key") or secrets.token_urlsafe(KEY_BYTES)) if p.shared else None
    with replacing(jobs.folder(jid) / "sharing.json") as tmp:
        tmp.write_text(json.dumps({"shared": True, "key": key} if p.shared else {"shared": False}))
    st["shared"], st["key"] = p.shared, key
    _changed(jid)
    return _view(st, user)


class Opening(BaseModel):
    key: str = Field(..., max_length=64)


@app.post("/api/jobs/{jid}/open")
def open_job(request: Request, jid: str, p: Opening, user: auth.User = Depends(auth.current_user)):
    """Open a sharing link: from then on the calculation is in the user's list, while it stays shared
    with that key. A wrong key gets the same answer as a calculation that does not exist."""
    return _view(_open(jid, p.key, user, request), user)


def _open(jid: str, key: str, user: auth.User, request: Request) -> dict:
    st = _state(jid)
    if _owner(st) != user.uid:
        if not (st.get("shared") and hmac.compare_digest(key.encode(), st["key"].encode())):
            raise HTTPException(404, "calcolo non trovato")
        _remember_opened(auth.remembered_user(request, user), jid, st["key"])
    return st


@app.delete("/api/jobs/{jid}")
def delete_job(jid: str, user: auth.User = Depends(auth.current_user)):
    st = _owned(jid, user)
    if st.get("status") in jobs.ACTIVE:
        raise HTTPException(409, "calcolo in corso")
    shutil.rmtree(jobs.folder(jid))
    _changed(jid)
    return {"ok": True}


# A report shows names written by other people. They are escaped, but should one slip through, the
# sandbox gives the page an origin of its own: its scripts cannot use the reader's session.
REPORT_HEADERS = {
    "Content-Security-Policy": "sandbox allow-scripts allow-popups allow-popups-to-escape-sandbox",
    "Cache-Control": "private, no-cache",      # a report made private again must not stay around
    "X-Robots-Tag": "noindex",
}


# reports made before 2026-12-25 load the map library from a CDN: it is put in when they are read
CDN_LEAFLET = '<script src="https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.min.js"></script>'


def _own_leaflet(body: str) -> str:
    if CDN_LEAFLET not in body:
        return body
    return body.replace(CDN_LEAFLET, f"<script>{(WEB / 'leaflet-1.9.4.js').read_text()}</script>", 1)


def _bar(text: str, href: str = "", button: str = "") -> str:
    """Bar on top of a report. Plain link, no script: the report is sandboxed. The colours are the report's
    own variables, with fallbacks."""
    link = (f'<a href="{html.escape(href)}" style="padding:6px 14px;border-radius:6px;'
            'background:var(--accent,#c41e2a);color:var(--accent-ink,#fff);text-decoration:none;font-weight:600">'
            f'{button}</a>') if href else ""
    return ('<div style="display:flex;flex-wrap:wrap;gap:8px 16px;align-items:center;justify-content:center;'
            'margin:0 0 20px;padding:10px 16px;text-align:center;background:var(--surface,#fbfbf8);'
            'color:var(--fg,#1c241f);border:1px solid var(--line,#d3d9d0);border-radius:8px;'
            f'font:500 .95rem/1.35 var(--f-body,system-ui,sans-serif)"><span>{text}</span>{link}</div>')


def _old_notice(st: dict, mine: bool) -> str:
    """A plan made in winter is often carried out in summer: say that the network may have changed."""
    try:
        made = datetime.fromisoformat(st["created"])
    except (KeyError, TypeError, ValueError):
        return ""
    if datetime.now() - made < timedelta(days=OLD_REPORT_DAYS):
        return ""
    text = (f"Questo calcolo è del {made:%d/%m/%Y}: da allora i repeater possono essere cambiati. "
            "Prima di andare sul posto conviene rifarlo.")
    return _bar(text, f"/?rifai={st['id']}", "Rifai il calcolo") if mine else _bar(text)


def _invite(jid: str) -> str:
    """Bar on top of a report opened by a sharing link: most who open one stop there, so it offers to run
    the same calculation towards a point of their own."""
    return _bar("Ti hanno condiviso questo calcolo. Vuoi sapere come collegare un punto tuo?", f"/?riusa={jid}",
                "Prova con il tuo punto")


@app.get("/r/{jid}", response_class=HTMLResponse)
def report(jid: str, scarica: bool = False, user: auth.User = Depends(auth.current_user)):
    """The report, or with ``scarica`` a file to keep: without the bars, whose links work only here."""
    st = _readable(jid, user)
    body = jobs.read_report(jid)
    if body is None:
        raise HTTPException(404, "report non ancora pronto")
    body, headers, mine = _own_leaflet(body), dict(REPORT_HEADERS), _owner(st) == user.uid
    if scarica:
        headers["Content-Disposition"] = f'attachment; filename="meshcore-{(st.get("created") or "")[:10]}-{jid}.html"'
    else:
        body = _old_notice(st, mine) + ("" if mine else _invite(jid)) + body
    # the template is an artifact fragment: give it a document skeleton when served directly
    return HTMLResponse('<!doctype html><html lang="it"><head><meta charset="utf-8">'
                        '<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">'
                        '</head><body>' + body + '</body></html>', headers=headers)


@app.get("/api/jobs/{jid}/params")
def job_params(jid: str, user: auth.User = Depends(auth.current_user)):
    _readable(jid, user)
    p = jobs.folder(jid) / "params.json"
    if not p.exists():
        raise HTTPException(404)
    return json.loads(p.read_text())
