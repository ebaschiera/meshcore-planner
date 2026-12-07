"""Find chains from a configured source or the backbone to a target.

Ranking: lexicographic, see ChainScore. First key: new nodes plus the weak model-only hops that tie
the anchor to the verified network, each counted as a node (dormant repeaters count as 0 but are
reported); then worst-link class, dormant repeaters, weak predicted hops, ..., walking time, margins.
"""
from __future__ import annotations

import argparse
import json
import math
import time
import tomllib
from collections import deque
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import NamedTuple
from pathlib import Path

from . import ENGINE_VERSION
from . import candidates as cand_mod
from . import nodes as nodes_mod
from . import rf as rf_mod
from .link import Radio, Station, analyze, verdict

ROOT = Path(__file__).resolve().parent.parent
CLASS_RANK = {"reliable": 0, "marginal": 1, "no": 2}


BOT_RECENT_DAYS = 7.0   # bot evidence counts only if the bot heard the repeater this recently
# A model-only hop between the anchor and the verified network is a node we may have to install if
# it fails: below this margin it costs PREDICTED_HOP_COST new nodes in the ranking ([backbone]
# predicted_hop_strong_db / predicted_hop_cost). Bot pairs within 60 km were seen adjacent 42% of
# the time at 10-20 dB, 54% at 20-30 dB and 77% above 30 dB
# (data/calibration_negatives_2026-12-06.txt, weak negatives: lower bounds).
PREDICTED_HOP_STRONG_DB = 30.0
PREDICTED_HOP_COST = 1.0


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


def _analyze_pair(args):
    a, b = args
    r = analyze(a.station, b.station, Radio(), with_itm=False)
    return a.key, b.key, r


def _endpoint(cfg, role):
    spec = cfg[role]
    name, lat, lon = spec["name"], spec["lat"], spec["lon"]
    hw = cfg["hardware"][spec["hardware"]]
    station = _station(
        name, lat, lon, hw, h_agl=spec["h_agl"],
        clutter_r_m=spec.get("clutter_r_m", hw.get("clutter_r_m") if role == "source" else None),
        position_uncertainty_m=spec.get("position_uncertainty_m", hw.get("position_uncertainty_m", 0)),
        extra={"position_source": "coordinate inserite dall'utente",
               "position_source_type": "declared",
               "height_source": "inserita dall'utente",
               "height_source_type": "declared"},
    )
    return Node(role, name, lat, lon, role, station)


def load_nodes(cfg, log=None):
    hw = cfg["hardware"]
    target = _endpoint(cfg, "target")
    source = _endpoint(cfg, "source") if "source" in cfg else None
    if source and _km(source, target) == 0:
        raise ValueError("Partenza e arrivo devono avere coordinate diverse")
    bb = {} if source else cfg["backbone"]
    freshness_window = cfg.get("freshness", {})
    # a repeater is verified by the bot only when its packets reach the bot regularly (a single
    # packet relayed through it, e.g. a far island bridged once by a 150 km hop, is not enough)
    # and recently: one that went silent keeps its past paths but is no longer trusted
    bot_cfg = cfg.get("backbone", {})
    use_bot = bot_cfg.get("proven_from_bot", True)
    recent_days = float(bot_cfg.get("bot_recent_days", BOT_RECENT_DAYS))
    activity = bot_activity() if use_bot else {}
    now = datetime.now(timezone.utc)

    def refreshed(n):
        return bot_refresh(n, activity.get(n["public_key"][:8]), freshness_window, now)

    backbone = []
    repeaters = nodes_mod.repeaters(tuple(bb["bbox"]), window=freshness_window) if bb else ()
    for n in map(refreshed, repeaters):
        if n["freshness"] in bb["freshness"]:
            backbone.append(Node(n["public_key"][:8], n["adv_name"], n["adv_lat"], n["adv_lon"],
                                 "backbone", _station(n["adv_name"], n["adv_lat"], n["adv_lon"],
                                                      hw["existing"],
                                                      extra={"position_source": "mappa pubblica MeshCore",
                                                             "position_source_type": "declared",
                                                             "height_source": "standard del modello",
                                                             "height_source_type": "assumed"}), info=n))
    proven = [p.lower() for p in bb.get("proven", [])]
    for n in backbone:
        n.info.update(bot_info(activity.get(n.key), now, recent_days))
        src = [lab for lab, ok in (("lista", any(n.name.lower().startswith(p) for p in proven)),
                                   ("bot", well_observed(n.info["bot_paths"], n.info["bot_days"],
                                                         n.info["bot_recent"]))) if ok]
        n.info["proven"] = bool(src)
        n.info["proven_src"] = src
    bbk = {n.key for n in backbone}
    gap = cfg["gap"]["bbox"]
    reusable = []
    endpoints = {(n.lat, n.lon) for n in (source, target) if n is not None}
    for n in map(refreshed, nodes_mod.repeaters(tuple(gap), window=freshness_window)):
        if n["public_key"][:8] in bbk or (source and (n["adv_lat"], n["adv_lon"]) in endpoints):
            continue
        if n["freshness"] in ("active", "dormant", "unknown"):
            role = "dormant"
            if n["freshness"] == "active":
                role = "existing" if source else "backbone"
            node = Node(n["public_key"][:8], n["adv_name"], n["adv_lat"], n["adv_lon"], role,
                        _station(n["adv_name"], n["adv_lat"], n["adv_lon"], hw["existing"],
                                 extra={"position_source": "mappa pubblica MeshCore",
                                        "position_source_type": "declared",
                                        "height_source": "standard del modello",
                                        "height_source_type": "assumed"}),
                        info=dict(n, proven=False))
            (backbone if role == "backbone" else reusable).append(node)
    if use_bot:
        for n in backbone + reusable:
            if "bot_paths" not in n.info:
                n.info.update(bot_info(activity.get(n.key), now, recent_days))
    c = cfg["constraints"]
    disc = cfg.get("discreet", {})
    rf_cfg = dict(cfg.get("rf", {}))
    rf_cfg["known"] = known_transmitters() + list(rf_cfg.get("known", []))
    filtered = bool(hw.get("p1pro", {}).get("rx_filter", False))
    sites = cand_mod.build(tuple(gap), c["max_sac"], with_dem_points=disc.get("dem_points", False), log=log,
                           known_tx=rf_cfg.get("known", []))
    new, rf_excluded = [], 0
    for s in sites:
        if source and (s.lat, s.lon) in endpoints:
            continue
        if s.walk_min > c["max_walk_min"] or s.offtrail_m > c["max_offtrail_m"]:
            continue
        if s.tree_frac > c.get("max_tree_frac", 1.0) and s.kind not in ("comm_tower", "mast"):
            continue   # antenna cannot clear the canopy
        s.rf_risk = rf_mod.risk(s.rf_near, rf_cfg, filtered)
        if s.rf_risk and rf_cfg.get("exclude", False):
            rf_excluded += 1
            continue
        s.not_discreet = discreet_issues(s, disc)
        if disc.get("enabled") and s.not_discreet:
            continue
        pos_source = "massimo locale Copernicus GLO-30" if s.kind == "dem_point" else "feature OpenStreetMap"
        new.append(Node(s.id, s.label(), s.lat, s.lon, "new",
                        _station(s.label(), s.lat, s.lon, hw["p1pro"],
                                 extra={"position_source": pos_source,
                                        "position_source_type": "dataset",
                                        "height_source": "da configurazione hardware",
                                        "height_source_type": "assumed"}), site=s))
    if rf_excluded and log:
        log(f"siti esclusi perché troppo vicini a trasmettitori: {rf_excluded}")
    return target, [source] if source else backbone, reusable, new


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


def bot_activity() -> dict[str, tuple[int, int, str]]:
    """8-char key prefix -> (advert paths, distinct days, last seen) for repeaters seen by the bot."""
    try:
        from .negatives import observations
        obs = observations(nodes_mod.repeaters())
    except Exception:
        return {}
    return {k[:8]: (a.rows, len(a.days), a.last) for k, a in obs.nodes.items()}


def bot_time(value: str | None) -> datetime | None:
    """A bot timestamp (naive = the bot's local time) as an aware UTC datetime."""
    from .observed import BOT_TZ
    try:
        t = datetime.fromisoformat(value or "")
    except ValueError:
        return None
    return (t if t.tzinfo else t.replace(tzinfo=BOT_TZ)).astimezone(timezone.utc)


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
    """Bot evidence for a chain's first node: 0 well observed, 1 seen less often or silent, 2 never seen."""
    info = node.info or {}
    rows, days = info.get("bot_paths", 0), info.get("bot_days", 0)
    if well_observed(rows, days, info.get("bot_recent", False)):
        return 0
    return 1 if rows > 0 else 2


def observed_pairs() -> set[frozenset]:
    """Repeater pairs (8-char key prefixes) seen adjacent in real packet paths by the bot."""
    try:
        from .observed import edges
        es, _ = edges()
    except Exception:
        return set()
    return {frozenset((e["a"]["public_key"][:8], e["b"]["public_key"][:8])) for e in es}


def connected_backbone(backbone, maxkm, workers=4, log=print, min_margin_db=10.0):
    """Keep only backbone repeaters reachable from the proven ones.

    An active repeater on the map is not necessarily part of *our* network (e.g. a separate
    South Tyrol cluster). BFS from the proven nodes over observed edges + predicted links
    (verdict != "no", same criterion as the chains). Returns (kept, dropped).
    """
    seeds = [b for b in backbone if b.info.get("proven")]
    if not seeds:
        log("ATTENZIONE: nessun repeater verificato nel backbone, connettività non controllata")
        return backbone, []
    obs = observed_pairs()
    # reach: how the node is tied to the proven network (shown in the report)
    for b in backbone:
        b.info["reach"] = ({"how": "proven", "src": b.info.get("proven_src"), "depth": 0}
                           if b.info.get("proven") else None)
    reached = {b.key for b in seeds}
    frontier = seeds
    depth = 0
    while frontier:
        depth += 1
        rest = [b for b in backbone if b.key not in reached]
        if not rest:
            break
        nxt = []
        pairs = []
        for b in rest:
            f = next((f for f in frontier if frozenset((b.key, f.key)) in obs), None)
            if f is not None:
                b.info["reach"] = {"how": "observed", "via": f.key, "via_name": f.name,
                                   "km": round(_km(f, b), 1), "depth": depth}
                nxt.append(b)
            else:
                pairs += [(f, b) for f in frontier if _km(f, b) <= maxkm]
        L = compute_links(pairs, workers)
        best: dict[str, tuple] = {}            # strongest predicted link from the frontier
        for f, b in pairs:
            m = L[(f.key, b.key)].margin_db["bull"]
            if m >= min_margin_db and (b.key not in best or m > best[b.key][1]):
                best[b.key] = (f, m, b)
        for f, m, b in best.values():
            b.info["reach"] = {"how": "predicted", "via": f.key, "via_name": f.name,
                               "km": round(_km(f, b), 1), "margin": round(float(m), 1),
                               "verdict": verdict(m), "depth": depth}
            nxt.append(b)
        reached |= {b.key for b in nxt}
        frontier = nxt
    kept = [b for b in backbone if b.key in reached]
    dropped = [b for b in backbone if b.key not in reached]
    return kept, dropped


def predicted_path_margins(node, by_key: dict[str, Node]) -> list[float | None]:
    """Margins of the model-only edges in the recorded path from a backbone node to a proven seed
    (None when the path did not record one)."""
    out, seen, cur = [], set(), node
    while cur and cur.key not in seen:
        seen.add(cur.key)
        reach = (cur.info or {}).get("reach") or {}
        if reach.get("how") == "predicted":
            out.append(reach.get("margin"))
        via = reach.get("via")
        cur = by_key.get(via) if via else None
    return out


def predicted_hops_to_proven(node, by_key: dict[str, Node]) -> int:
    """Count model-only edges in the recorded path from a backbone node to a proven seed."""
    return len(predicted_path_margins(node, by_key))


def weak_predicted_hops(node, by_key: dict[str, Node],
                        strong_db: float = PREDICTED_HOP_STRONG_DB) -> int:
    """Model-only edges to a proven seed whose predicted margin is below ``strong_db``."""
    return sum(1 for m in predicted_path_margins(node, by_key) if m is None or m < strong_db)


class ChainScore(NamedTuple):
    """Lexicographic rank of a chain: lower is better, fields compared in this order.

    A weak model-only hop between the anchor and the verified network counts as a new node: if it
    fails, bridging it takes one. At equal cost the chain with fewer such hops wins, so two new nodes
    on a verified anchor beat one new node on a presumed one.
    """
    cost: float              # new nodes + weak predicted hops x predicted_hop_cost
    cls: int                 # verdict class of the worst hop (CLASS_RANK)
    dormant: int             # dormant repeaters relied upon
    weak_predicted: int      # model-only hops to the verified network below predicted_hop_strong_db
    new: int                 # new nodes to install
    predicted: int           # model-only hops between the anchor and the verified network
    rf_risk: int             # new sites inside a transmitter's desensitisation radius (rf.py)
    non_discreet: int        # new sites that are not discreet, when [discreet].prefer is on
    walk_q: int              # longest walk to a new site, 15-minute steps
    neg_worst: float         # -(worst hop margin)
    anchor: int              # bot evidence on the anchor (anchor_evidence)
    rest: tuple              # -(other hop margins), weakest first


def chain_score(ch, L, backbone_by_key, prefer_discreet: bool = True,
                predicted_strong_db: float = PREDICTED_HOP_STRONG_DB,
                predicted_cost: float = PREDICTED_HOP_COST):
    """Rank of a chain and its hop results.

    Chains that tie on the worst margin prefer an anchor the bot sees often, then compare the
    remaining margins from the weakest up, so two anchors sharing the same bottleneck are never
    ordered by map order. A new site near a powerful transmitter is a penalty, not an exclusion
    (unless the scenario sets ``[rf].exclude``): it can be mitigated with a filter or by moving.
    """
    hops = [L[(a.key, b.key)] for a, b in zip(ch, ch[1:])]
    margins = sorted(h.margin_db["bull"] for h in hops)
    worst = margins[0]
    news = [n for n in ch if n.role == "new"]
    dorm = [n for n in ch if n.role == "dormant"]
    maxwalk = max((n.site.walk_min for n in news), default=0)
    predicted = predicted_hops_to_proven(ch[0], backbone_by_key)
    weak = weak_predicted_hops(ch[0], backbone_by_key, predicted_strong_db)
    rf_risk = sum(1 for n in news if getattr(n.site, "rf_risk", None))
    non_discreet = sum(1 for n in news if getattr(n.site, "not_discreet", None)) if prefer_discreet else 0
    return ChainScore(len(news) + predicted_cost * weak, CLASS_RANK[verdict(worst)], len(dorm), weak,
                      len(news), predicted, rf_risk, non_discreet,
                      round(maxwalk / 15), -worst, anchor_evidence(ch[0]),
                      tuple(-m for m in margins[1:])), hops


def compute_links(pairs, workers=4):
    import multiprocessing as mp
    out = {}
    if not pairs:
        return out
    # spawn: safe when called from a web server thread (fork + threads can deadlock)
    with ProcessPoolExecutor(workers, mp_context=mp.get_context("spawn")) as ex:
        for ka, kb, r in ex.map(_analyze_pair, pairs, chunksize=16):
            out[(ka, kb)] = r
            out[(kb, ka)] = replace(
                r, a=r.b, b=r.a, z_a=r.z_b, z_b=r.z_a,
                obstacle_km=r.dist_km - r.obstacle_km,
                elev_angle_a_deg=r.elev_angle_b_deg, elev_angle_b_deg=r.elev_angle_a_deg,
                gain_a_eff_dbi=r.gain_b_eff_dbi, gain_b_eff_dbi=r.gain_a_eff_dbi,
                erp_a_dbm=r.erp_b_dbm, erp_b_dbm=r.erp_a_dbm,
                prx_ab_dbm=r.prx_ba_dbm, prx_ba_dbm=r.prx_ab_dbm,
                snr_ab_db=r.snr_ba_db, snr_ba_db=r.snr_ab_db,
            )
    return out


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


def find_chains(anchors, relays, target, L, min_margin, *, max_new: int, max_relays: int, maxkm: float,
                links, log=print) -> list[list[Node]]:
    """Every chain anchor -> relays -> target whose hops all keep ``min_margin``, with at most
    ``max_new`` new nodes and ``max_relays`` relays.

    ``L`` must already hold the links from the target to anchors and relays and from the anchors to
    the relays (sector rules apply there). Relay-relay links are computed lazily, meeting in the
    middle: each side (anchors, target) is a layered search over usable links, and the side with
    the smaller frontier is expanded (its frontier linked to every relay in range) until the two
    depths add up to ``max_relays``; the nodes reached by the two sides are then linked to each
    other. Every hop of a chain with k <= max_relays relays has an end expanded within budget on one
    side, or joins the two sides at the split. Pairs that would exceed ``max_new`` (by a lower
    bound of the new nodes on each side) are never computed. With ``max_relays`` = 2 this computes
    the same links as the old 0/1/2-relay search.
    """
    rel = {n.key: n for n in relays}
    weight = {k: int(n.role == "new") for k, n in rel.items()}
    by_key = {**rel, target.key: target, **{a.key: a for a in anchors}}

    def ok(a, b):
        r = L.get((a, b))
        return r is not None and r.margin_db["bull"] >= min_margin

    adj: dict[str, set] = {k: set() for k in rel}       # usable relay-relay links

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
            "T": {k: weight[k] for k in rel if ok(target.key, k)}}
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
        fr, label = front[sd], {k: best[sd][k] for k in front[sd]}
        pairs = pairs_from(fr, rel, lambda u, v: label[u] + weight[v] > max_new)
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
    t1 = [k for k in rel if ok(k, target.key)]
    to_t_new = _relax({k: weight[k] for k in t1}, adj, weight)
    to_t_hops = _relax({k: 1 for k in t1}, adj, {k: 1 for k in rel})
    chains: list[list[Node]] = []

    def extend(path, keys, n_new):
        if len(chains) >= MAX_CHAINS:
            return
        last = path[-1]
        if ok(last.key, target.key) and len(path) > 1:
            chains.append(path + [target])
        nxt = sorted(adj[last.key]) if last.key in rel else [k for k in rel if ok(last.key, k)]
        for k in nxt:
            if k in keys or k not in to_t_new:
                continue
            if n_new + to_t_new[k] > max_new or len(path) - 1 + to_t_hops[k] > max_relays:
                continue
            extend(path + [rel[k]], keys | {k}, n_new + weight[k])

    for a in anchors:
        if ok(a.key, target.key):
            chains.append([a, target])
        extend([a], frozenset(), 0)
    if len(chains) >= MAX_CHAINS:
        log(f"ATTENZIONE: troppe catene, la ricerca si ferma a {MAX_CHAINS}: "
            "ridurre max_relays o il riquadro")
    return chains


def load_cfg(cfg) -> dict:
    if isinstance(cfg, dict):
        return cfg
    return tomllib.loads(Path(cfg).read_text())


def run(cfg_path, top: int = 15, workers: int = 4, log=print):
    cfg = load_cfg(cfg_path)
    print = log  # noqa: A001 - progress goes to the caller's logger
    c = cfg["constraints"]
    min_margin = float(c.get("min_margin_db", Radio().reliable_margin_db))
    t0 = time.time()
    print("repeater esistenti dalla mappa MeshCore...")
    target, backbone, reusable, new = load_nodes(cfg, log=print)
    explicit_source = "source" in cfg
    print(f"punti di partenza {len(backbone)}, repeater riutilizzabili {len(reusable)}, "
          f"siti nuovi accessibili {len(new)}  ({time.time()-t0:.0f}s)")
    from . import dem  # pre-convert every tile in the parent (avoids .npy races in workers)
    alln = [target] + backbone + reusable + new
    dem.elevation([n.lat for n in alln], [n.lon for n in alln])
    dropped = []
    if not explicit_source and cfg["backbone"].get("require_connected", True):
        backbone, dropped = connected_backbone(backbone, c["max_link_km"], workers, log=print,
                                               min_margin_db=min_margin)
        print(f"backbone collegato ai nodi verificati: {len(backbone)}; scartati {len(dropped)} "
              f"non raggiungibili ({time.time()-t0:.0f}s)")
        if dropped:
            print("  scartati: " + ", ".join(sorted(b.name for b in dropped)[:40]))
    sector = cfg["target"].get("sector_deg", [0, 360])
    source_sector = cfg.get("source", {}).get("sector_deg", [0, 360])
    relay = reusable + new
    maxkm = c["max_link_km"]

    # 1) target links (sector-filtered)
    tl_pairs = [(target, n) for n in backbone + relay
                if _km(target, n) <= maxkm and _in_sector(bearing(target, n), sector)
                and (n.role != "source" or _in_sector(bearing(n, target), source_sector))]
    # 2) backbone links to relays
    bl_pairs = [(b, n) for b in backbone for n in relay
                if _km(b, n) <= maxkm
                and (not explicit_source or _in_sector(bearing(b, n), source_sector))]
    print(f"link da calcolare: target {len(tl_pairs)}, backbone {len(bl_pairs)}")
    print(f"margine minimo richiesto per i link previsti: {min_margin:.1f} dB")
    L = compute_links(tl_pairs + bl_pairs, workers)
    print(f"  fatto ({time.time()-t0:.0f}s)")

    def ok(a, b):
        r = L.get((a.key, b.key))
        return r is not None and r.margin_db["bull"] >= min_margin

    t_ok = [n for n in relay if ok(target, n)]
    b_ok = {n.key: [b for b in backbone if ok(b, n)] for n in relay}
    print(f"relay che vedono il target: {len(t_ok)}; relay agganciati al backbone: "
          f"{sum(1 for v in b_ok.values() if v)}")

    max_new = int(c["max_new_nodes"])
    max_relays = int(c.get("max_relays", max_new + 1))
    print(f"catene con al massimo {max_new} nodi nuovi e {max_relays} relay")
    chains = find_chains(backbone, relay, target, L, min_margin, max_new=max_new,
                         max_relays=max_relays, maxkm=maxkm,
                         links=lambda pairs: compute_links(pairs, workers), log=print)
    print(f"catene trovate: {len(chains)}  ({time.time()-t0:.0f}s)")
    backbone_by_key = {n.key: n for n in backbone}

    prefer_discreet = bool(cfg.get("discreet", {}).get("prefer", True))
    bb = cfg.get("backbone", {})
    strong_db = float(bb.get("predicted_hop_strong_db", PREDICTED_HOP_STRONG_DB))
    hop_cost = float(bb.get("predicted_hop_cost", PREDICTED_HOP_COST))
    scored = sorted(((chain_score(ch, L, backbone_by_key, prefer_discreet, strong_db, hop_cost), ch)
                     for ch in chains), key=lambda x: x[0][0])
    # diversity: best chain per set of relay nodes, keep first per relay set; the anchors of the
    # chains it hides are kept as alternatives (same new sites, different existing repeater)
    seen, best, per_site, alts = set(), [], {}, {}
    for (s, hops), ch in scored:
        relays = tuple(n.key for n in ch[1:-1])
        if relays in seen:
            if relays in alts and ch[0].key not in {a.key for a, _ in alts[relays]}:
                alts[relays].append((ch[0], hops[0]))
            continue
        seen.add(relays)
        # diversity: at most 2 chains sharing the same relay node
        if any(per_site.get(k, 0) >= 2 for k in relays):
            continue
        for k in relays:
            per_site[k] = per_site.get(k, 0) + 1
        alts[relays] = []
        best.append((s, hops, ch, alts[relays]))
    # diagnostics
    print("\nrelay che vedono il target (margine verso il target):")
    for n in sorted(t_ok, key=lambda n: -L[(target.key, n.key)].margin_db["bull"]):
        r = L[(target.key, n.key)]
        hb = sorted(b_ok[n.key], key=lambda b: -L[(b.key, n.key)].margin_db["bull"])[:2]
        print(f"  {n.name[:40]:40s} {r.dist_km:5.1f} km {r.margin_db['bull']:5.1f} dB  "
              f"agganci diretti al backbone: {[b.name for b in hb] or '-'}")
    for n in reusable:
        r = L.get((target.key, n.key))
        print(f"  {n.name}: verso target "
              f"{'fuori settore/distanza' if r is None else f'{r.margin_db[chr(98)+chr(117)+chr(108)+chr(108)]:.1f} dB'}; "
              f"agganci backbone: {[b.name for b in b_ok[n.key]][:3] or '-'}")
    return best, L, (target, backbone, reusable, new, dropped)


def describe(best, top=15):
    class_label = ["promettente (modello)", "marginale", "non idoneo"]
    lines = []
    for i, (s, hops, ch, alt) in enumerate(best[:top], 1):
        n_new, cls, n_dorm, predicted, negworst = s.new, s.cls, s.dormant, s.predicted, s.neg_worst
        origin = ("partenza configurata" if ch[0].role == "source" else
                  f"aggancio: {'PRESUNTO' if predicted else 'osservato/verificato'} ({predicted} salti previsti"
                  + (f", {s.weak_predicted} deboli contati come nodi nuovi" if s.weak_predicted else "") + ")")
        lines.append(f"\n#{i}  nuovi nodi: {n_new}  dormienti: {n_dorm}  "
                     f"link peggiore: {-negworst:.1f} dB ({class_label[cls]})  "
                     f"{origin}: {ch[0].name}")
        if ch[0].role != "source":
            lines.append(f"    aggancio visto dal bot in {(ch[0].info or {}).get('bot_paths', 0)} percorsi")
        for n in ch:
            if (n.info or {}).get("bot_silent_since"):
                lines.append(f"      ATTENZIONE: il bot non sente {n.name} dal {n.info['bot_silent_since']}")
        for (a, b), h in zip(zip(ch, ch[1:]), hops):
            lines.append(f"    {a.name[:34]:34s} -> {b.name[:34]:34s} {h.dist_km:5.1f} km  "
                         f"F1 {h.min_fresnel_ratio:5.2f}  margine {h.margin_db['bull']:5.1f} dB")
        for a, h in alt[:3]:
            lines.append(f"      aggancio alternativo: {a.name[:34]:34s} {h.dist_km:5.1f} km  "
                         f"margine {h.margin_db['bull']:5.1f} dB  bot {(a.info or {}).get('bot_paths', 0)} percorsi")
        for n in ch:
            if n.role == "new":
                st = n.site
                lines.append(f"      sito {st.label()}: {st.lat:.5f},{st.lon:.5f}  {st.ele:.0f} m  "
                             f"a piedi {st.walk_min:.0f} min D+{st.climb_m:.0f} m  fuori sentiero "
                             f"{st.offtrail_m:.0f} m  impianto a {st.winter_lift_km:.1f} km  "
                             f"suolo {st.landcover}  strutture a {st.infra_m:.0f} m"
                             + ("  CROCE DI VETTA" if st.summit_cross else "")
                             + (f"  RISCHIO RF: {st.rf_risk['m']:.0f} m da {st.rf_risk['label']}"
                                if st.rf_risk else "")
                             + (f"  NON DISCRETO: {', '.join(st.not_discreet)}" if st.not_discreet else "")
                             + (f"  AREA PROTETTA: {', '.join(st.protected)}" if st.protected else ""))
            if n.role == "dormant":
                lines.append(f"      DIPENDE DA nodo dormiente {n.name} (ultima ricezione sulla mappa "
                             f"{n.info.get('last_heard', '?')[:10]})")
    return "\n".join(lines)


def to_geojson(best, top=15) -> dict:
    feats = []
    for i, (s, hops, ch, _) in enumerate(best[:top], 1):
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
                         ele=round(n.site.ele), protected=n.site.protected)
            feats.append({"type": "Feature", "geometry": {"type": "Point",
                          "coordinates": [n.lon, n.lat]}, "properties": p})
    return {"type": "FeatureCollection", "features": feats}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("config", type=Path)
    ap.add_argument("--top", type=int, default=15)
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args()
    best, L, _ = run(a.config, a.top, a.workers)
    txt = f"motore {ENGINE_VERSION}\n" + describe(best, a.top)
    print(txt)
    out = ROOT / "out"
    out.mkdir(exist_ok=True)
    stem = a.config.stem
    (out / f"{stem}.txt").write_text(txt)
    (out / f"{stem}.geojson").write_text(json.dumps(to_geojson(best, a.top)))
    print(f"\nsalvati out/{stem}.txt e out/{stem}.geojson")


if __name__ == "__main__":
    main()
