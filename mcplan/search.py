"""Find chains from a configured source or the backbone to a target.

Ranking: lexicographic, see ChainScore. First key: new nodes plus the weak model-only hops that tie
the anchor to the verified network, each counted as a node (dormant repeaters count as 0 but are
reported); then worst-link class, dormant repeaters, weak predicted hops, ..., walking time, margins.
"""
from __future__ import annotations

import argparse
import heapq
import json
import math
import os
import time
import tomllib
from collections import deque
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import NamedTuple
from pathlib import Path
from types import SimpleNamespace

from . import ENGINE_VERSION, access
from . import candidates as cand_mod
from . import nodes as nodes_mod
from . import rf as rf_mod
from .link import Radio, Station, analyze, verdict
from .observed import bot_time

ROOT = Path(__file__).resolve().parent.parent
CLASS_RANK = {"reliable": 0, "marginal": 1, "no": 2}


BOT_RECENT_DAYS = 7.0   # bot evidence counts only if the bot heard the repeater this recently
BOT_STALE_DAYS = 2.0    # the bot records something every few hours, and the cloud gets its data once a day
# A model-only hop between the anchor and the verified network is a node we may have to install if
# it fails: below this margin it costs PREDICTED_HOP_COST new nodes in the ranking ([backbone]
# predicted_hop_strong_db / predicted_hop_cost). Bot pairs within 60 km were seen adjacent 42% of
# the time at 10-20 dB, 54% at 20-30 dB and 77% above 30 dB
# (data/calibration_negatives_2026-12-06.txt, weak negatives: lower bounds).
PREDICTED_HOP_STRONG_DB = 30.0
# Far from the bot, a repeater the MeshCore Italia analyzer heard on MIN_DAYS of the last 7 days is
# verified too ([backbone] proven_from_analyzer, analyzer_min_bot_km). Closer than this to a
# repeater the bot verifies, only the bot counts: the bot defines *our* network, and the South Tyrol
# cluster it does not hear regularly lies 31-93 km from the nearest bot-verified repeater (2026-12-10).
ANALYZER_MIN_BOT_KM = 100.0
PREDICTED_HOP_COST = 1.0
# A point endpoint with no hardware of its own is a low companion (handheld, or a node by a window),
# not a rooftop station: antenna 1.5 m above the DSM and no radius in which it clears local obstacles.
COMPANION_HW = {"tx_dbm": 22.0, "ant_dbi": 2.0, "loss_db": 0.5, "h_agl": 1.5, "clutter_r_m": 0.0,
                "position_uncertainty_m": 15.0, "ant_preset": "custom", "ant_source_type": "assumed",
                "ant_source": "companion palmare (ipotesi)"}
WORLD = (-90.0, -180.0, 90.0, 180.0)


@dataclass
class Node:
    key: str
    name: str
    lat: float
    lon: float
    role: str                 # backbone / existing / dormant / new / source / target
    station: Station
    site: object = None       # candidates.Site for new nodes
    info: dict = None


def _km(a, b):
    p1, p2 = math.radians(a.lat), math.radians(b.lat)
    dl = math.radians(b.lon - a.lon)
    return 6371 * 2 * math.asin(math.sqrt(math.sin((p2 - p1) / 2) ** 2
                                          + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2))


def bearing(a, b) -> float:
    p1, p2 = math.radians(a.lat), math.radians(b.lat)
    dl = math.radians(b.lon - a.lon)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(y, x)) + 360) % 360


def _in_sector(brg, sector):
    lo, hi = sector
    return lo <= brg <= hi if lo <= hi else (brg >= lo or brg <= hi)


def _station(name, lat, lon, hw: dict, **kw) -> Station:
    extra = {"antenna_source_type": hw.get("ant_source_type", "assumed"),
             "antenna_source": hw.get("ant_source", "non specificata"),
             "antenna_preset": hw.get("ant_preset", "custom"),
             "antenna_note": hw.get("ant_note", "")}
    extra.update(kw.pop("extra", {}))
    for key in ("clutter_r_m", "ant_beamwidth_deg", "ant_tilt_deg", "position_uncertainty_m",
                "micrositing_radius_m"):
        if key in hw:
            kw.setdefault(key, hw[key])
    return Station(name, lat, lon, kw.pop("h_agl", hw["h_agl"]), hw["tx_dbm"], hw["ant_dbi"],
                   hw["loss_db"], extra=extra, **kw)


class Link(NamedTuple):
    """What the search keeps of a link: the Bullington margin in the worst direction, the length and
    the Fresnel clearance, all symmetric, so one object serves both directions. About 0.3 KB per pair
    of sites in the search dictionary instead of 2.6 KB for two full LinkResult; the full result is
    recomputed only for the chains shown (compute_links(full=True))."""
    margin: float
    dist_km: float
    min_fresnel_ratio: float
    # True: only the quick check ran (analyze stride=COARSE_STRIDE) and found the link below the
    # required margin; ``margin`` is then an upper bound of the full one, not its value
    coarse: bool = False

    @property
    def margin_db(self) -> dict:
        return {"bull": self.margin}


# Quick check of a link: every COARSE_STRIDE-th sample of the 30 m profile (~200 m), about a third of
# the full calculation. Its Bullington margin is an upper bound of the full one (link.analyze), so a
# link it finds below the required margin minus COARSE_EPS_DB (rounding only) is below with every
# sample too: the decision is the same, the full profile is computed only for links that may pass.
COARSE_STRIDE = 7
COARSE_EPS_DB = 0.05
COARSE_MIN_KM = 2.0     # shorter links have too few samples to thin out


def _analyze_pair(args):
    a, b, reject_below = args
    if reject_below is not None and _km(a, b) > COARSE_MIN_KM:
        r = analyze(a.station, b.station, Radio(), with_itm=False, stride=COARSE_STRIDE)
        if r.margin_db["bull"] < reject_below - COARSE_EPS_DB:
            return a.key, b.key, Link(float(r.margin_db["bull"]), float(r.dist_km),
                                      float(r.min_fresnel_ratio), True)
    r = analyze(a.station, b.station, Radio(), with_itm=False)
    return a.key, b.key, Link(float(r.margin_db["bull"]), float(r.dist_km), float(r.min_fresnel_ratio))


def _analyze_pair_full(args):
    a, b = args
    return a.key, b.key, analyze(a.station, b.station, Radio(), with_itm=False)


class MemoryLimit(RuntimeError):
    """The calculation stopped before the kernel kills it for lack of memory."""


# Stop the calculation past this share of the memory limit: the container (mem_limit 2g) or
# MCPLAN_MEM_LIMIT_MB. Without a limit there is no check.
MEMORY_STOP_FRACTION = 0.85


def _cgroup_dir() -> Path | None:
    try:
        rel = Path("/proc/self/cgroup").read_text().strip().splitlines()[0].split(":", 2)[2]
    except (OSError, IndexError):
        return None
    d = Path("/sys/fs/cgroup") / rel.lstrip("/")
    return d if (d / "memory.max").exists() else None


def _tree_rss() -> int:
    """Anonymous resident memory of this process and its children (the link workers), in bytes.
    File pages (the DEM tiles mapped by every worker) are shared and reclaimable: not counted."""
    pids, total = [os.getpid()], 0
    while pids:
        pid = pids.pop()
        try:
            status = Path(f"/proc/{pid}/status").read_text()
            total += int(status.split("RssAnon:")[1].split()[0]) * 1024
            for task in Path(f"/proc/{pid}/task").iterdir():
                pids += [int(c) for c in (task / "children").read_text().split()]
        except (OSError, ValueError, IndexError):
            continue
    return total


def memory_state() -> tuple[int, int] | None:
    """(bytes in use, limit) or None without a limit. In use: anonymous memory of the cgroup (page
    cache is reclaimable and does not trigger the OOM killer), or the RSS of this process and its
    workers when the limit comes from MCPLAN_MEM_LIMIT_MB."""
    env = os.environ.get("MCPLAN_MEM_LIMIT_MB")
    if env:
        return _tree_rss(), int(float(env) * 2 ** 20)
    d = _cgroup_dir()
    if d is None:
        return None
    try:
        limit = (d / "memory.max").read_text().strip()
        if limit == "max":
            return None
        stat = dict(line.split() for line in (d / "memory.stat").read_text().splitlines())
        return int(stat["anon"]), int(limit)
    except (OSError, KeyError, ValueError):
        return None


def check_memory(stage: str) -> None:
    """Raise MemoryLimit when the calculation nears the memory limit (MEMORY_STOP_FRACTION)."""
    st = memory_state()
    if st and st[0] > MEMORY_STOP_FRACTION * st[1]:
        raise MemoryLimit(f"Calcolo fermato per memoria insufficiente ({st[0] / 2 ** 30:.1f} GB usati su "
                          f"{st[1] / 2 ** 30:.1f} GB) durante: {stage}. Riduci il numero di nodi nuovi, il "
                          "raggio o la distanza fra partenza e arrivo")


MAP_EXTRA = {"position_source": "mappa pubblica MeshCore", "position_source_type": "declared",
             "height_source": "valore standard", "height_source_type": "assumed"}


def _endpoint(cfg, role, window=None):
    """Departure or arrival: a repeater of the public map (``repeater`` = public key prefix) or a
    point. A point with no ``hardware`` is a low companion (COMPANION_HW).

    ``info["endpoint"]`` says which: "repeater", "companion" (no hardware, or ``companion = true``)
    or "point" (a station with its own hardware, e.g. a solar node on a terrace)."""
    spec = cfg[role]
    if spec.get("repeater"):
        return _repeater_endpoint(cfg, role, spec, window)
    name, lat, lon = spec["name"], spec["lat"], spec["lon"]
    hw = endpoint_hw(cfg, role)
    companion = bool(spec.get("companion", hw is COMPANION_HW))
    station = _station(
        name, lat, lon, hw, h_agl=spec.get("h_agl", hw["h_agl"]),
        clutter_r_m=spec.get("clutter_r_m", hw.get("clutter_r_m") if role == "source" or companion
                             else None),
        position_uncertainty_m=spec.get("position_uncertainty_m", hw.get("position_uncertainty_m", 0)),
        extra={"position_source": "coordinate inserite dall’utente",
               "position_source_type": "declared",
               "height_source": "inserita dall’utente",
               "height_source_type": "declared"},
    )
    return Node(role, name, lat, lon, role, station,
                info={"endpoint": "companion" if companion else "point"})


def endpoint_hw(cfg, role) -> dict:
    """Hardware profile of an endpoint: the existing-repeater one for a mapped repeater, the
    scenario's ``hardware`` entry, or COMPANION_HW when the point names none."""
    spec = cfg[role]
    if spec.get("repeater"):
        return cfg["hardware"]["existing"]
    hw_name = spec.get("hardware", "companion")
    hw = cfg.get("hardware", {}).get(hw_name) or (COMPANION_HW if hw_name == "companion" else None)
    if hw is None:
        raise KeyError(f"hardware '{hw_name}' non definito per {role}")
    return hw


def _repeater_endpoint(cfg, role, spec, window):
    want = str(spec["repeater"]).lower()
    found = [n for n in nodes_mod.repeaters(WORLD, window=window)
             if n["public_key"].lower().startswith(want)]
    what = "partenza" if role == "source" else "arrivo"
    if len(found) != 1:
        raise ValueError(f"Repeater di {what} '{spec['repeater']}' "
                         + ("non trovato sulla mappa MeshCore" if not found else "ambiguo: usare più cifre"))
    n = found[0]
    name = spec.get("name") or n["adv_name"]
    st = _station(name, n["adv_lat"], n["adv_lon"], cfg["hardware"]["existing"], extra=dict(MAP_EXTRA))
    return Node(role, name, n["adv_lat"], n["adv_lon"], role, st, info=dict(n, endpoint="repeater"))


AUTO_BACKBONE_MAX_KM = 150.0   # a verified network farther than this is not the one to start from


ANALYZER_NO_ACTIVITY = ("dati dell'analyzer MeshCore Italia non disponibili o vuoti: nessun repeater lontano "
                        "dal bot è verificato dall'analyzer")


def analyzer_activity(log=None, problems: list | None = None) -> dict[str, dict]:
    """Repeaters heard by the MeshCore Italia analyzer (analyzer.activity), refreshed once a day."""
    try:
        from . import analyzer
        act = analyzer.activity(analyzer.refresh(log=log))
    except Exception as e:
        _evidence_problem(problems, ANALYZER_NO_ACTIVITY, e)
        return {}
    if not act:
        _evidence_problem(problems, ANALYZER_NO_ACTIVITY)
    return act


def analyzer_verified(act: dict | None, now: datetime, recent_days: float = BOT_RECENT_DAYS) -> bool:
    """True when the analyzer heard a repeater on at least MIN_DAYS distinct days of the window
    and within ``recent_days`` (the bot's rule, with days instead of advert paths)."""
    from .negatives import MIN_DAYS
    t = nodes_mod._parse_time((act or {}).get("last"))
    return (t is not None and (now - t).total_seconds() <= recent_days * 86400
            and act.get("days", 0) >= MIN_DAYS)


def verification(cfg, activity, an_activity, now, recent_days):
    """Evidence labels of a map repeater (a dict with public_key, adv_name, adv_lat, adv_lon):
    "lista" (``[backbone].proven``), "bot" (well observed by the bot) and "analyzer" (heard
    regularly by the analyzer, farther than ``analyzer_min_bot_km`` from any bot-verified repeater)."""
    bb = cfg.get("backbone", {})
    names = [p.lower() for p in bb.get("proven", [])]
    min_bot_km = float(bb.get("analyzer_min_bot_km", ANALYZER_MIN_BOT_KM))
    pt = lambda n: SimpleNamespace(lat=n["adv_lat"], lon=n["adv_lon"])   # noqa: E731

    def by_bot(n):
        info = bot_info(activity.get(n["public_key"][:8]), now, recent_days)
        return well_observed(info["bot_paths"], info["bot_days"], info["bot_recent"])

    bot_pts = [pt(n) for n in nodes_mod.repeaters(WORLD) if by_bot(n)] if an_activity else []

    def by_analyzer(n):
        if not analyzer_verified(an_activity.get(n["public_key"][:8]), now, recent_days):
            return False
        p = pt(n)
        return all(_km(p, b) > min_bot_km for b in bot_pts)

    def sources(n) -> list[str]:
        return [lab for lab, ok in (("lista", lambda: any(n["adv_name"].lower().startswith(p) for p in names)),
                                    ("bot", lambda: by_bot(n)), ("analyzer", lambda: by_analyzer(n))) if ok()]
    return sources


def auto_backbone_bbox(cfg, target, activity, now, recent_days, log=None, an_activity=None) -> list[float]:
    """Area of the verified network for an arrival anywhere (``[backbone].auto``): the box around
    the arrival and the nearest verified repeater (bot, analyzer or ``proven`` list, see
    verification), widened by ``pad_deg`` (in longitude scaled by latitude), joined with ``[gap].bbox``."""
    bb = cfg["backbone"]
    pad = float(bb["auto"].get("pad_deg", 0.3))
    sources = verification(cfg, activity, an_activity or {}, now, recent_days)
    seeds = [n for n in nodes_mod.repeaters(WORLD, window=cfg.get("freshness", {})) if sources(n)]
    if not seeds:
        raise ValueError("Nessun repeater verificato (meshcore-bot, analyzer MeshCore Italia o lista): "
                         "scegli come partenza un repeater che il tuo nodo raggiunge")
    pt = lambda n: SimpleNamespace(lat=n["adv_lat"], lon=n["adv_lon"])   # noqa: E731
    near = min(seeds, key=lambda n: _km(pt(n), target))
    far = float(bb["auto"].get("max_km", AUTO_BACKBONE_MAX_KM))
    if _km(pt(near), target) > far:
        raise ValueError(f"Il repeater verificato più vicino ({near['adv_name']}) è a "
                         f"{_km(pt(near), target):.0f} km dall'arrivo, oltre {far:.0f} km: scegli come "
                         "partenza un repeater che il tuo nodo raggiunge")
    if log:
        log(f"repeater verificato più vicino all'arrivo: {near['adv_name']} "
            f"({_km(pt(near), target):.0f} km)")
    la0, la1 = sorted((near["adv_lat"], target.lat))
    lo0, lo1 = sorted((near["adv_lon"], target.lon))
    dlon = pad / math.cos(math.radians((la0 + la1) / 2))
    gap = cfg["gap"]["bbox"]
    return [min(gap[0], la0 - pad), min(gap[1], lo0 - dlon), max(gap[2], la1 + pad), max(gap[3], lo1 + dlon)]


def endpoint_kind(n) -> str | None:
    return (n.info or {}).get("endpoint") if n is not None else None


def load_nodes(cfg, log=None, with_sites: bool = True, problems: list | None = None):
    """Endpoints, existing network, reusable repeaters and (``with_sites``) the new candidate sites.

    Returns (target, backbone, reusable, new). With a departure (``[source]``) the backbone is the
    departure plus every active repeater of ``[network].bbox`` (default ``[gap].bbox``): only the
    departure is verified, and connected_backbone keeps what it reaches. Missing bot or
    analyzer data is reported in ``problems`` (see _evidence_problem)."""
    hw = cfg["hardware"]
    freshness_window = cfg.get("freshness", {})
    target = _endpoint(cfg, "target", freshness_window)
    source = _endpoint(cfg, "source", freshness_window) if "source" in cfg else None
    if source and _km(source, target) == 0:
        raise ValueError("Partenza e arrivo devono avere coordinate diverse")
    bb = {} if source else cfg["backbone"]
    # a repeater is verified by the bot only when its packets reach the bot regularly (a single
    # packet relayed through it, e.g. a far island bridged once by a 150 km hop, is not enough)
    # and recently: one that went silent keeps its past paths but is no longer trusted
    bot_cfg = cfg.get("backbone", {})
    use_bot = bot_cfg.get("proven_from_bot", True)
    recent_days = float(bot_cfg.get("bot_recent_days", BOT_RECENT_DAYS))
    activity = bot_activity(problems) if use_bot else {}
    # far from the bot, the analyzer's daily node list verifies repeaters too (only without a
    # departure: with one, the departure is the only verified node)
    use_an = not source and bot_cfg.get("proven_from_analyzer", True)
    an_act = analyzer_activity(log, problems) if use_an else {}
    now = datetime.now(timezone.utc)

    def refreshed(n):
        return bot_refresh(n, activity.get(n["public_key"][:8]), freshness_window, now)

    def map_node(n, role, **info):
        return Node(n["public_key"][:8], n["adv_name"], n["adv_lat"], n["adv_lon"], role,
                    _station(n["adv_name"], n["adv_lat"], n["adv_lon"], hw["existing"],
                             extra=dict(MAP_EXTRA)), info=dict(n, **info))

    # endpoints that are mapped repeaters are not also network nodes or relays
    taken = {n.info["public_key"][:8] for n in (source, target) if endpoint_kind(n) == "repeater"}
    endpoints = {(n.lat, n.lon) for n in (source, target) if n is not None}

    def is_endpoint(n):
        return n["public_key"][:8] in taken or (source and (n["adv_lat"], n["adv_lon"]) in endpoints)

    for n in (source, target):
        if endpoint_kind(n) == "repeater":
            n.info.update(bot_info(activity.get(n.info["public_key"][:8]), now, recent_days))
    backbone = []
    if source:
        # the departure is the only verified node: its network is what it reaches (connected_backbone)
        src = ["utente"] if endpoint_kind(source) == "repeater" else ["partenza"]
        source.info.update(proven=True, proven_src=src)
        backbone.append(source)
        net = cfg.get("network", {}).get("bbox", cfg["gap"]["bbox"])
        for n in map(refreshed, nodes_mod.repeaters(tuple(net), window=freshness_window)):
            if n["freshness"] == "active" and not is_endpoint(n):
                backbone.append(map_node(n, "backbone", proven=False))
    else:
        if bb.get("auto") is not None:
            bb = dict(bb, bbox=auto_backbone_bbox(cfg, target, activity, now, recent_days, log, an_act))
        for n in map(refreshed, nodes_mod.repeaters(tuple(bb["bbox"]), window=freshness_window)):
            if n["freshness"] in bb["freshness"] and not is_endpoint(n):
                backbone.append(map_node(n, "backbone"))
        sources = verification(dict(cfg, backbone=bb), activity, an_act, now, recent_days)
        for n in backbone:
            n.info.update(bot_info(activity.get(n.key), now, recent_days))
            if n.key in an_act:
                n.info.update(analyzer_days=an_act[n.key]["days"], analyzer_last=an_act[n.key]["last"][:10])
            src = sources(n.info)
            n.info["proven"] = bool(src)
            n.info["proven_src"] = src
    bbk = {n.key for n in backbone}
    gap = cfg["gap"]["bbox"]
    reusable = []
    for n in map(refreshed, nodes_mod.repeaters(tuple(gap), window=freshness_window)):
        if n["public_key"][:8] in bbk or is_endpoint(n):
            continue
        if n["freshness"] in ("active", "dormant", "unknown"):
            role = "backbone" if n["freshness"] == "active" else "dormant"
            (backbone if role == "backbone" else reusable).append(map_node(n, role, proven=False))
    if use_bot:
        for n in backbone + reusable:
            if "bot_paths" not in n.info:
                n.info.update(bot_info(activity.get(n.key), now, recent_days))
    new = new_sites(cfg, endpoints if source else set(), log) if with_sites else []
    return target, backbone, reusable, new


def new_sites(cfg, endpoints=frozenset(), log=None, area=None) -> list[Node]:
    """Candidate sites for new repeaters in ``[gap].bbox`` (or in ``area`` = (tiles, keep), see
    ribbon) that pass the access, canopy, RF and discreet rules (OSM and DEM: the slow part of a new
    area, cached per tile)."""
    hw = cfg["hardware"]
    gap = cfg["gap"]["bbox"]
    c = cfg["constraints"]
    disc = cfg.get("discreet", {})
    rf_cfg = dict(cfg.get("rf", {}))
    rf_cfg["known"] = known_transmitters() + list(rf_cfg.get("known", []))
    filtered = bool(hw.get("p1pro", {}).get("rx_filter", False))
    tiles, keep = area or (None, None)
    sites = cand_mod.build(tuple(gap), c["max_sac"], with_dem_points=disc.get("dem_points", False), log=log,
                           known_tx=rf_cfg.get("known", []), tiles=tiles, keep=keep)
    new, rf_excluded = [], 0
    for s in sites:
        if (s.lat, s.lon) in endpoints:
            continue
        if s.walk_min > c["max_walk_min"] or s.offtrail_m > c["max_offtrail_m"]:
            continue
        if s.tree_frac > c.get("max_tree_frac", 1.0) and s.kind not in ("comm_tower", "mast"):
            continue   # antenna cannot clear the canopy
        s.rf_risk = rf_mod.risk(s.rf_near, rf_cfg, filtered)
        if s.rf_risk and rf_cfg.get("exclude", False):
            rf_excluded += 1
            continue
        s.hard = access.hard_access(s.approach)
        s.not_discreet = discreet_issues(s, disc)
        if disc.get("enabled") and s.not_discreet:
            continue
        pos_source = "cima nel modello del terreno Copernicus GLO-30" if s.kind == "dem_point" else "oggetto OpenStreetMap"
        new.append(Node(s.id, s.label(), s.lat, s.lon, "new",
                        _station(s.label(), s.lat, s.lon, hw["p1pro"],
                                 extra={"position_source": pos_source,
                                        "position_source_type": "dataset",
                                        "height_source": "configurazione hardware",
                                        "height_source_type": "assumed"}), site=s))
    if rf_excluded and log:
        log(f"siti esclusi perché troppo vicini a trasmettitori: {rf_excluded}")
    return new


def discreet_issues(site, disc: dict) -> list[str]:
    """Why a site is not discreet: a structure, a protected area or infrastructure close by.

    The same criteria drive the hard filter (``[discreet].enabled``) and the soft preference
    (``[discreet].prefer``, on by default) that ranks discreet peaks and knolls first.
    """
    issues = []
    if site.kind not in disc.get("kinds", ["peak", "dem_point"]):
        issues.append("struttura esistente")
    if disc.get("exclude_protected", True) and site.protected:
        issues.append("area protetta")
    min_infra = disc.get("min_infra_m", 300)
    if site.kind in disc.get("kinds", ["peak", "dem_point"]) and site.infra_m < min_infra:
        issues.append(f"a {site.infra_m:.0f} m da rifugi, impianti o tralicci")
    return issues


def known_transmitters(path: Path | None = None) -> list[dict]:
    """Transmitter sites checked by hand (photos, visits), shared by every scenario and the web app."""
    path = path or ROOT / "config" / "transmitters.toml"
    if not path.exists():
        return []
    return list(tomllib.loads(path.read_text()).get("transmitter", []))


BOT_NO_ACTIVITY = ("dati del bot non disponibili o vuoti (percorsi degli advert): nessun repeater è "
                   "verificato dal bot")
BOT_STALE = ("dati del bot non aggiornati: dopo 7 giorni senza notizie un repeater non è più verificato dal "
             "bot, e le catene possono cambiare")
BOT_NO_PAIRS = ("dati del bot non disponibili o vuoti (repeater adiacenti): le tratte viste nei percorsi "
                "reali contano come solo previste")


def _map_stale(age_h: float) -> str:
    age = f"{age_h:.0f} ore" if age_h < 48 else f"{age_h / 24:.0f} giorni"
    return f"la mappa MeshCore non risponde: usata la copia dei repeater di {age} fa"


def _evidence_problem(problems: list | None, text: str, error: Exception | None = None) -> None:
    """Record as (text, reason) that a kind of evidence is missing. The calculation goes on
    without it, but may recommend other chains: the user has to know."""
    if problems is not None:
        problems.append((text, f"{type(error).__name__}: {error}" if error else "nessun dato utile"))


def bot_activity(problems: list | None = None) -> dict[str, tuple[int, int, str]]:
    """8-char key prefix -> (advert paths, distinct days, last seen) for repeaters seen by the bot."""
    try:
        from .negatives import observations
        obs = observations(nodes_mod.repeaters())
    except Exception as e:
        _evidence_problem(problems, BOT_NO_ACTIVITY, e)
        return {}
    if not obs.nodes:
        _evidence_problem(problems, BOT_NO_ACTIVITY)
    last = bot_time(obs.span[1])
    if obs.nodes and problems is not None and last is not None:
        age = (datetime.now(timezone.utc) - last).total_seconds() / 86400
        if age > BOT_STALE_DAYS:
            problems.append((BOT_STALE, f"ultimo ascolto {obs.span[1][:10]}, {age:.0f} giorni fa"))
    return {k[:8]: (a.rows, len(a.days), a.last) for k, a in obs.nodes.items()}


def bot_info(act: tuple | None, now: datetime, recent_days: float = BOT_RECENT_DAYS) -> dict:
    """Bot evidence fields for Node.info: paths, days, last sighting, recency, silence."""
    rows, days, last = act or (0, 0, "")
    t = bot_time(last)
    recent = t is not None and (now - t).total_seconds() <= recent_days * 86400
    info = {"bot_paths": rows, "bot_days": days, "bot_last": last[:16], "bot_recent": recent}
    if rows and not recent:
        info["bot_silent_since"] = last[:10]
    return info


def bot_refresh(n: dict, act: tuple | None, window, now: datetime) -> dict:
    """Map freshness, upgraded when the bot heard the repeater more recently than the map did."""
    t = bot_time(act[2]) if act else None
    heard = nodes_mod._parse_time(n.get("last_heard"))
    if t is None or (heard is not None and heard >= t):
        return n
    iso = t.isoformat(timespec="seconds").replace("+00:00", "Z")
    return dict(n, last_heard=iso, freshness=nodes_mod.freshness(iso, now=now, window=window),
                heard_by="bot")


def well_observed(rows: int, days: int, recent: bool) -> bool:
    """True when the bot saw a repeater in enough advert paths over enough distinct days, and
    heard it within the recency window (``recent``, see bot_info)."""
    from .negatives import MIN_DAYS, MIN_ROWS
    return recent and rows >= MIN_ROWS and days >= MIN_DAYS


def anchor_evidence(node) -> int:
    """Evidence for a chain's first node: 0 well observed by the bot (or, far from it, verified by
    the analyzer), 1 seen less often or silent, 2 never seen."""
    info = node.info or {}
    rows, days = info.get("bot_paths", 0), info.get("bot_days", 0)
    if well_observed(rows, days, info.get("bot_recent", False)) or "analyzer" in (info.get("proven_src") or []):
        return 0
    return 1 if rows > 0 else 2


# sightings that make a link "observed". Of the links seen once the model puts 42% below 0 dB, of those
# seen 10 times or more 20%: some are hash collisions or rare propagation (MESHCORE_ITALIA.md, P0.3)
OBSERVED_MIN_COUNT = 3


def observed_pairs(problems: list | None = None, min_count: int = OBSERVED_MIN_COUNT,
                   max_age_days: float | None = None, sightings: dict | None = None) -> set[frozenset]:
    """Repeater pairs (8-char key prefixes) seen adjacent in real packet paths by the bot, at least
    ``min_count`` times and last within ``max_age_days`` of the newest observation (not of now: a bot
    that is off must not make every link old). The others are left to the model's prediction.
    ``sightings`` is filled with what the bot saw of every pair, for the report: {"n": times,
    "dirs": 1 or 2 directions, "last": date}."""
    try:
        from .observed import edges
        es, _ = edges()
    except Exception as e:
        _evidence_problem(problems, BOT_NO_PAIRS, e)
        return set()
    if not es:
        _evidence_problem(problems, BOT_NO_PAIRS)
    if sightings is not None:
        sightings.update({frozenset((e["a"]["public_key"][:8], e["b"]["public_key"][:8])):
                          {"n": e["obs"], "dirs": len(e["directions"]), "last": (e["last"] or "")[:10]} for e in es})
    if max_age_days is not None:
        last = [bot_time(e["last"]) for e in es]
        newest = max((t for t in last if t is not None), default=None)
        es = [e for e, t in zip(es, last) if t is not None and (newest - t).total_seconds() <= max_age_days * 86400]
    return {frozenset((e["a"]["public_key"][:8], e["b"]["public_key"][:8])) for e in es if e["obs"] >= min_count}


def observed_keys(endpoints, problems: list | None = None, min_count: int = OBSERVED_MIN_COUNT,
                  max_age_days: float | None = None, sightings: dict | None = None) -> set[frozenset]:
    """observed_pairs() as node keys: a departure or arrival that is a mapped repeater has the key
    "source" or "target", so its pairs are added under that key too. The other arguments: as in observed_pairs()."""
    pairs = observed_pairs(problems, min_count, max_age_days, sightings)
    alias = {n.info["public_key"][:8]: n.key for n in endpoints if endpoint_kind(n) == "repeater"}
    if not alias:
        return pairs

    def renamed(p):
        keys = frozenset(alias.get(k, k) for k in p)
        return keys if keys != p and len(keys) == 2 else None

    if sightings:
        sightings.update({k: v for p, v in list(sightings.items()) if (k := renamed(p))})
    return set(pairs) | {k for p in pairs if (k := renamed(p))}


# A link seen in one direction only does not count as observed when the model puts it below this. 30% of the
# links seen one way are below 0 dB, 13% of those seen both ways: a rare long opening, or packets given
# to the wrong repeater (Mirano - Hathor, 96 km at -26 dB: 3 of its 4 packets came in one night, and 3 traces
# got no answer). How many different days a link was seen on does not tell them apart (PLAN.md, 2026-12-29)
ONE_WAY_MIN_DB = -10.0


def credible_pairs(obs: set, sightings: dict, nodes, min_db: float = ONE_WAY_MIN_DB, workers: int = 4) -> set:
    """``obs`` without the pairs of ``nodes`` seen in one direction only and predicted below ``min_db``."""
    by_key = {n.key: n for n in nodes}
    check = []
    for p in obs:
        a, b = (by_key.get(k) for k in sorted(p))
        if a and b and sightings.get(p, {}).get("dirs") == 1 and _km(a, b) > 0:
            check.append((a, b))
    margins = compute_links(check, workers, reject_below=min_db)
    return obs - {frozenset((a.key, b.key)) for a, b in check if margins[(a.key, b.key)].margin < min_db}


def _companion(n) -> bool:
    """A departure or arrival that is not a repeater: its links are the user's, not the network's."""
    return endpoint_kind(n) in ("companion", "point")


def connected_backbone(backbone, maxkm, workers=4, log=print, min_margin_db=10.0,
                       strong_db=PREDICTED_HOP_STRONG_DB, *, observed=None, L=None, pair_ok=None,
                       seeds=None, reach_key: str = "reach"):
    """Keep only backbone repeaters reachable from the proven ones, each tied to them by its best path.

    An active repeater on the map is not necessarily part of *our* network (e.g. a separate
    South Tyrol cluster). Edges: pairs seen adjacent by the bot (``observed``, default
    observed_pairs()), and predicted links with at least ``min_margin_db`` between nodes within
    ``maxkm`` (same criterion as the chains) that ``pair_ok`` accepts. Each kept repeater records in
    info["reach"] its path to the proven seeds with, in this order, the fewest weak model-only hops
    (below ``strong_db``: chain_score counts each as a new node), the fewest model-only hops, the
    fewest hops and the strongest weakest predicted hop.

    A seed that is not a repeater (a departure point: a companion or a station of the user) reaches
    the network through its own predicted links: they are recorded with ``endpoint`` and count as
    plain hops, not as model-only hops of the network, since every chain from that departure has one.
    Links computed here are added to ``L`` when given. ``seeds`` (default: the proven nodes) and
    ``reach_key`` let the same search build the arrival's network: seeded by the arrival, recorded
    in info["reach_b"]. Returns (kept, dropped).
    """
    seeds = [b for b in backbone if b.info.get("proven")] if seeds is None else list(seeds)
    seed_keys = {b.key for b in seeds}
    if not seeds:
        log("ATTENZIONE: nessun repeater verificato nel backbone, connettività non controllata")
        return backbone, []
    obs = observed_pairs() if observed is None else observed
    L = {} if L is None else L
    by_key = {b.key: b for b in backbone}
    adj: dict[str, list] = {b.key: [] for b in backbone}   # key -> [(neighbour, margin or None, endpoint)]
    pairs = []
    for i, a in enumerate(backbone):
        for b in backbone[i + 1:]:
            if frozenset((a.key, b.key)) in obs:
                adj[a.key].append((b.key, None, False))
                adj[b.key].append((a.key, None, False))
            elif 0 < _km(a, b) <= maxkm and (pair_ok is None or pair_ok(a, b)):
                pairs.append((a, b))
    log(f"link previsti fra repeater {'della rete' if reach_key == 'reach' else 'verso l’arrivo'}: "
        f"{sum((a.key, b.key) not in L for a, b in pairs)}")
    L.update(compute_links([(a, b) for a, b in pairs if (a.key, b.key) not in L], workers,
                           reject_below=min_margin_db))
    for a, b in pairs:
        m = float(L[(a.key, b.key)].margin)
        if m >= min_margin_db:
            m = round(m, 1)          # the value stored in reach, so weak_predicted_hops agrees
            end = _companion(a) or _companion(b)
            adj[a.key].append((b.key, m, end))
            adj[b.key].append((a.key, m, end))
    # Dijkstra on (weak hops, predicted hops, hops, -weakest predicted margin): each part grows
    # along a path, so the lexicographic order is preserved by extension
    cost = {b.key: (0, 0, 0, -math.inf) for b in seeds}
    via: dict[str, tuple] = {}
    heap = [(c, k) for k, c in cost.items()]
    heapq.heapify(heap)
    done = set()
    while heap:
        c, k = heapq.heappop(heap)
        if k in done:
            continue
        done.add(k)
        for v, m, end in adj[k]:
            if v in done:
                continue
            pred = m is not None and not end
            nc = (c[0] + (pred and m < strong_db), c[1] + pred, c[2] + 1,
                  max(c[3], -m) if pred else c[3])
            if nc < cost.get(v, (math.inf,)):
                cost[v] = nc
                via[v] = (k, m, end)
                heapq.heappush(heap, (nc, v))
    # reach: how the node is tied to the proven network (shown in the report)
    for b in backbone:
        if b.key in seed_keys:
            b.info[reach_key] = {"how": "proven", "src": b.info.get("proven_src"), "depth": 0}
        elif b.key in via:
            f, m, end = via[b.key]
            f = by_key[f]
            r = {"how": "observed" if m is None else "predicted", "via": f.key,
                 "via_name": f.name, "km": round(_km(f, b), 1), "depth": cost[b.key][2]}
            if m is not None:
                r.update(margin=m, verdict=verdict(m))
            if end:
                r["endpoint"] = True
            b.info[reach_key] = r
        else:
            b.info[reach_key] = None
    kept = [b for b in backbone if b.key in done]
    dropped = [b for b in backbone if b.key not in done]
    return kept, dropped


def predicted_path_margins(node, by_key: dict[str, Node], key: str = "reach") -> list[float | None]:
    """Margins of the model-only edges in the recorded path from a backbone node to a proven seed
    (None when the path did not record one). Links of a departure point (``endpoint``) are the
    user's own, not hops of the network, and are not counted. ``key`` = "reach_b" follows the path
    of a repeater of the arrival's network to the arrival instead."""
    out, seen, cur = [], set(), node
    while cur and cur.key not in seen:
        seen.add(cur.key)
        reach = (cur.info or {}).get(key) or {}
        if reach.get("how") == "predicted" and not reach.get("endpoint"):
            out.append(reach.get("margin"))
        via = reach.get("via")
        cur = by_key.get(via) if via else None
    return out


def predicted_hops_to_proven(node, by_key: dict[str, Node], key: str = "reach") -> int:
    """Count model-only edges in the recorded path from a backbone node to a proven seed."""
    return len(predicted_path_margins(node, by_key, key))


def weak_predicted_hops(node, by_key: dict[str, Node],
                        strong_db: float = PREDICTED_HOP_STRONG_DB, key: str = "reach") -> int:
    """Model-only edges to a proven seed whose predicted margin is below ``strong_db``."""
    return sum(1 for m in predicted_path_margins(node, by_key, key) if m is None or m < strong_db)


def exit_node(ch):
    """First repeater of the arrival's network in a chain (role "bnet"), or None."""
    return next((n for n in ch if n.role == "bnet"), None)


class ChainScore(NamedTuple):
    """Lexicographic rank of a chain: lower is better, fields compared in this order.

    A weak model-only hop between the anchor and the verified network counts as a new node: if it
    fails, bridging it takes one. At equal cost the chain with fewer such hops wins, so two new nodes
    on a verified anchor beat one new node on a presumed one. The same holds for the hops between
    the exit (the first repeater of the arrival's network) and the arrival.
    """
    cost: float              # new nodes + weak predicted hops x predicted_hop_cost
    cls: int                 # verdict class of the worst hop (CLASS_RANK)
    climb: int               # new sites whose approach likely needs mountaineering (needs_climb)
    dormant: int             # dormant repeaters relied upon
    weak_predicted: int      # model-only hops to the verified network or from the exit to the
                             # arrival, below predicted_hop_strong_db
    new: int                 # new nodes to install
    predicted: int           # model-only hops anchor-network and exit-arrival
    rf_risk: int             # new sites inside a transmitter's desensitisation radius (rf.py)
    non_discreet: int        # new sites that are not discreet, when [discreet].prefer is on
    walk_q: int              # longest walk to a new site, 15-minute steps
    neg_worst: float         # -(worst hop margin)
    anchor: int              # bot evidence on the anchor (anchor_evidence)
    rest: tuple              # -(other hop margins), weakest first


def needs_climb(site) -> bool:
    """The way to the site likely needs mountaineering gear and skills (access.hard_access)."""
    return bool((getattr(site, "hard", None) or {}).get("climb"))


def hop_margin(h, a, b, observed=frozenset(), floor: float = 10.0) -> float:
    """Margin a hop counts with: the predicted one, raised to ``floor`` if the bot saw the link."""
    m = float(h.margin)
    return max(m, floor) if frozenset((a.key, b.key)) in observed else m


def chain_score(ch, L, backbone_by_key, prefer_discreet: bool = True,
                predicted_strong_db: float = PREDICTED_HOP_STRONG_DB,
                predicted_cost: float = PREDICTED_HOP_COST, observed=frozenset(),
                observed_floor: float = 10.0):
    """Rank of a chain and its hop results.

    Chains that tie on the worst margin prefer an anchor the bot sees often, then compare the
    remaining margins from the weakest up, so two anchors sharing the same bottleneck are never
    ordered by map order. A new site near a powerful transmitter is a penalty, not an exclusion
    (unless the scenario sets ``[rf].exclude``): it can be mitigated with a filter or by moving.
    A site that needs climbing is a heavier one: with as many new nodes and a working worst hop, the
    chain one can walk to wins, whatever its margin.
    A hop between repeaters seen adjacent by the bot (``observed``) worked in reality: it counts with
    at least ``observed_floor`` (the required margin) whatever the model predicts.
    """
    hops = [L[(a.key, b.key)] for a, b in zip(ch, ch[1:])]
    margins = sorted(hop_margin(h, a, b, observed, observed_floor)
                     for (a, b), h in zip(zip(ch, ch[1:]), hops))
    worst = margins[0]
    news = [n for n in ch if n.role == "new"]
    dorm = [n for n in ch if n.role == "dormant"]
    maxwalk = max((n.site.walk_min for n in news), default=0)
    predicted = predicted_hops_to_proven(ch[0], backbone_by_key)
    weak = weak_predicted_hops(ch[0], backbone_by_key, predicted_strong_db)
    ex = exit_node(ch)
    if ex is not None:
        predicted += predicted_hops_to_proven(ex, backbone_by_key, "reach_b")
        weak += weak_predicted_hops(ex, backbone_by_key, predicted_strong_db, "reach_b")
    rf_risk = sum(1 for n in news if getattr(n.site, "rf_risk", None))
    non_discreet = sum(1 for n in news if getattr(n.site, "not_discreet", None)) if prefer_discreet else 0
    return ChainScore(len(news) + predicted_cost * weak, CLASS_RANK[verdict(worst)],
                      sum(needs_climb(n.site) for n in news), len(dorm), weak,
                      len(news), predicted, rf_risk, non_discreet,
                      round(maxwalk / 15), -worst, anchor_evidence(ch[0]),
                      tuple(-m for m in margins[1:])), hops


_pool: tuple[int, ProcessPoolExecutor] | None = None


def _link_pool(workers: int) -> ProcessPoolExecutor:
    """The link workers, started once and kept for the later calls of the same calculation: starting
    them costs about a second each time (spawn imports numpy and rasterio again) and their DEM and
    terrain caches would start cold. ``run`` closes them when it ends."""
    import multiprocessing as mp
    global _pool
    if _pool is not None and _pool[0] != workers:
        close_link_pool()
    if _pool is None:
        # spawn: safe when called from a web server thread (fork + threads can deadlock)
        _pool = workers, ProcessPoolExecutor(workers, mp_context=mp.get_context("spawn"))
    return _pool[1]


def close_link_pool(cancel: bool = False) -> None:
    """Stop the link workers, if any. ``cancel``: drop the pairs still queued (after an error)."""
    global _pool
    if _pool is not None:
        pool, _pool = _pool[1], None
        pool.shutdown(wait=True, cancel_futures=cancel)


def compute_links(pairs, workers=4, full: bool = False, reject_below: float | None = None):
    """Links of ``pairs`` in both directions: compact Link records (one object per pair), or with
    ``full`` the complete LinkResult of each direction (for the chains shown in the report).

    ``reject_below``: the margin the caller requires. A link the quick check (COARSE_STRIDE) puts
    below it is kept with ``coarse`` set and its upper-bound margin, without the full profile: every
    comparison with ``reject_below`` (or a lower threshold) comes out as with the full margin."""
    out = {}
    if not pairs:
        return out
    check_memory("calcolo dei link")
    work = ((a, b) for a, b in pairs) if full else ((a, b, reject_below) for a, b in pairs)
    ex = _link_pool(workers)
    try:
        for i, (ka, kb, r) in enumerate(ex.map(_analyze_pair_full if full else _analyze_pair, work,
                                               chunksize=16)):
            if i % 2048 == 2047:
                check_memory("calcolo dei link")
            out[(ka, kb)] = r
            if not full:
                out[(kb, ka)] = r
                continue
            out[(kb, ka)] = replace(
                r, a=r.b, b=r.a, z_a=r.z_b, z_b=r.z_a,
                obstacle_km=r.dist_km - r.obstacle_km,
                elev_angle_a_deg=r.elev_angle_b_deg, elev_angle_b_deg=r.elev_angle_a_deg,
                gain_a_eff_dbi=r.gain_b_eff_dbi, gain_b_eff_dbi=r.gain_a_eff_dbi,
                erp_a_dbm=r.erp_b_dbm, erp_b_dbm=r.erp_a_dbm,
                prx_ab_dbm=r.prx_ba_dbm, prx_ba_dbm=r.prx_ab_dbm,
                snr_ab_db=r.snr_ba_db, snr_ba_db=r.snr_ab_db,
            )
    except BaseException:
        # a broken pool (a worker killed) cannot be used again, and after a MemoryLimit the queued
        # pairs must not keep running
        close_link_pool(cancel=True)
        raise
    return out


# "labels": label_chains (exact on the leading ranking keys, no cap on chains); "enum": every chain
# up to MAX_CHAINS (find_chains), kept for comparison ([search].engine)
DEFAULT_ENGINE = "labels"
MAX_CHAINS = 300_000    # enumeration guard: past this many chains the search stops and says so


def _relax(start: dict[str, int], adj: dict[str, set], weight: dict[str, int]) -> dict[str, int]:
    """Lowest sum of ``weight`` over paths in ``adj`` from the start nodes (start values included)."""
    best = dict(start)
    todo = deque(start)
    while todo:
        u = todo.popleft()
        for v in adj.get(u, ()):
            c = best[u] + weight[v]
            if c < best.get(v, 1 << 30):
                best[v] = c
                todo.append(v)
    return best


def _km_matrix(a_lat, a_lon, b_lat, b_lon):
    """Great-circle distances (km) between two arrays of points, as _km."""
    import numpy as np
    p1, p2 = np.radians(a_lat)[:, None], np.radians(b_lat)[None, :]
    dl = np.radians(np.asarray(b_lon)[None, :] - np.asarray(a_lon)[:, None])
    h = np.sin((p2 - p1) / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(dl / 2) ** 2
    return 6371 * 2 * np.arcsin(np.sqrt(np.clip(h, 0, 1)))


UNREACHABLE = 1 << 20


class Bound(NamedTuple):
    """Lower bounds, from geometry only, of what a chain still needs after a node to reach one end."""
    new: int       # new nodes
    relays: int    # relays (new or existing)


def hop_bounds(ends, via, nodes, maxkm: float) -> dict[str, Bound]:
    """For every node of ``nodes``: the fewest new nodes and relays any chain needs after it (the node
    itself excluded) to reach one of ``ends``, when every hop is at most ``maxkm`` long whatever the
    terrain. ``via``: the existing repeaters a chain may pass through for free; every other relay is
    a new node.

    A straight stretch of d km with no existing repeater needs at least ceil(d / maxkm) - 1 new nodes
    in between, and the whole path at least ceil(d / maxkm) - 1 relays: so the bounds never exceed the
    truth and pruning with them drops only pairs no chain within the limits can use (the A* bound of
    LONG_RANGE_PLAN step C)."""
    import numpy as np
    nodes, ends = list(nodes), list(ends)
    if not ends:
        return {n.key: Bound(UNREACHABLE, UNREACHABLE) for n in nodes}
    if not nodes:
        return {}
    via = [v for v in via if v.role != "new"]
    pts = ends + via
    lat = np.array([n.lat for n in pts])
    lon = np.array([n.lon for n in pts])

    def gaps(d):
        return np.maximum(np.ceil(d / maxkm - 1e-9) - 1, 0)

    # cheapest way from every end and existing repeater to an end, in new nodes (dense Dijkstra)
    D = gaps(_km_matrix(lat, lon, lat, lon))
    g = np.full(len(pts), np.inf)
    g[:len(ends)] = 0
    done = np.zeros(len(pts), bool)
    for _ in range(len(pts)):
        i = int(np.argmin(np.where(done, np.inf, g)))
        if done[i] or not np.isfinite(g[i]):
            break
        done[i] = True
        g = np.minimum(g, g[i] + D[i])
    out = {}
    n_lat = np.array([n.lat for n in nodes])
    n_lon = np.array([n.lon for n in nodes])
    for s in range(0, len(nodes), 2000):
        d = _km_matrix(n_lat[s:s + 2000], n_lon[s:s + 2000], lat, lon)
        new = (gaps(d) + g[None, :]).min(axis=1)
        rel = gaps(d[:, :len(ends)].min(axis=1))
        for n, a, b in zip(nodes[s:s + 2000], new, rel):
            out[n.key] = Bound(int(a), int(b))
    return out


def find_chains(anchors, relays, target, L, min_margin, *, max_new: int, max_relays: int, maxkm: float,
                links, log=print, observed=frozenset(), exits=(), ranker=None,
                bounds=None) -> list[list[Node]]:
    """Every chain anchor -> relays -> target whose hops all keep ``min_margin``, with at most
    ``max_new`` new nodes and ``max_relays`` relays; with a ``ranker`` (engine "labels") only the
    pool of chains label_chains selects instead of every chain.

    ``exits`` are repeaters that already reach the target through the existing network: a chain may
    end on one of them instead of the target (the caller appends the exit's path to the target).

    ``L`` must already hold the links from the target to anchors and relays and from the anchors to
    the relays (sector rules apply there). Relay-relay links are computed lazily, meeting in the
    middle: each side (anchors, target) is a layered search over usable links, and the side with
    the smaller frontier is expanded (its frontier linked to every relay in range) until the two
    depths add up to ``max_relays``; the nodes reached by the two sides are then linked to each
    other. Every hop of a chain with k <= max_relays relays has an end expanded within budget on one
    side, or joins the two sides at the split. Pairs that would exceed ``max_new`` (by a lower
    bound of the new nodes on each side) are never computed. With ``max_relays`` = 2 this computes
    the same links as the old 0/1/2-relay search.

    ``bounds`` = (from the anchors, to the terminals), each hop_bounds of the relays (computed here
    when not given): a pair whose far end cannot reach the other side within the limits, whatever the
    terrain, is not computed either. Every hop of a chain, anchors' and terminals' included, must be
    at most ``maxkm`` long.
    """
    rel = {n.key: n for n in relays}
    weight = {k: int(n.role == "new") for k, n in rel.items()}
    terms = [target, *exits]
    by_key = {**rel, **{t.key: t for t in terms}, **{a.key: a for a in anchors}}
    if bounds is None:
        bounds = (hop_bounds(anchors, relays, relays, maxkm), hop_bounds(terms, relays, relays, maxkm))
    # side -> bounds towards the *other* side
    far = {"A": bounds[1], "T": bounds[0]}

    def ok(a, b):
        r = L.get((a, b))
        return r is not None and (r.margin >= min_margin or frozenset((a, b)) in observed)

    adj: dict[str, set] = {k: set() for k in rel}       # usable relay-relay links
    # links already known count too: those between existing repeaters computed for the two networks
    # (connected_backbone), or by an earlier call with a smaller budget (run, [search].extra_new)
    for a, b in L:
        if a in rel and b in rel and ok(a, b):
            adj[a].add(b)

    def learn(pairs):
        for a, b in pairs:
            if ok(a.key, b.key):
                adj[a.key].add(b.key)
                adj[b.key].add(a.key)

    # Each side is a layered search with labels: best[k] is the fewest new nodes on a path of at most
    # `depth` relays from the side's end to k (k included), hmin[k] the fewest relays. A node is
    # expanded again whenever a deeper layer lowers its best: expanding links it to every relay that
    # fits the new-node budget, so a cheaper but longer path never misses a link.
    best = {"A": {k: weight[k] for k in rel if any(ok(a.key, k) for a in anchors)},
            "T": {k: weight[k] for k in rel if any(ok(t.key, k) for t in terms)}}
    hmin = {sd: {k: 1 for k in best[sd]} for sd in best}
    front = {sd: [k for k in best[sd] if best[sd][k] <= max_new] for sd in best}
    depth = {"A": 1, "T": 1}

    def pairs_from(us, vs, limit):
        out, seen = [], set()
        for u in us:
            for v in vs:
                if u == v or (u, v) in L or frozenset((u, v)) in seen or limit(u, v):
                    continue
                km = _km(by_key[u], by_key[v])
                if 0 < km <= maxkm:
                    seen.add(frozenset((u, v)))
                    out.append((by_key[u], by_key[v]))
        return out

    while depth["A"] + depth["T"] < max_relays and (front["A"] or front["T"]):
        sd = "A" if front["A"] and (len(front["A"]) <= len(front["T"]) or not front["T"]) else "T"
        fr, label, lb, hm = front[sd], {k: best[sd][k] for k in front[sd]}, far[sd], hmin[sd]
        pairs = pairs_from(fr, rel, lambda u, v: (label[u] + weight[v] + lb[v].new > max_new
                                                  or hm[u] + 1 + lb[v].relays > max_relays))
        log(f"  espansione lato {'aggancio' if sd == 'A' else 'destinazione'} a {depth[sd] + 1} relay: "
            f"{len(fr)} nodi, {len(pairs)} link")
        L.update(links(pairs))
        learn(pairs)
        improved = set()
        for u in fr:
            for v in adj[u]:
                c = label[u] + weight[v]
                if c <= max_new and c < best[sd].get(v, max_new + 1):
                    best[sd][v] = c
                    improved.add(v)
                    hmin[sd].setdefault(v, depth[sd] + 1)
        depth[sd] += 1
        front[sd] = sorted(improved)
    # the two sides meet: any pair not linked yet that a chain within both budgets could use
    meet = pairs_from(list(best["A"]), list(best["T"]),
                      lambda u, v: (hmin["A"][u] + hmin["T"][v] > max_relays
                                    or best["A"][u] + best["T"][v] > max_new))
    log(f"link relay-relay da calcolare: {len(meet)}")
    L.update(links(meet))
    learn(meet)

    # lower bounds towards the target over every usable link now known
    t1 = [k for k in rel if any(ok(k, t.key) for t in terms)]
    to_t_new = _relax({k: weight[k] for k in t1}, adj, weight)
    to_t_hops = _relax({k: 1 for k in t1}, adj, {k: 1 for k in rel})
    if ranker is not None:
        return label_chains(anchors, rel, terms, adj, ok, ranker, max_new=max_new, max_relays=max_relays,
                            to_t=(to_t_new, to_t_hops), log=log)
    chains: list[list[Node]] = []
    next_check = [0]

    def extend(path, keys, n_new):
        if len(chains) >= MAX_CHAINS:
            return
        if len(chains) >= next_check[0]:
            check_memory("elenco delle catene")
            next_check[0] = len(chains) + 20_000
        last = path[-1]
        if len(path) > 1:
            chains.extend(path + [t] for t in terms if ok(last.key, t.key))
        nxt = sorted(adj[last.key]) if last.key in rel else [k for k in rel if ok(last.key, k)]
        for k in nxt:
            if k in keys or k not in to_t_new:
                continue
            if n_new + to_t_new[k] > max_new or len(path) - 1 + to_t_hops[k] > max_relays:
                continue
            extend(path + [rel[k]], keys | {k}, n_new + weight[k])

    for a in anchors:
        chains.extend([a, t] for t in terms if ok(a.key, t.key))
        extend([a], frozenset(), 0)
    if len(chains) >= MAX_CHAINS:
        log(f"ATTENZIONE: troppe catene, la ricerca si ferma a {MAX_CHAINS}: "
            "ridurre max_relays o il riquadro")
    return chains


class Ranker:
    """chain_score split into the parts the label search adds up along a chain: per anchor (weak and
    model-only hops to the verified network), per relay (dormant, new, near a transmitter, not
    discreet, walk), per hop (margin, raised to the floor when the bot saw the link) and per exit
    (hops of its path to the arrival, ``tails``: exit key -> nodes from the exit to the arrival).
    ``score`` is chain_score itself, the reference for the final order."""

    def __init__(self, L, by_key, prefer_discreet=True, strong_db=PREDICTED_HOP_STRONG_DB,
                 hop_cost=PREDICTED_HOP_COST, observed=frozenset(), floor=10.0, tails=None):
        self.L, self.by_key, self.prefer_discreet = L, by_key, prefer_discreet
        self.strong_db, self.hop_cost, self.observed, self.floor = strong_db, hop_cost, observed, floor
        self.tails = tails or {}

    def margin(self, a, b) -> float:
        return hop_margin(self.L[(a.key, b.key)], a, b, self.observed, self.floor)

    def source(self, a) -> tuple[int, int]:
        return (weak_predicted_hops(a, self.by_key, self.strong_db),
                predicted_hops_to_proven(a, self.by_key))

    def sink(self, t) -> tuple[int, int, float]:
        """(weak hops, model-only hops, -worst margin) of an exit's path to the arrival."""
        if t.role != "bnet":
            return 0, 0, -math.inf
        tail = self.tails.get(t.key, [t])
        return (weak_predicted_hops(t, self.by_key, self.strong_db, "reach_b"),
                predicted_hops_to_proven(t, self.by_key, "reach_b"),
                max((-self.margin(a, b) for a, b in zip(tail, tail[1:])), default=-math.inf))

    def node(self, n) -> tuple[int, int, int, int, int, int]:
        """(dormant, new, near a transmitter, not discreet, walk in 15-minute steps, climb) of a relay."""
        if n.role != "new":
            return int(n.role == "dormant"), 0, 0, 0, 0, 0
        return (0, 1, int(bool(getattr(n.site, "rf_risk", None))),
                int(self.prefer_discreet and bool(getattr(n.site, "not_discreet", None))),
                round(n.site.walk_min / 15), int(needs_climb(n.site)))

    def score(self, ch):
        return chain_score(ch, self.L, self.by_key, self.prefer_discreet, self.strong_db, self.hop_cost,
                           observed=self.observed, observed_floor=self.floor)


# Label vector: (dormant, weak, new, predicted, rf_risk, non_discreet, walk_q, -worst margin, relays,
# climb).
# Every part only grows along a chain (sums and maxima), so a label that is no worse in every part
# than another one at the same node can be dropped (Pareto dominance): no extension makes it better.
def _dominates(a, b) -> bool:
    return (a[0] <= b[0] and a[1] <= b[1] and a[2] <= b[2] and a[3] <= b[3] and a[4] <= b[4]
            and a[5] <= b[5] and a[6] <= b[6] and a[7] <= b[7] and a[8] <= b[8] and a[9] <= b[9])


def _label_key(v, hop_cost) -> tuple:
    """Order of a label vector: the leading fields of ChainScore (cost, worst class, ...)."""
    return (v[2] + hop_cost * v[1], CLASS_RANK[verdict(-v[7])], v[9]) + v[:9]


def _pareto_labels(starts, nbrs, wt, hop_cost, ok_label):
    """Multi-criteria label setting (Martins): every Pareto-optimal label vector at every relay.

    ``starts``: [(key, vector)] at the start nodes (anchors or terminals, never relays);
    ``nbrs(key)``: [(relay key, effective margin)] over usable links; ``wt[key]``: the relay's
    (dormant, new, rf, non discreet, walk, climb) part; ``ok_label(key, vector)``: False prunes a label that
    cannot end within the limits. Labels are popped in ChainScore order, so a popped label is never
    dominated later. Returns (per relay: [label ids], vectors, parent ids, nodes)."""
    vecs, parent, node = [], [], []
    labels: dict[str, list[int]] = {}
    dead: set[int] = set()
    heap = []
    for k, v in starts:
        vecs.append(v), parent.append(-1), node.append(k)
        heapq.heappush(heap, (_label_key(v, hop_cost), len(vecs) - 1))
    next_check = 200_000
    while heap:
        _, i = heapq.heappop(heap)
        if i in dead:
            continue
        if len(vecs) > next_check:
            check_memory("ricerca a etichette")
            next_check += 200_000
        v = vecs[i]
        for k, m in nbrs(node[i]):
            w = wt[k]
            nv = (v[0] + w[0], v[1], v[2] + w[1], v[3], v[4] + w[2], v[5] + w[3], max(v[6], w[4]),
                  max(v[7], -m), v[8] + 1, v[9] + w[5])
            if not ok_label(k, nv):
                continue
            here = labels.setdefault(k, [])
            if any(_dominates(vecs[j], nv) for j in here):
                continue
            keep = []
            for j in here:
                if _dominates(nv, vecs[j]):
                    dead.add(j)
                else:
                    keep.append(j)
            vecs.append(nv), parent.append(i), node.append(k)
            keep.append(len(vecs) - 1)
            labels[k] = keep
            heapq.heappush(heap, (_label_key(nv, hop_cost), len(vecs) - 1))
    return labels, vecs, parent, node


def _label_path(i, parent, node) -> list[str]:
    out = []
    while i >= 0:
        out.append(node[i])
        i = parent[i]
    return out


POOL_ANCHOR_VARIANTS = 300   # best pooled chains that also get every other anchor of their first relay


def label_chains(anchors, rel, terms, adj, ok, ranker: Ranker, *, max_new: int, max_relays: int,
                 to_t, log=print) -> list[list[Node]]:
    """Pool of chains for the ranking, from a label search instead of listing every chain.

    A forward search from the anchors and a backward one from the terminals keep, at every relay,
    the Pareto-optimal labels (see _pareto_labels). Joining the two at each relay gives, for every
    relay, the best chain through it and every chain no other beats on all the label parts. So the
    pool holds the best chain of the full ranking up to the worst margin (cost, worst class, climbing,
    dormant, weak, new, model-only hops, transmitters, discreet, walk, worst margin) and the whole Pareto
    front of the alternatives; the other chains (variety, redundant pair, alternative anchors) are
    good candidates, not a complete list. Direct anchor-terminal chains are all included."""
    by_key = {**rel, **{t.key: t for t in terms}, **{a.key: a for a in anchors}}
    wt = {k: ranker.node(n) for k, n in rel.items()}
    hc = ranker.hop_cost
    to_t_new, to_t_hops = to_t
    a_adj = {a.key: [(k, ranker.margin(a, rel[k])) for k in rel if ok(a.key, k)] for a in anchors}
    t_adj = {t.key: [(k, ranker.margin(rel[k], t)) for k in rel if ok(k, t.key)] for t in terms}
    r_adj = {k: [(j, ranker.margin(rel[k], rel[j])) for j in adj[k]] for k in rel}
    weight = {k: w[1] for k, w in wt.items()}
    a1 = {k for lst in a_adj.values() for k, _ in lst}
    from_a_new = _relax({k: weight[k] for k in a1}, adj, weight)
    from_a_hops = _relax({k: 1 for k in a1}, adj, {k: 1 for k in rel})

    def fwd_ok(k, v):
        return (k in to_t_new and v[2] - weight[k] + to_t_new[k] <= max_new
                and v[8] - 1 + to_t_hops[k] <= max_relays)

    def bwd_ok(k, v):
        return (k in from_a_new and v[2] - weight[k] + from_a_new[k] <= max_new
                and v[8] - 1 + from_a_hops[k] <= max_relays)

    inf = -math.inf
    src = {a.key: ranker.source(a) for a in anchors}
    snk = {t.key: ranker.sink(t) for t in terms}
    starts_f = [(k, (0, w, 0, p, 0, 0, 0, inf, 0, 0)) for k, (w, p) in src.items()]
    starts_b = [(k, (0, w, 0, p, 0, 0, 0, tail, 0, 0)) for k, (w, p, tail) in snk.items()]
    F = _pareto_labels(starts_f, lambda k: a_adj.get(k) or r_adj.get(k, ()), wt, hc, fwd_ok)
    B = _pareto_labels(starts_b, lambda k: t_adj.get(k) or r_adj.get(k, ()), wt, hc, bwd_ok)
    log(f"ricerca a etichette: {len(F[1])} etichette in avanti, {len(B[1])} all'indietro")

    pool: dict[tuple, tuple] = {}            # node keys -> (label key, chain)

    def add(keys, vec):
        # a joined walk may pass twice through a relay: cutting the loop gives a chain no worse
        seen, path = {}, []
        for k in keys:
            if k in seen:
                del path[seen[k] + 1:]
                seen = {x: i for i, x in enumerate(path)}
                continue
            seen[k] = len(path)
            path.append(k)
        t = tuple(path)
        key = _label_key(vec, hc)
        if t not in pool or key < pool[t][0]:
            pool[t] = (key, [by_key[k] for k in t])

    # Pareto front of the alternatives (_criteria: cost, problem sites, worst margin in whole dB, walk),
    # with the best label of each criteria vector
    front: dict[tuple, tuple] = {}
    for k in rel:
        fl, bl = F[0].get(k, ()), B[0].get(k, ())
        w = wt[k]
        best = None
        for i in fl:
            f = F[1][i]
            for j in bl:
                b = B[1][j]
                v = (f[0] + b[0] - w[0], f[1] + b[1], f[2] + b[2] - w[1], f[3] + b[3], f[4] + b[4] - w[2],
                     f[5] + b[5] - w[3], max(f[6], b[6]), max(f[7], b[7]), 0, f[9] + b[9] - w[5])
                if v[2] > max_new or f[8] + b[8] - 1 > max_relays:
                    continue
                key = _label_key(v, hc)
                if best is None or key < best[0]:
                    best = (key, v, i, j)
                c = (key[0], v[4] + v[5] + v[9], -round(-v[7]), v[6])
                old = front.get(c)
                if old is not None:
                    if key < old[0]:
                        front[c] = (key, v, i, j)
                elif not any(all(x <= y for x, y in zip(fc, c)) for fc in front):
                    for fc in [fc for fc in front if all(x <= y for x, y in zip(c, fc))]:
                        del front[fc]
                    front[c] = (key, v, i, j)
        if best:
            _, v, i, j = best
            add(_label_path(i, F[2], F[3])[::-1] + _label_path(j, B[2], B[3])[1:], v)
    for _, v, i, j in front.values():
        add(_label_path(i, F[2], F[3])[::-1] + _label_path(j, B[2], B[3])[1:], v)
    for a in anchors:
        sw, sp = src[a.key]
        for t in terms:
            if ok(a.key, t.key):
                tw, tp, tail = snk[t.key]
                add([a.key, t.key], (0, sw + tw, 0, sp + tp, 0, 0, 0, max(-ranker.margin(a, t), tail), 0, 0))
    # other anchors of the best chains' first relay (same relays, another existing repeater)
    ranked = sorted(pool.values(), key=lambda x: x[0])[:POOL_ANCHOR_VARIANTS]
    chains = [ch for _, ch in pool.values()]
    have = set(pool)
    for _, ch in ranked:
        if len(ch) < 3:
            continue
        for a in anchors:
            t = (a.key,) + tuple(n.key for n in ch[1:])
            if t not in have and ok(a.key, ch[1].key):
                have.add(t)
                chains.append([a] + ch[1:])
    log(f"catene candidate dalla ricerca a etichette: {len(chains)} (frontiera {len(front)})")
    return chains


class Alternatives(NamedTuple):
    """Chains worth showing next to the ranking, as indices into the list they were computed on."""
    margin: int | None            # Pareto chain with the strongest weakest hop
    access: int | None            # Pareto chain with the shortest walk to the farthest new site
    pareto: list[int]             # not dominated on the Pareto criteria (_criteria)
    redundant: tuple[int, int] | None   # two chains with no relay in common


def _criteria(s: ChainScore) -> tuple:
    """Pareto criteria, all minimised: node cost, problem sites (needing a climb, near a
    transmitter, not discreet when discreet sites are preferred), worst margin in whole dB, walk in 15-minute steps.

    Rounding keeps differences below the model's resolution from multiplying the alternatives."""
    return s.cost, s.climb + s.rf_risk + s.non_discreet, -round(-s.neg_worst), s.walk_q


def pareto_front(scores: list[ChainScore], relays: list[frozenset]) -> list[int]:
    """Indices of the chains no other chain beats on every Pareto criterion, in ranking order.

    ``scores`` is in ranking order; among equal criteria and among chains with the same relays
    (they differ only in the anchor) the first one is kept."""
    front, crit = [], []
    for i in sorted(range(len(scores)), key=lambda i: (_criteria(scores[i]), i)):
        c = _criteria(scores[i])
        if any(all(x <= y for x, y in zip(f, c)) for f in crit):
            continue
        front.append(i)
        crit.append(c)
    out, seen = [], set()
    for i in sorted(front):
        if relays[i] not in seen:
            seen.add(relays[i])
            out.append(i)
    return out


def redundant_pair(scores: list[ChainScore], relays: list[frozenset],
                   anchors: list[str]) -> tuple[int, int] | None:
    """Two chains that share no relay, so that no single new or reused repeater cuts the target off.

    Chosen by, in order: lowest total cost (ChainScore.cost of both), different anchors, strongest
    weaker worst hop, then roughly the ranking. Disjointness is checked with bit masks over the chains of each cost
    level, so even tens of thousands of chains take a fraction of a second."""
    levels: dict[float, list[int]] = {}
    for i, s in enumerate(scores):
        levels.setdefault(round(s.cost, 6), []).append(i)
    for lv in levels.values():
        lv.sort(key=lambda i: (scores[i].neg_worst, i))      # strongest worst hop first
    masks = {}
    for c, lv in levels.items():
        by_relay, by_anchor = {}, {}
        for bit, i in enumerate(lv):
            for k in relays[i]:
                by_relay[k] = by_relay.get(k, 0) | 1 << bit
            by_anchor[anchors[i]] = by_anchor.get(anchors[i], 0) | 1 << bit
        masks[c] = (by_relay, by_anchor, (1 << len(lv)) - 1)
    costs = sorted(levels)
    for total in sorted({round(a + b, 6) for a in costs for b in costs if a <= b}):
        for distinct in (True, False):
            found = None                       # (weaker worst margin, rank sum, i, j)
            for a in costs:
                b = round(total - a, 6)
                if b < a or b not in levels:
                    continue
                by_relay, by_anchor, full = masks[b]
                lv_b = levels[b]
                for bit_i, i in enumerate(levels[a]):
                    wi = -scores[i].neg_worst
                    if found and wi < found[0]:
                        break                  # later chains of this level are weaker still
                    m = full
                    for k in relays[i]:
                        m &= ~by_relay.get(k, 0)
                    if distinct:
                        m &= ~by_anchor.get(anchors[i], 0)
                    if a == b:
                        m &= ~((1 << (bit_i + 1)) - 1)       # each unordered pair once
                    if not m:
                        continue
                    j = lv_b[(m & -m).bit_length() - 1]      # strongest compatible chain
                    key = (min(wi, -scores[j].neg_worst), -(i + j), min(i, j), max(i, j))
                    if found is None or key[:2] > found[:2]:
                        found = key
            if found:
                return found[2], found[3]
    return None


def alternatives(scores: list[ChainScore], chains: list[list[Node]]) -> Alternatives:
    """Profiles, Pareto front and redundant pair over every chain found (``scores`` ranked)."""
    if not scores:
        return Alternatives(None, None, [], None)
    relays = [frozenset(n.key for n in ch[1:-1]) for ch in chains]
    front = pareto_front(scores, relays)
    margin = min(front, key=lambda i: (scores[i].neg_worst, i))
    access = min(front, key=lambda i: (scores[i].walk_q, i))
    return Alternatives(margin, access, front,
                        redundant_pair(scores, relays, [ch[0].key for ch in chains]))


def load_cfg(cfg) -> dict:
    if isinstance(cfg, dict):
        return cfg
    return tomllib.loads(Path(cfg).read_text())


def run(cfg_path, top: int = 15, workers: int = 4, log=print):
    """Rank the chains from the departure (or the verified network) to the arrival.

    Returns (best, L, (target, backbone, reusable, new, dropped, coverage), alternatives).
    ``coverage`` says whether the existing network already reaches the arrival: when it does with no
    weak model-only hop, no new node can do better and the new-site search is skipped (unless
    ``[coverage].search_if_covered``); the chains are then the existing ones only. Its
    ``warnings`` say which bot, analyzer or map data was missing or old.
    """
    try:
        return _run(cfg_path, top, workers, log)
    finally:
        close_link_pool()       # the workers' memory is not needed after the search


def _run(cfg_path, top: int, workers: int, log):
    cfg = load_cfg(cfg_path)
    print = log  # noqa: A001 - progress goes to the caller's logger
    c = cfg["constraints"]
    min_margin = float(c.get("min_margin_db", Radio().reliable_margin_db))
    t0 = time.time()
    print("repeater esistenti dalla mappa MeshCore...")
    problems: list = []
    target, backbone, reusable, _ = load_nodes(cfg, log=print, with_sites=False, problems=problems)
    if out := nodes_mod.outage():
        problems.append((_map_stale(out[0]), out[1]))
    explicit_source = "source" in cfg
    source = backbone[0] if explicit_source else None
    print(f"rete di partenza: {len(backbone)} nodi; repeater dormienti {len(reusable)}  "
          f"({time.time()-t0:.0f}s)")
    from . import dem  # pre-convert every tile in the parent (avoids .npy races in workers)
    alln = [target] + backbone + reusable
    dem.elevation([n.lat for n in alln], [n.lon for n in alln])
    bb = cfg.get("backbone", {})
    strong_db = float(bb.get("predicted_hop_strong_db", PREDICTED_HOP_STRONG_DB))
    hop_cost = float(bb.get("predicted_hop_cost", PREDICTED_HOP_COST))
    sector = cfg["target"].get("sector_deg", [0, 360])
    source_sector = cfg.get("source", {}).get("sector_deg", [0, 360])
    maxkm = c["max_link_km"]
    rule = cfg.get("observed", {})
    sightings: dict = {}
    obs = observed_keys([n for n in (source, target) if n is not None], problems,
                        int(rule.get("min_count", OBSERVED_MIN_COUNT)), rule.get("max_age_days"), sightings)
    for text, reason in problems:
        print(f"ATTENZIONE: {text} [{reason}]")
    seen_enough = obs
    obs = credible_pairs(obs, sightings, alln, float(rule.get("one_way_min_db", ONE_WAY_MIN_DB)), workers)
    if len(obs) < len(seen_enough):
        print(f"link visti dal bot in un solo verso e molto sotto la previsione, non contati: {len(seen_enough) - len(obs)}")
    L: dict = {}

    def source_pair_ok(a, b):
        """The departure's antenna may see only part of the horizon ([source].sector_deg)."""
        if a.role == "source":
            return _in_sector(bearing(a, b), source_sector)
        if b.role == "source":
            return _in_sector(bearing(b, a), source_sector)
        return True

    dropped = []
    if explicit_source or bb.get("require_connected", True):
        backbone, dropped = connected_backbone(backbone, maxkm, workers, log=print,
                                               min_margin_db=min_margin, strong_db=strong_db,
                                               observed=obs, L=L, pair_ok=source_pair_ok)
        if explicit_source:
            # repeaters the departure does not reach may still be relays of a chain with new nodes
            print(f"repeater raggiungibili dalla partenza: {len(backbone) - 1}; gli altri "
                  f"{len(dropped)} restano utilizzabili come relay ({time.time()-t0:.0f}s)")
            for n in dropped:
                n.role = "existing"
            reusable, dropped = dropped + reusable, []
        else:
            print(f"backbone collegato ai nodi verificati: {len(backbone)}; scartati {len(dropped)} "
                  f"non raggiungibili ({time.time()-t0:.0f}s)")
            if dropped:
                print("  scartati: " + ", ".join(sorted(b.name for b in dropped)[:40]))

    def target_pair_ok(a, b):
        """The arrival's antenna may see only part of the horizon ([target].sector_deg)."""
        if a.role == "target":
            return _in_sector(bearing(a, b), sector)
        if b.role == "target":
            return _in_sector(bearing(b, a), sector)
        return True

    # the arrival's network: active repeaters outside the departure's network that reach the arrival
    # (observed or predicted links, no hop limit); a chain may end on any of them
    bnet = []
    cand_b = [n for n in reusable if n.role == "existing"] + dropped
    if cand_b:
        kept_b, _ = connected_backbone([target] + cand_b, maxkm, workers, log=print,
                                       min_margin_db=min_margin, strong_db=strong_db, observed=obs, L=L,
                                       pair_ok=target_pair_ok, seeds=[target], reach_key="reach_b")
        bnet = [n for n in kept_b if n is not target]
        for n in bnet:
            n.role = "bnet"
        taken_b = {n.key for n in bnet}
        reusable = [n for n in reusable if n.key not in taken_b]
        dropped = [n for n in dropped if n.key not in taken_b]
    print(f"repeater che raggiungono l'arrivo fuori dalla rete di partenza: {len(bnet)}")

    def target_pairs(nodes):
        return [(target, n) for n in nodes
                if (target.key, n.key) not in L and _km(target, n) <= maxkm
                and _in_sector(bearing(target, n), sector)
                and (n.role != "source" or _in_sector(bearing(n, target), source_sector))]

    def ok(a, b):
        r = L.get((a.key, b.key))
        return r is not None and (r.margin >= min_margin or frozenset((a.key, b.key)) in obs)

    backbone_by_key = {n.key: n for n in backbone + bnet + [target]}
    prefer_discreet = bool(cfg.get("discreet", {}).get("prefer", True))

    def score(ch):
        return chain_score(ch, L, backbone_by_key, prefer_discreet, strong_db, hop_cost,
                           observed=obs, observed_floor=min_margin)

    # 0) is the arrival already reached by the existing network?
    L.update(compute_links(target_pairs(backbone), workers, reject_below=min_margin))
    direct = [[b, target] for b in backbone if ok(b, target)]
    best_direct = min((score(ch)[0] for ch in direct), default=None)
    covered = best_direct is not None
    solid = covered and best_direct.cost == 0
    search = not solid or bool(cfg.get("coverage", {}).get("search_if_covered", False))
    # where the two networks come closest: the gap new repeaters have to bridge
    ga, gb = min(((a, b) for a in backbone for b in [target] + bnet), key=lambda p: _km(*p))
    for n in backbone + bnet:
        for reach in (n.info.get("reach"), n.info.get("reach_b")):
            if reach and (seen := sightings.get(frozenset((n.key, reach.get("via"))))):
                reach["seen"] = seen
    coverage = {"covered": covered, "solid": solid, "searched": search, "observed": obs, "seen_enough": seen_enough, "sightings": sightings,
                "network": len(backbone) - explicit_source, "bnet": bnet,
                "warnings": [text for text, _ in problems],
                "gap": {"a": ga.name, "b": gb.name, "km": round(_km(ga, gb), 1)}}
    if not covered:
        print("l'arrivo non è raggiungibile dalla rete esistente senza repeater nuovi")
    elif solid:
        print(f"l'arrivo è già raggiungibile dalla rete esistente ({len(direct)} agganci), senza salti "
              "deboli solo previsti" + ("" if search else ": niente ricerca di siti nuovi"))
    else:
        print(f"l'arrivo è raggiungibile dalla rete esistente solo con salti deboli solo previsti "
              f"({len(direct)} agganci): cerco anche catene con repeater nuovi")
    if not covered:
        print(f"le due reti sono più vicine fra {ga.name} e {gb.name}: {_km(ga, gb):.1f} km")
    auto = cfg["gap"].get("auto") if search else None
    # the corridor: narrow first when the scenario asks for it (``start_km``), then the whole ``pad_km``
    pads: list = [None]
    if auto:
        pads = [float(auto.get("pad_km", 30))]
        if 0 < float(auto.get("start_km", 0)) < pads[0]:
            pads.insert(0, float(auto["start_km"]))
    max_new = int(c["max_new_nodes"])
    search_cfg = cfg.get("search", {})
    engine = search_cfg.get("engine", DEFAULT_ENGINE)
    if engine not in ("labels", "enum"):
        raise ValueError(f"[search].engine sconosciuto: {engine}")
    extra_new = search_cfg.get("extra_new")
    # a chain ending on the arrival's network continues along that repeater's path to the arrival
    by_b = {n.key: n for n in bnet + [target]}

    def tail(x):
        out = [x]
        while out[-1] is not target:
            out.append(by_b[out[-1].info["reach_b"]["via"]])
        return out

    tails = {x.key: tail(x) for x in bnet}
    missing = {(a.key, b.key): (a, b) for t in tails.values() for a, b in zip(t, t[1:])
               if (a.key, b.key) not in L}
    L.update(compute_links(list(missing.values()), workers))
    ranker = Ranker(L, backbone_by_key, prefer_discreet, strong_db, hop_cost, obs, min_margin, tails)

    def explore(pad):
        """New sites and ranked chains with the corridor ``pad`` km wide on each side (None: the fixed
        area of the scenario). Links already in L are reused."""
        area = None
        if pad:
            tiles, keep, cfg["gap"]["bbox"] = ribbon(ga, gb, pad)
            area = (tiles, keep)
            print(f"zona dei siti nuovi: fascia di {pad:.0f} km attorno al tratto {ga.name} – {gb.name} "
                  f"({_km(ga, gb):.0f} km), {len(tiles)} riquadri da {cand_mod.osm.TILE}°")
        endpoints = {(n.lat, n.lon) for n in (source, target)} if explicit_source else set()
        new = new_sites(cfg, endpoints, log=print, area=area) if search else []
        if new:
            dem.elevation([n.lat for n in new], [n.lon for n in new])
        relay = reusable + new if search else []
        print(f"siti nuovi accessibili {len(new)}, repeater riutilizzabili {len(reusable) if search else 0}  "
              f"({time.time()-t0:.0f}s)")

        # what a chain still needs, from geometry alone, after a relay: towards the arrival (and its
        # network) and back to the departure's network; links no chain within the limits can use are skipped
        to_end = hop_bounds([target] + bnet, relay, relay + backbone, maxkm)
        from_net = hop_bounds(backbone, relay, relay, maxkm)
        weight = {n.key: int(n.role == "new") for n in relay}
        print(f"margine minimo richiesto per i link previsti: {min_margin:.1f} dB")

        def chains_within(k: int, relays: int | None = None):
            """Chains with at most k new nodes: 1) arrival links (sector-filtered) and 2) network links
            to the relays that can still be part of one, then the chain search."""
            mr = relays or int(c.get("max_relays", k + 1))

            def fits(n, lb):
                return weight[n.key] + lb[n.key].new <= k and 1 + lb[n.key].relays <= mr

            tl_pairs = [(x, n) for x, n in target_pairs(relay) if fits(n, from_net)] + [
                (x, n) for x in bnet for n in relay
                if (x.key, n.key) not in L and _km(x, n) <= maxkm and fits(n, from_net)]
            bl_pairs = [(b, n) for b in backbone for n in relay
                        if (b.key, n.key) not in L and _km(b, n) <= maxkm and source_pair_ok(b, n)
                        and fits(n, to_end)]
            print(f"link da calcolare: target {len(tl_pairs)}, backbone {len(bl_pairs)}")
            L.update(compute_links(tl_pairs + bl_pairs, workers, reject_below=min_margin))
            print(f"  fatto ({time.time()-t0:.0f}s)")
            print(f"catene con al massimo {k} nodi nuovi e {mr} relay "
                  f"(ricerca {'a etichette' if engine == 'labels' else 'per elenco completo'})")
            return find_chains(backbone, relay, target, L, min_margin, max_new=k, max_relays=mr, maxkm=maxkm,
                               links=lambda pairs: compute_links(pairs, workers, reject_below=min_margin),
                               log=print, observed=obs, exits=bnet,
                               ranker=ranker if engine == "labels" else None, bounds=(from_net, to_end))

        if extra_new is None:
            chains = chains_within(max_new)
        else:
            # adaptive budget: the fewest new nodes that give a chain, found by raising the budget from
            # the geometric bound, then ``extra_new`` more for the alternatives (at most max_new_nodes)
            k = min(max_new, min((to_end[b.key].new for b in backbone), default=max_new))
            while True:
                chains = chains_within(k)
                if chains or k >= max_new:
                    break
                k += 1
            if chains:
                need = min(sum(n.role == "new" for n in ch) for ch in chains)
                final = min(max_new, need + int(extra_new))
                print(f"budget adattivo: la catena più economica ha {need} nodi nuovi, ricerca fino a {final} "
                      f"(massimo {max_new})")
                if final > k:
                    chains = chains_within(final)
                # the relay limit grows with the new nodes: a chain with fewer of them and more existing
                # repeaters may have been left out
                while need > 1 and "max_relays" not in c and need < SAVING_RELAYS:
                    print(f"con più repeater esistenti bastano {need - 1} nodi nuovi?")
                    fewer = chains_within(need - 1, SAVING_RELAYS)
                    if not fewer:
                        break
                    chains = fewer + chains
                    need = min(sum(n.role == "new" for n in ch) for ch in fewer)
        chains = [ch if ch[-1] is target else ch[:-1] + tails[ch[-1].key] for ch in chains]
        missing = {(a.key, b.key): (a, b) for ch in chains for a, b in zip(ch, ch[1:]) if (a.key, b.key) not in L}
        L.update(compute_links(list(missing.values()), workers))
        print(f"catene trovate: {len(chains)}, {sum(ch[-2].role == 'bnet' for ch in chains)} attraverso la rete "
              f"dell'arrivo  ({time.time()-t0:.0f}s)")
        scored = sorted(((score(ch), ch) for ch in chains), key=lambda x: x[0][0])
        # diversity: best chain per set of relay nodes, keep first per relay set; the anchors of the
        # chains it hides are kept as alternatives (same new sites, different existing repeater)
        seen, shown, per_site, alts = set(), [], {}, {}
        for i, ((s, hops), ch) in enumerate(scored):
            relays = tuple(n.key for n in ch[1:-1])
            if relays in seen:
                if relays in alts and ch[0].key not in {a.key for a, _ in alts[relays][1]}:
                    alts[relays][1].append((ch[0], hops[0]))
                continue
            seen.add(relays)
            # diversity: at most 2 chains sharing the same relay node (the arrival's own network is
            # not a choice: often a single repeater near the arrival carries every chain)
            sites = [n.key for n in ch[1:-1] if n.role != "bnet"]
            if any(per_site.get(k, 0) >= 2 for k in sites):
                continue
            for k in sites:
                per_site[k] = per_site.get(k, 0) + 1
            alts[relays] = (i, [])
            shown.append(i)
        # the alternatives are chosen among every chain and shown even when diversity hid them
        alt = alternatives([sc for (sc, _), _ in scored], [ch for _, ch in scored])
        return new, relay, scored, alts, shown, alt

    for pad in pads:
        new, relay, scored, alts, shown, alt = explore(pad)
        if pad == pads[-1] or narrow_is_enough(scored[0][0][0] if scored else None, alt):
            break
        print(f"fascia di {pad:.0f} km non sufficiente: allargo a {pads[-1]:.0f} km")
    coverage["corridor"] = {"km": pad, "max_km": pads[-1]} if pad else None
    t_ok = [n for n in relay if ok(target, n)]
    b_ok = {n.key: [b for b in backbone if ok(b, n)] for n in relay}
    print(f"relay che vedono il target: {len(t_ok)}; relay agganciati al backbone: "
          f"{sum(1 for v in b_ok.values() if v)}")

    extra = {i for i in (alt.margin, alt.access, *alt.pareto, *(alt.redundant or ())) if i is not None}
    shown = sorted(set(shown) | extra)
    own_alts = {i: a[:ALT_HOOKS] for i, a in alts.values()}
    best = full_hops([(*scored[i][0], scored[i][1], own_alts.get(i, [])) for i in shown], workers)
    pos = {i: p for p, i in enumerate(shown)}
    alt = Alternatives(pos.get(alt.margin), pos.get(alt.access), [pos[i] for i in alt.pareto],
                       tuple(pos[i] for i in alt.redundant) if alt.redundant else None)
    print(f"alternative: frontiera di Pareto {len(alt.pareto)} catene, "
          f"coppia ridondata {'trovata' if alt.redundant else 'assente'}")
    # diagnostics
    print("\nrelay che vedono il target (margine verso il target):")
    for n in sorted(t_ok, key=lambda n: -L[(target.key, n.key)].margin):
        r = L[(target.key, n.key)]
        hb = sorted(b_ok[n.key], key=lambda b: -L[(b.key, n.key)].margin)[:2]
        print(f"  {n.name[:40]:40s} {r.dist_km:5.1f} km {r.margin:5.1f} dB  "
              f"agganci diretti al backbone: {[b.name for b in hb] or '-'}")
    for n in (n for n in relay if n.role != "new"):
        r = L.get((target.key, n.key))
        to_t = ("non calcolato (fuori settore, distanza o limiti)" if r is None else
                f"sotto {min_margin:.1f} dB (controllo rapido)" if r.coarse else f"{r.margin:.1f} dB")
        print(f"  {n.name}: verso target {to_t}; "
              f"agganci backbone: {[b.name for b in b_ok[n.key]][:3] or '-'}")
    return best, L, (target, backbone, reusable, new, dropped, coverage), alt


# A narrow corridor is enough up to this cost: of 26 routes, none of the 14 with a chain costing 1 or 2
# within 15 km got a cheaper one within 30 km, 6 of the other 12 did (MESHCORE_ITALIA.md, P0.2)
NARROW_MAX_COST = 2


def narrow_is_enough(score: ChainScore | None, alt: Alternatives) -> bool:
    """Whether the chains of the narrow corridor can be kept: a cheap one, and a second one sharing no
    relay with another. Otherwise the search is repeated on the whole corridor."""
    return score is not None and score.cost <= NARROW_MAX_COST and alt.redundant is not None


# relays allowed when looking for a chain that saves a new node by using more existing repeaters. On 26
# routes 6 cost 3% more links and saved a node on one; 8 cost 12% more and saved no other
SAVING_RELAYS = 6


ALT_HOOKS = 3    # alternative anchors kept per chain (same relays, another existing repeater)


def full_hops(best, workers=4):
    """``best`` with the complete LinkResult of every hop and alternative anchor: the search keeps
    only compact Link records, the report needs angles, gains and power."""
    pairs = {}
    for _, _, ch, hooks in best:
        for a, b in zip(ch, ch[1:]):
            pairs.setdefault((a.key, b.key), (a, b))
        for a, _ in hooks:
            pairs.setdefault((a.key, ch[1].key), (a, ch[1]))
    F = compute_links(list(pairs.values()), workers, full=True)
    return [(s, [F[(a.key, b.key)] for a, b in zip(ch, ch[1:])], ch,
             [(a, F[(a.key, ch[1].key)]) for a, _ in hooks]) for s, _, ch, hooks in best]


def alternative_tags(alt: Alternatives | None) -> dict[int, list[str]]:
    """Labels of the alternatives, by index into ``best``."""
    tags: dict[int, list[str]] = {}
    if alt is None:
        return tags
    for i, label in ((alt.margin, "margine massimo"), (alt.access, "accesso più facile")):
        if i is not None:
            tags.setdefault(i, []).append(label)
    for i in alt.pareto:
        tags.setdefault(i, []).append("Pareto")
    for i, label in zip(alt.redundant or (), ("ridondata A", "ridondata B")):
        tags.setdefault(i, []).append(label)
    return tags


def shown_indices(best, top: int, alt: Alternatives | None) -> list[int]:
    """The first ``top`` chains plus every tagged alternative, in ranking order."""
    return sorted(set(range(min(top, len(best)))) | set(alternative_tags(alt)))


def describe_alternatives(best, alt: Alternatives | None) -> list[str]:
    if alt is None or not best:
        return []
    def worst(i):
        return -best[i][0].neg_worst
    def walk(i):
        return max((n.site.walk_min for n in best[i][2] if n.role == "new"), default=0)
    def summary(i):
        s = best[i][0]
        weak = f" + {s.weak_predicted} salti previsti deboli" if s.weak_predicted else ""
        return (f"#{i + 1}, {s.new} nodi nuovi{weak}, salto peggiore {worst(i):.1f} dB, "
                f"a piedi {walk(i):.0f} min")
    lines = ["\nALTERNATIVE (scelte fra tutte le catene trovate)", f"  consigliata: {summary(0)}"]
    for i, label in ((alt.margin, "margine massimo"), (alt.access, "accesso più facile")):
        if i is not None:
            lines.append(f"  {label}: {summary(i)}")
    lines.append("  frontiera di Pareto (nessun'altra catena è migliore insieme su nodi, siti problematici, "
                 "margine e cammino): "
                 + ", ".join(f"#{i + 1}" for i in alt.pareto))
    if alt.redundant:
        i, j = alt.redundant
        a, b = best[i][2], best[j][2]
        news = sum(n.role == "new" for n in a + b)
        shared = a[0].key == b[0].key
        lines.append(f"  soluzione ridondata: #{i + 1} + #{j + 1}, nessun relay in comune, {news} nodi nuovi in "
                     f"tutto, salto peggiore {min(worst(i), worst(j)):.1f} dB, "
                     + (f"stesso aggancio ({a[0].name})" if shared else "agganci diversi"))
    else:
        lines.append("  soluzione ridondata: nessuna coppia di catene senza relay in comune")
    return lines


def ribbon(a, b, pad_km: float):
    """Area for new sites: the band within ``pad_km`` of the segment a-b (a capsule), as the fixed
    OSM tiles it touches, a test for points inside it and its bounding box (s, w, n, e). Unlike a
    box around the segment, its area grows with the length, not the square of it."""
    from shapely import contains_xy, prepare
    from shapely.geometry import LineString, Point, box
    kx = 111.32 * math.cos(math.radians((a.lat + b.lat) / 2))   # local km per degree
    ky = 110.574
    pa, pb = (a.lon * kx, a.lat * ky), (b.lon * kx, b.lat * ky)
    band = (LineString([pa, pb]) if pa != pb else Point(pa)).buffer(pad_km, quad_segs=16)
    prepare(band)
    x0, y0, x1, y1 = band.bounds
    bbox = [y0 / ky, x0 / kx, y1 / ky, x1 / kx]
    tiles = [t for t in cand_mod.tiles_of(bbox)
             if band.intersects(box(t[1] * kx, t[0] * ky, t[3] * kx, t[2] * ky))]
    return tiles, (lambda lat, lon: bool(contains_xy(band, lon * kx, lat * ky))), bbox


def describe_coverage(coverage: dict) -> str:
    if not coverage["covered"]:
        g = coverage.get("gap")
        return ("COPERTURA: la rete esistente non raggiunge l'arrivo senza repeater nuovi"
                + (f"; repeater che raggiungono l'arrivo: {len(coverage.get('bnet', []))}; reti più vicine "
                   f"fra {g['a']} e {g['b']} ({g['km']} km)" if g else ""))
    if coverage["solid"]:
        return ("COPERTURA: l'arrivo è già raggiunto dalla rete esistente, senza salti deboli solo previsti"
                + ("" if coverage["searched"] else "; siti nuovi non cercati"))
    return ("COPERTURA: l'arrivo è raggiunto dalla rete esistente solo con salti deboli solo previsti: "
            "confrontare con le catene con repeater nuovi")


def describe(best, top=15, alt: Alternatives | None = None):
    class_label = ["promettente (modello)", "marginale", "non idoneo"]
    lines = []
    tags = alternative_tags(alt)
    for idx in shown_indices(best, top, alt):
        i = idx + 1
        s, hops, ch, alt_hooks = best[idx]
        n_new, cls, n_dorm, predicted, negworst = s.new, s.cls, s.dormant, s.predicted, s.neg_worst
        origin = ("partenza configurata" if ch[0].role == "source" else
                  f"aggancio: {'PRESUNTO' if predicted else 'osservato/verificato'} ({predicted} salti previsti"
                  + (f", {s.weak_predicted} deboli contati come nodi nuovi" if s.weak_predicted else "") + ")")
        lines.append(f"\n#{i}  nuovi nodi: {n_new}  dormienti: {n_dorm}  "
                     f"link peggiore: {-negworst:.1f} dB ({class_label[cls]})  "
                     f"{origin}: {ch[0].name}"
                     + (f"  [{', '.join(tags[idx])}]" if idx in tags else ""))
        if ch[0].role != "source":
            info0 = ch[0].info or {}
            lines.append(f"    aggancio visto dal bot in {info0.get('bot_paths', 0)} percorsi"
                         + (f", sentito dall'analyzer MeshCore Italia in {info0['analyzer_days']} giorni su 7"
                            + (" (verificato)" if "analyzer" in (info0.get("proven_src") or []) else "")
                            if info0.get("analyzer_days") else ""))
        for n in ch:
            if (n.info or {}).get("bot_silent_since"):
                lines.append(f"      ATTENZIONE: il bot non sente {n.name} dal {n.info['bot_silent_since']}")
        for (a, b), h in zip(zip(ch, ch[1:]), hops):
            lines.append(f"    {a.name[:34]:34s} -> {b.name[:34]:34s} {h.dist_km:5.1f} km  "
                         f"F1 {h.min_fresnel_ratio:5.2f}  margine {h.margin_db['bull']:5.1f} dB")
        for a, h in alt_hooks[:3]:
            lines.append(f"      aggancio alternativo: {a.name[:34]:34s} {h.dist_km:5.1f} km  "
                         f"margine {h.margin_db['bull']:5.1f} dB  bot {(a.info or {}).get('bot_paths', 0)} percorsi")
        for n in ch:
            if n.role == "new":
                st = n.site
                hard = st.hard
                lines.append(f"      sito {st.label()}: {st.lat:.5f},{st.lon:.5f}  {st.ele:.0f} m  "
                             f"a piedi {st.walk_min:.0f} min D+{st.climb_m:.0f} m  fuori sentiero "
                             f"{st.offtrail_m:.0f} m  impianto a {st.winter_lift_km:.1f} km  "
                             f"suolo {st.landcover}  strutture a {st.infra_m:.0f} m"
                             + (f"  ACCESSO {'ALPINISTICO' if hard['climb'] else 'IMPEGNATIVO'}: "
                                f"{'; '.join(hard['why'])}" if hard else "")
                             + ("  CROCE DI VETTA" if st.summit_cross else "")
                             + (f"  RISCHIO RF: {st.rf_risk['m']:.0f} m da {st.rf_risk['label']}"
                                if st.rf_risk else "")
                             + (f"  NON DISCRETO: {', '.join(st.not_discreet)}" if st.not_discreet else "")
                             + (f"  AREA PROTETTA: {', '.join(st.protected)}" if st.protected else ""))
            if n.role == "dormant":
                lines.append(f"      DIPENDE DA nodo dormiente {n.name} (ultima ricezione sulla mappa "
                             f"{n.info.get('last_heard', '?')[:10]})")
    lines += describe_alternatives(best, alt)
    return "\n".join(lines)


def to_geojson(best, top=15, alt: Alternatives | None = None) -> dict:
    feats = []
    for idx in shown_indices(best, top, alt):
        i = idx + 1
        s, hops, ch, _ = best[idx]
        for (a, b), h in zip(zip(ch, ch[1:]), hops):
            feats.append({"type": "Feature", "geometry": {"type": "LineString",
                          "coordinates": [[a.lon, a.lat], [b.lon, b.lat]]},
                          "properties": {"rank": i, "from": a.name, "to": b.name,
                                         "km": round(h.dist_km, 1),
                                         "margin_db": round(h.margin_db["bull"], 1)}})
        for n in ch:
            p = {"rank": i, "name": n.name, "role": n.role}
            if n.site:
                p.update(walk_min=round(n.site.walk_min), climb_m=round(n.site.climb_m),
                     landcover=n.site.landcover, infra_m=round(n.site.infra_m),
                         ele=round(n.site.ele), protected=n.site.protected,
                         hard_access=n.site.hard)
            feats.append({"type": "Feature", "geometry": {"type": "Point",
                          "coordinates": [n.lon, n.lat]}, "properties": p})
    return {"type": "FeatureCollection", "features": feats}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("config", type=Path)
    ap.add_argument("--top", type=int, default=15)
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args()
    best, L, nodes, alt = run(a.config, a.top, a.workers)
    warnings = "".join(f"ATTENZIONE: {w}\n" for w in nodes[-1]["warnings"])
    txt = f"motore {ENGINE_VERSION}\n{warnings}{describe_coverage(nodes[-1])}\n" + describe(best, a.top, alt)
    print(txt)
    out = ROOT / "out"
    out.mkdir(exist_ok=True)
    stem = a.config.stem
    (out / f"{stem}.txt").write_text(txt)
    (out / f"{stem}.geojson").write_text(json.dumps(to_geojson(best, a.top, alt)))
    print(f"\nsalvati out/{stem}.txt e out/{stem}.geojson")


if __name__ == "__main__":
    main()
