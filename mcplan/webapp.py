"""Web app (single user, LAN): pick a target on the map, run the planner as a background job, view the report.

Run: uvicorn mcplan.webapp:app --host 0.0.0.0 --port 8099
Jobs are processed one at a time (RAM on mussu2) and persisted under out/jobs/<id>/.
"""
from __future__ import annotations

import json
import math
import queue
import threading
import time
import traceback
import uuid
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel, Field, model_validator

from .antennas import resolve as resolve_antenna
from . import ENGINE_VERSION
from . import nodes as nodes_mod
from . import report as report_mod
from . import search as search_mod

ROOT = Path(__file__).resolve().parent.parent
JOBS = ROOT / "out" / "jobs"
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
# margin around departure and arrival for the existing network (~30 km; 1.4x in longitude at 45 N)
NETWORK_PAD_DEG = 0.3
WEB = Path(__file__).with_name("web")
# coordinates accepted: Europe, where the MeshCore EU preset (869.618 MHz) applies
LAT_RANGE, LON_RANGE = (34.0, 72.0), (-25.0, 45.0)

app = FastAPI(title="MeshCore planner")
_q: "queue.Queue[str]" = queue.Queue()
_lock = threading.Lock()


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
            km = search_mod._km(SimpleNamespace(lat=self.source.lat, lon=self.source.lon),
                                SimpleNamespace(lat=self.lat, lon=self.lon))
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
        "gap": {"bbox": gap, "auto": {"pad_km": p.radius_km}},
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
def _jdir(jid: str) -> Path:
    if not jid.isalnum():
        raise HTTPException(404)
    return JOBS / jid


def _with_source(st: dict, d: Path) -> dict:
    """Fill the departure name of jobs saved before it was stored in the state."""
    if "source" not in st:
        try:
            st["source"] = (json.loads((d / "params.json").read_text()).get("source") or {}).get("name")
        except (OSError, ValueError):
            st["source"] = None
    return st


def _state(jid: str) -> dict:
    p = _jdir(jid) / "state.json"
    if not p.exists():
        raise HTTPException(404, "calcolo non trovato")
    return _with_source(json.loads(p.read_text()), p.parent)


def _save(jid: str, **kw) -> dict:
    with _lock:
        p = _jdir(jid) / "state.json"
        st = json.loads(p.read_text()) if p.exists() else {}
        st.update(kw)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(st, ensure_ascii=False))
        tmp.replace(p)
        return st


def _log(jid: str, msg: str):
    with _lock:
        with open(_jdir(jid) / "log.txt", "a") as f:
            f.write(f"{datetime.now():%H:%M:%S} {msg}\n")


def _worker():
    while True:
        jid = _q.get()
        t0 = time.time()
        try:
            _save(jid, status="running", started=datetime.now().isoformat(timespec="seconds"),
                  engine=ENGINE_VERSION)
            cfg = json.loads((_jdir(jid) / "config.json").read_text())
            data = report_mod.build(cfg, log=lambda m: _log(jid, str(m)))
            report_mod.render(data, _jdir(jid) / "report.html")
            c1 = data["chains"][0]
            summary = {"new": c1["new"], "worst": c1["worst"], "verdict": c1["worstVerdict"],
                       "covered": data["coverage"]["covered"], "solid": data["coverage"]["solid"],
                       "proven": c1["proven"], "robust": c1.get("robust", False),
                       "route": " → ".join(report_mod.place_label(data["sites"][k]) for k in c1["nodes"])}
            _save(jid, status="done", seconds=round(time.time() - t0), summary=summary)
        except report_mod.NoChain as e:
            _log(jid, str(e))
            _save(jid, status="nochain", error=str(e), seconds=round(time.time() - t0))
        except search_mod.MemoryLimit as e:   # stopped before the kernel kills the container
            _log(jid, str(e))
            _save(jid, status="error", error=str(e), seconds=round(time.time() - t0))
        except Exception as e:  # keep the worker alive
            _log(jid, traceback.format_exc())
            _save(jid, status="error", error=f"{type(e).__name__}: {e}", seconds=round(time.time() - t0))
        finally:
            _q.task_done()


@app.on_event("startup")
def _startup():
    JOBS.mkdir(parents=True, exist_ok=True)
    for d in JOBS.iterdir():  # jobs interrupted by a restart
        try:
            st = json.loads((d / "state.json").read_text())
            if st.get("status") in ("queued", "running"):
                _save(d.name, status="error", error="interrotto da un riavvio del servizio")
        except Exception:
            pass
    threading.Thread(target=_worker, daemon=True).start()
    threading.Thread(target=_analyzer_refresher, daemon=True).start()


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
def index():
    return (WEB / "index.html").read_text().replace("__ENGINE__", ENGINE_VERSION)


@app.get("/api/repeaters")
def repeaters(s: float, w: float, n: float, e: float):
    if (n - s) * (e - w) > 9:
        return []
    out = []
    for r in nodes_mod.repeaters((s, w, n, e),
                                 include_freshness={"active", "dormant", "unknown"}):
        out.append({"key": r["public_key"][:16], "name": r["adv_name"].replace("�", ""),
                    "lat": r["adv_lat"], "lon": r["adv_lon"],
                    "freshness": r["freshness"], "last": r["last_heard"][:10]})
    return out[:2000]


@app.post("/api/jobs")
def create_job(p: JobParams):
    jid = uuid.uuid4().hex[:10]
    d = _jdir(jid)
    d.mkdir(parents=True)
    (d / "params.json").write_text(p.model_dump_json())
    (d / "config.json").write_text(json.dumps(make_cfg(p), ensure_ascii=False, indent=1))
    _save(jid, id=jid, status="queued", name=p.name, source=p.source.name if p.source else None,
          lat=p.lat, lon=p.lon, discreet=p.discreet, created=datetime.now().isoformat(timespec="seconds"))
    _q.put(jid)
    return {"id": jid}


@app.get("/api/jobs")
def list_jobs():
    out = []
    for d in sorted(JOBS.glob("*/state.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:50]:
        try:
            out.append(_with_source(json.loads(d.read_text()), d.parent))
        except Exception:
            pass
    return out


@app.get("/api/jobs/{jid}")
def job(jid: str):
    st = _state(jid)
    lp = _jdir(jid) / "log.txt"
    st["log"] = lp.read_text().splitlines()[-40:] if lp.exists() else []
    st["queue_len"] = _q.qsize()
    return st


@app.delete("/api/jobs/{jid}")
def delete_job(jid: str):
    st = _state(jid)
    if st.get("status") in ("queued", "running"):
        raise HTTPException(409, "calcolo in corso")
    import shutil
    shutil.rmtree(_jdir(jid))
    return {"ok": True}


@app.get("/r/{jid}", response_class=HTMLResponse)
def report(jid: str):
    p = _jdir(jid) / "report.html"
    if not p.exists():
        raise HTTPException(404, "report non ancora pronto")
    body = p.read_text()
    # the template is an artifact fragment: give it a document skeleton when served directly
    return ('<!doctype html><html lang="it"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">'
            '</head><body>' + body + '</body></html>')


@app.get("/api/jobs/{jid}/params")
def job_params(jid: str):
    p = _jdir(jid) / "params.json"
    if not p.exists():
        raise HTTPException(404)
    return json.loads(p.read_text())
