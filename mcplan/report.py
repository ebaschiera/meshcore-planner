"""Phase 4: self-contained HTML report (relief map from the DSM, chains, hop profiles, site cards).

No external tiles (artifact CSP): the basemap is a hillshade rendered from Copernicus GLO-30 in Web Mercator,
embedded as a JPEG data URI and shown with Leaflet's imageOverlay.
"""
from __future__ import annotations

import argparse
import base64
import io
import json
import math
from dataclasses import replace
from datetime import date
from pathlib import Path

import numpy as np

from . import ENGINE_VERSION, candidates, dem, doubts, landcover
from . import nodes as nodes_mod
from . import search as search_mod
from . import solar as solar_mod
from .antennas import EU_869_MAX_ERP_DBM, EU_869_MAX_ERP_MW, EU_869_SOURCE, compliant_tx_dbm, erp_dbm
from .link import Radio, analyze, local_max, verdict

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = Path(__file__).with_name("report_template.html")


# ---------- basemap ----------
def _merc_y(lat):
    return np.log(np.tan(np.pi / 4 + np.radians(lat) / 2))


def _landscape(bbox, min_aspect=1.7):
    """Widen a bbox east-west so its Web Mercator width/height is at least min_aspect: the relief
    then fills a wide map frame instead of leaving empty bands at the sides."""
    s, w, n, e = bbox
    height = _merc_y(n) - _merc_y(s)
    need = math.degrees(height * min_aspect)
    if e - w >= need:
        return bbox
    extra = (need - (e - w)) / 2
    return s, w - extra, n, e + extra


def hillshade_datauri(bbox, width=1600, quality=78) -> tuple[str, list]:
    s, w, n, e = bbox
    y0, y1 = _merc_y(s), _merc_y(n)
    height = int(width * (y1 - y0) / np.radians(e - w))
    ys = np.linspace(y1, y0, height)
    lats = np.degrees(2 * np.arctan(np.exp(ys)) - np.pi / 2)
    lons = np.linspace(w, e, width)
    LON, LAT = np.meshgrid(lons, lats)
    z = dem.elevation(LAT.ravel(), LON.ravel()).reshape(LAT.shape)
    z = np.nan_to_num(z, nan=0.0)
    # pixel size in metres (varies with latitude in Mercator; per-row dx)
    dx = (np.radians(lons[1] - lons[0]) * dem.R_EARTH * np.cos(np.radians(lats)))[:, None]
    dy = np.abs(np.gradient(lats)) [:, None] * 111_320
    gy, gx = np.gradient(z)
    sx, sy = gx / dx, -gy / dy
    az, alt = math.radians(315), math.radians(42)
    slope = np.arctan(1.6 * np.hypot(sx, sy))
    aspect = np.arctan2(sy, -sx)
    shade = (np.sin(alt) * np.cos(slope) + np.cos(alt) * np.sin(slope) * np.cos(az - aspect))
    shade = np.clip(shade, 0, 1)
    # hypsometric tint: plain -> pre-alps -> rock -> high
    stops = np.array([0, 300, 900, 1600, 2300, 3200])
    cols = np.array([[214, 222, 206], [205, 214, 192], [196, 204, 180],
                     [212, 206, 190], [226, 222, 214], [244, 244, 246]], float)
    rgb = np.stack([np.interp(z, stops, cols[:, i]) for i in range(3)], -1)
    lit = (0.45 + 0.75 * shade)[..., None]
    img = np.clip(rgb * lit, 0, 255).astype(np.uint8)
    from PIL import Image
    buf = io.BytesIO()
    Image.fromarray(img).save(buf, "JPEG", quality=quality, optimize=True, progressive=True)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode(), [[s, w], [n, e]]


# ---------- profiles ----------
def hop_profile(a, b, npts=360, k=4 / 3, clutter=60.0):
    d, z, _, _ = dem.profile(a.lat, a.lon, b.lat, b.lon, 30.0)
    ra = a.station.clutter_r_m if a.station.clutter_r_m is not None else clutter
    rb = b.station.clutter_r_m if b.station.clutter_r_m is not None else clutter
    dist = d[-1]
    za, zb = local_max(a.lat, a.lon, ra), local_max(b.lat, b.lon, rb)
    z = z.copy()
    z[d <= ra] = np.minimum(z[d <= ra], za)
    z[d >= dist - rb] = np.minimum(z[d >= dist - rb], zb)
    z[0], z[-1] = za, zb
    bulge = d * (dist - d) / (2 * k * dem.R_EARTH)
    ze = z + bulge
    # max-pool to npts so ridges survive downsampling
    edges = np.linspace(0, len(d), npts + 1).astype(int)
    dd = [float(d[i:j].mean()) for i, j in zip(edges[:-1], edges[1:]) if j > i]
    zz = [float(ze[i:j].max()) for i, j in zip(edges[:-1], edges[1:]) if j > i]
    hA, hB = za + a.station.h_agl, zb + b.station.h_agl
    lam = 299_792_458.0 / (Radio().freq_mhz * 1e6)
    return {"d": [round(x / 1000, 3) for x in dd], "z": [round(x, 1) for x in zz],
            "hA": round(hA, 1), "hB": round(hB, 1), "D": round(dist / 1000, 3),
            "f1max": round(0.5 * math.sqrt(lam * dist), 1)}


# ---------- assembly ----------
def place_label(site: dict) -> str:
    """Name of a report site for plain-text listings: an unnamed one gets rounded coordinates, so that
    two "(senza nome)" in one route can be told apart and found on a map."""
    name = site["name"]
    if name.startswith("(senza nome)"):
        return name.replace("(senza nome)", f"(senza nome, {site['lat']:.3f}, {site['lon']:.3f})", 1)
    return name


def full_path(nodes: list[str], sites: dict[str, dict]) -> list[str]:
    """Keys of a chain from the departure (or the verified network) to the arrival: the chain itself
    starts from the repeater it hooks onto, ``reach`` tells how that one is tied to the departure."""
    path = [nodes[0]]
    while True:
        via = (sites[path[0]].get("reach") or {}).get("via")
        if not via or via in path or via not in sites:
            return path + nodes[1:]
        path.insert(0, via)


# The search drops sites under the canopy (max_tree_frac within 30 m); a clearing passes, yet woods
# close by can still shade the panel and cut low links: the report says so.
WOODS_RADIUS_M = 100
WOODS_MIN_SHARE = 0.3


def _woods(site) -> dict | None:
    """Woods around a new site, when they cover enough of its surroundings to be checked on the spot."""
    if site.kind in ("comm_tower", "mast"):
        return None                       # the antenna goes above the canopy
    try:
        share = candidates.tree_share(site.lat, site.lon, WOODS_RADIUS_M)
    except OSError:                       # WorldCover not cached and not reachable: no notice
        return None
    return {"pct": round(share * 100), "m": WOODS_RADIUS_M} if share >= WOODS_MIN_SHARE else None


def _node_json(n):
    o = {"key": n.key, "name": n.name, "lat": round(n.lat, 5), "lon": round(n.lon, 5), "role": n.role}
    st = n.station
    o["inputEvidence"] = {
        "position": st.extra.get("position_source", "non specificata"),
        "positionType": st.extra.get("position_source_type", "assumed"),
        "height": st.extra.get("height_source", "non specificata"),
        "heightType": st.extra.get("height_source_type", "assumed"),
        "antenna": st.extra.get("antenna_source", "non specificata"),
        "antennaType": st.extra.get("antenna_source_type", "assumed"),
        "antennaNote": st.extra.get("antenna_note", ""),
        "positionUncertaintyM": st.position_uncertainty_m,
        "micrositingRadiusM": st.micrositing_radius_m,
        "heightM": round(st.h_agl, 1), "antDbi": round(st.ant_dbi, 1),
    }
    if n.info:
        o["proven"] = bool(n.info.get("proven"))
        if "bot_paths" in n.info:
            o["botPaths"], o["botDays"] = n.info["bot_paths"], n.info["bot_days"]
            o["botLast"] = n.info.get("bot_last", "")[:10]
            if n.info.get("bot_silent_since"):
                o["botSilentSince"] = n.info["bot_silent_since"]
        if n.info.get("analyzer_days"):
            o["anDays"] = n.info["analyzer_days"]
        if n.info.get("heard_by") == "bot":
            o["heardBy"] = "bot"
        o["last"] = (n.info.get("last_heard") or "")[:10]
        o["freshness"] = n.info.get("freshness")
        if n.info.get("reach"):
            o["reach"] = n.info["reach"]
        if n.info.get("reach_b") and n.role == "bnet":
            o["reachB"] = n.info["reach_b"]
    if n.site:
        s = n.site
        o.update(kind=s.kind, ele=round(s.ele), walk=round(s.walk_min), climb=round(s.climb_m),
                 off=round(s.offtrail_m), lift=round(s.winter_lift_km, 1), protected=s.protected,
                 osm=s.id, cover=landcover.NAMES.get(s.landcover, "n.d."),
                 infra=None if not math.isfinite(s.infra_m) else round(s.infra_m),
                 cross=bool(s.summit_cross), rf=s.rf_risk, notDiscreet=s.not_discreet,
                 woods=_woods(s), hard=s.hard, trail=s.approach.get("difficulty"),
                 trailUnknownM=s.approach.get("unknown_m", 0))
    return o


class NoChain(RuntimeError):
    pass


# The pessimistic scenario already stacks every worst case: there the link only has to close.
ROBUST_MIN_MARGIN_DB = 0.0

UNCERTAINTY_SCENARIOS = {
    "pessimistic": {"label": "pessimistico", "k": 1.0, "height_delta_m": -1.0,
                    "system_loss_delta_db": 3.0, "position_mode": "worst"},
    "nominal": {"label": "nominale", "k": 4 / 3, "height_delta_m": 0.0,
                "system_loss_delta_db": 0.0, "position_mode": "nominal"},
    "favorable": {"label": "favorevole", "k": 1.6, "height_delta_m": 2.0,
                  "system_loss_delta_db": -3.0, "position_mode": "best"},
}


def _offset_station(st, north_m: float, east_m: float):
    return replace(st, lat=st.lat + north_m / 111_320.0,
                   lon=st.lon + east_m / (111_320.0 * math.cos(math.radians(st.lat))))


def _station_positions(st, radius_m: float):
    if radius_m <= 0:
        return [st]
    return [st, _offset_station(st, radius_m, 0), _offset_station(st, -radius_m, 0),
            _offset_station(st, 0, radius_m), _offset_station(st, 0, -radius_m)]


def _scenario_hop(a, b, spec: dict):
    """Evaluate one hop under an uncertainty scenario, including endpoint position sampling.

    Each station keeps the clutter radius the search used (its own, or analyze's default): the
    nominal margin comes from that model, and dropping the radius only here put a mapped repeater on
    the raw DSM of its declared point, so a "favorable" case could come out 35 dB below the nominal."""
    sa = replace(a.station, h_agl=max(0.5, a.station.h_agl + spec["height_delta_m"]))
    sb = replace(b.station, h_agl=max(0.5, b.station.h_agl + spec["height_delta_m"]))
    if spec["position_mode"] == "worst":
        pa = _station_positions(sa, sa.position_uncertainty_m)
        pb = _station_positions(sb, sb.position_uncertainty_m)
    elif spec["position_mode"] == "best":
        pa = _station_positions(sa, sa.micrositing_radius_m)
        pb = _station_positions(sb, sb.micrositing_radius_m)
    else:
        pa, pb = [sa], [sb]
    radio = replace(Radio(), system_loss_db=Radio().system_loss_db + spec["system_loss_delta_db"])
    results = [analyze(x, y, radio, k=spec["k"], with_itm=False)
               for x in pa for y in pb]
    pick = min if spec["position_mode"] == "worst" else max
    return pick(results, key=lambda r: r.margin_db["bull"])


def _uncertainty_scenarios(ch, nominal_hops, min_margin_db: float, observed=None) -> list[dict]:
    """Worst hop under each scenario. A hop the bot saw (``observed``, one flag per hop) worked in
    reality: it is not recomputed and passes every scenario."""
    observed = observed or [False] * len(nominal_hops)
    out = []
    for key, spec in UNCERTAINTY_SCENARIOS.items():
        threshold = ROBUST_MIN_MARGIN_DB if key == "pessimistic" else min_margin_db
        if key == "nominal":
            hops = nominal_hops
        else:
            hops = [h if seen else _scenario_hop(a, b, spec)
                    for (a, b), h, seen in zip(zip(ch, ch[1:]), nominal_hops, observed)]
        margins = [max(float(h.margin_db["bull"]), threshold) if seen else float(h.margin_db["bull"])
                   for h, seen in zip(hops, observed)]
        out.append({"key": key, "label": spec["label"], "worst": round(min(margins), 1),
                    "threshold": threshold, "pass": min(margins) >= threshold,
                    "hops": [round(m, 1) for m in margins],
                    "k": round(spec["k"], 3), "heightDelta": spec["height_delta_m"],
                    "systemLossDelta": spec["system_loss_delta_db"],
                    "positionMode": spec["position_mode"]})
    return out


def _antenna_scenarios(ch, hops, current_gain: float, gains=(2.0, 4.0, 6.0), observed=None,
                       observed_floor: float = 10.0) -> list[dict]:
    """Sensitivity of the chain to new-repeater antenna gain.

    Path loss, TX power, target/existing antennas and cable losses stay fixed. A new repeater
    contributes its gain once to an edge endpoint, so an edge between two new repeaters gets
    twice the gain delta. This remains a scalar-gain comparison, not a radiation-pattern model.
    A hop seen by the bot (``observed``) counts with at least ``observed_floor``, as in the ranking.
    """
    out = []
    floor = Radio().snr_floor_db()
    observed = observed or [False] * len(hops)

    def eff(m, seen):
        return max(m, observed_floor) if seen else m
    for gain in sorted(set(float(g) for g in (*gains, current_gain))):
        margins = []
        for (a, b), hop in zip(zip(ch, ch[1:]), hops):
            dab = dba = 0.0
            for node, is_tx_ab in ((a, True), (b, False)):
                if node.role != "new":
                    continue
                st = node.station
                dg = gain - st.ant_dbi
                old_tx = compliant_tx_dbm(st.tx_dbm, st.ant_dbi, st.loss_db, Radio().max_erp_dbm)
                new_tx = compliant_tx_dbm(st.tx_dbm, gain, st.loss_db, Radio().max_erp_dbm)
                dtx = new_tx - old_tx
                # The station antenna contributes dg on receive and dg+dtx on transmit.
                if is_tx_ab:
                    dab += dg + dtx
                    dba += dg
                else:
                    dab += dg
                    dba += dg + dtx
            margins.append(min(hop.snr_ab_db["bull"] + dab,
                               hop.snr_ba_db["bull"] + dba) - floor)
        worst = min(eff(m, seen) for m, seen in zip(margins, observed))
        out.append({"gain": gain, "worst": round(worst, 1), "delta": round(worst - min(
                    eff(float(h.margin_db["bull"]), seen) for h, seen in zip(hops, observed)), 1),
                    "verdict": verdict(worst),
                    "base": gain == float(current_gain)})
    return out


def _alternatives_json(best, alt) -> dict | None:
    """Ranks (1-based) of the alternative chains and a summary of the redundant pair."""
    if alt is None:
        return None
    rank = lambda i: None if i is None else i + 1
    out = {"margin": rank(alt.margin), "access": rank(alt.access),
           "pareto": [i + 1 for i in alt.pareto], "redundant": None}
    if alt.redundant:
        i, j = alt.redundant
        a, b = best[i][2], best[j][2]
        out["redundant"] = {"ranks": [i + 1, j + 1],
                            "new": sum(n.role == "new" for n in a + b),
                            "worst": round(min(-best[i][0].neg_worst, -best[j][0].neg_worst), 1),
                            "sharedHook": a[0].key == b[0].key}
    return out


def _solar_checks(sites: dict, keys: list, west_wall: bool, log) -> tuple[dict, list]:
    """Winter check of the sites ``keys`` -> (results by site, sites whose data could not be had). The
    chains do not depend on it: when PVGIS or Open-Meteo is down the report goes on without."""
    solar, missing, down = {}, [], False
    for k in keys:
        st = sites[k]
        # a panel on a west wall (e.g. a terrace shaded to the east) only when the scenario says so
        west = k == "target" and west_wall
        ov = {"tilt_deg": 90.0, "aspect_deg": 90.0} if west else {}
        res = {}
        # the variants change the battery and the box, not the panel: one series for all of them
        try:
            series = solar_mod.site_series(st["lat"], st["lon"], solar_mod.SolarSystem(**ov),
                                           cached_only=down)
        except solar_mod.Unavailable as e:
            missing.append(k)
            if not down:
                log(f"verifica solare non disponibile: {e}")
            down = down or e.down
            continue
        for vname, v in solar_mod.VARIANTS.items():
            r = solar_mod.simulate(st["name"], st["lat"], st["lon"], solar_mod.SolarSystem(**{**ov, **v}),
                                   series=series)
            res[vname[0]] = {"label": vname[2:], "off_h": r.downtime_h_by_month,
                             "off_total": round(sum(r.downtime_h_by_month)),
                             "worst": r.worst_outage_h, "blocked": r.blocked_frac_by_month,
                             "pv": r.pv_wh_day_by_month, "t": r.t_mean_by_month}
        solar[k] = {"orient": "verticale, rivolto a ovest" if west else "70°, rivolto a sud",
                    "variants": res}
    return solar, missing


def build(cfg_path, top: int = 8, solar_top_sites: int = 10, log=print) -> dict:
    cfg = search_mod.load_cfg(cfg_path)
    best, L, (target, backbone, reusable, new, dropped, coverage), alt = search_mod.run(cfg, log=log)
    observed = coverage["observed"]
    if not best:
        g = coverage["gap"]
        raise NoChain(f"Nessuna catena trovata con al massimo {cfg['constraints']['max_new_nodes']} nodi "
                      f"nuovi ({len(new)} siti accessibili valutati). Le due reti sono più vicine fra "
                      f"{g['a']} e {g['b']}, a {g['km']} km. Prova ad allargare il settore dell'antenna, "
                      f"il tempo a piedi massimo, il numero di nodi nuovi o a togliere la modalità discreta."
                      + "".join(f" Attenzione: {w}." for w in coverage["warnings"]))
    bnet = coverage["bnet"]
    by_key = {n.key: n for n in backbone + bnet + [target]}
    chains = []
    sites = {}
    new_hw = cfg["hardware"]["p1pro"]
    min_margin_db = float(cfg["constraints"].get("min_margin_db", Radio().reliable_margin_db))
    log("scenari di incertezza per le catene migliori...")
    tags = search_mod.alternative_tags(alt)
    for idx in search_mod.shown_indices(best, top, alt):
        rank = idx + 1
        s, hops, ch, alt_hooks = best[idx]
        n_new, cls, n_dorm, predicted_hops, negworst = s.new, s.cls, s.dormant, s.predicted, s.neg_worst
        hj = []
        for (a, b), h in zip(zip(ch, ch[1:]), hops):
            hj.append({"from": a.key, "to": b.key, "km": round(h.dist_km, 1),
                       "observed": frozenset((a.key, b.key)) in observed,
                       "seen": coverage.get("sightings", {}).get(frozenset((a.key, b.key))),
                       "f1": round(h.min_fresnel_ratio, 2), "cls": h.los_class,
                       "margin": round(h.margin_db["bull"], 1),
                       "verdict": verdict(h.margin_db["bull"]),
                       "radio": {"angleFrom": round(h.elev_angle_a_deg, 2),
                                 "angleTo": round(h.elev_angle_b_deg, 2),
                                 "gainFrom": round(h.gain_a_eff_dbi, 2),
                                 "gainTo": round(h.gain_b_eff_dbi, 2),
                                 "erpFrom": round(h.erp_a_dbm, 2), "erpTo": round(h.erp_b_dbm, 2)},
                       "evidence": {"terrain": "Copernicus GLO-30 (dataset)",
                                    "propagation": "Bullington P.526 (modello)",
                                    "radio": "parametri configurati/assunti per ciascun nodo"},
                       "profile": hop_profile(a, b)})
        for n in ch:
            sites.setdefault(n.key, _node_json(n))
        seen = [frozenset((a.key, b.key)) in observed for a, b in zip(ch, ch[1:])]
        uncertainty = _uncertainty_scenarios(ch, hops, min_margin_db, seen)
        ex = search_mod.exit_node(ch)
        robust = next(s["pass"] for s in uncertainty if s["key"] == "pessimistic")
        chains.append({"rank": rank, "new": n_new, "worst": round(-negworst, 1),
                       "worstVerdict": ["reliable", "marginal", "no"][cls],
                       "proven": search_mod.predicted_hops_to_proven(ch[0], by_key) == 0,
                       "exit": ex.key if ex else None,
                       "exitPredicted": search_mod.predicted_hops_to_proven(ex, by_key, "reach_b") if ex else 0,
                       "predictedHops": predicted_hops, "weakPredictedHops": s.weak_predicted,
                       "robust": robust, "hook": ch[0].name,
                       "rfRisk": s.rf_risk, "nonDiscreet": s.non_discreet,
                       "hardAccess": sum(1 for n in ch if n.role == "new" and n.site.hard),
                       "altHooks": [{"name": a.name, "km": round(h.dist_km, 1),
                                     "margin": round(h.margin_db["bull"], 1),
                                     "botPaths": (a.info or {}).get("bot_paths", 0)} for a, h in alt_hooks[:3]],
                       "tags": tags.get(idx, []),
                       "nodes": [n.key for n in ch], "hops": hj,
                       "antennaScenarios": _antenna_scenarios(ch, hops, new_hw["ant_dbi"], observed=seen,
                                                              observed_floor=min_margin_db),
                       "uncertaintyScenarios": uncertainty})
    shown = [best[i][2] for i in search_mod.shown_indices(best, top, alt)]
    misplaced = doubts.annotate(shown, by_key, coverage["seen_enough"], cfg["hardware"]["existing"], log) if observed else {}
    # solar for new sites: the first chain, then the alternatives, then the others; + target
    order = []
    for c in sorted(chains, key=lambda c: (c["rank"] > 1 and not c["tags"], c["rank"])):
        for k in c["nodes"]:
            if sites[k]["role"] == "new" and k not in order:
                order.append(k)
    log(f"verifica solare di {min(len(order), solar_top_sites) + (search_mod.endpoint_kind(target) == 'point')} siti...")
    # the arrival gets a solar check only when it is a station of its own (not a companion or a
    # mapped repeater)
    solar_keys = order[:solar_top_sites] + (["target"] if search_mod.endpoint_kind(target) == "point" else [])
    solar, solar_missing = _solar_checks(sites, solar_keys, bool(cfg["target"].get("solar_west_wall", False)), log)
    # the departure is in the data even when every chain starts from a repeater it reaches
    src_node = next((n for n in backbone if n.role == "source"), None)
    if src_node is not None:
        sites.setdefault("source", _node_json(src_node))
    source = sites.get("source")
    existing = [_node_json(n) for n in backbone + reusable + bnet if n.role != "source"]
    by_site = {n["key"]: n for n in existing} | sites
    for c in chains:
        c["path"] = full_path(c["nodes"], by_site)
        c["route"] = [place_label(by_site[k]) for k in c["path"]]
    pts = [(n["lat"], n["lon"]) for n in list(sites.values()) + existing]
    home = cfg.get("home") if source is None else None
    if home:
        pts.append((home["lat"], home["lon"]))
    la = [p[0] for p in pts]
    lo = [p[1] for p in pts]
    bbox = _landscape((min(la) - 0.15, min(lo) - 0.08, max(la) + 0.15, max(lo) + 0.08))
    log("rilievo ombreggiato...")
    img, bounds = hillshade_datauri(bbox)
    target_hw = search_mod.endpoint_hw(cfg, "target")
    existing_hw = cfg["hardware"]["existing"]
    def hw_json(hw, h_agl=None):
        tx = float(hw["tx_dbm"])
        gain, loss = float(hw["ant_dbi"]), float(hw["loss_db"])
        tx_eff = compliant_tx_dbm(tx, gain, loss, EU_869_MAX_ERP_DBM)
        return {"tx_dbm": tx, "effective_tx_dbm": round(tx_eff, 2), "ant_dbi": gain,
                "loss_db": loss, "h_agl": hw["h_agl"] if h_agl is None else h_agl,
                "beamwidth_deg": hw.get("ant_beamwidth_deg"), "tilt_deg": hw.get("ant_tilt_deg", 0),
                "preset": hw.get("ant_preset", "custom"),
                "sourceType": hw.get("ant_source_type", "assumed"),
                "source": hw.get("ant_source", "non specificata"),
                "erp_dbm": round(erp_dbm(tx_eff, gain, loss), 2),
                "tx_limited": tx_eff < tx - 1e-9}
    radio = {
        "target": hw_json(target_hw, target.station.h_agl),
        "new": hw_json(new_hw), "existing": hw_json(existing_hw),
        "system_loss_db": Radio().system_loss_db,
        "snr_floor_db": Radio().snr_floor_db(),
        "regulatory": {"band": "869.4–869.65 MHz", "max_erp_mw": EU_869_MAX_ERP_MW,
                       "max_erp_dbm": round(EU_869_MAX_ERP_DBM, 2), "source": EU_869_SOURCE,
                       "duty_cycle_pct": 10},
    }
    if source:
        radio["source"] = hw_json(search_mod.endpoint_hw(cfg, "source"), src_node.station.h_agl)
    origin = source or home
    fresh = nodes_mod.FreshnessWindow.from_mapping(cfg.get("freshness", {}))
    title = cfg.get("title") or f"{origin['name'] if origin else 'Rete MeshCore'} → {target.name}"
    return {"generated": date.today().isoformat(), "engine": ENGINE_VERSION, "target": sites["target"], "source": source, "home": home,
            "discreet": bool(cfg.get("discreet", {}).get("enabled")),
            "preferDiscreet": bool(cfg.get("discreet", {}).get("prefer", True)),
            "freshness": {"active": fresh.active_days, "dormant": fresh.dormant_days},
            "found": len(best), "warnings": coverage["warnings"],
            "title": title, "minMargin": min_margin_db,
            "predictedStrong": float(cfg.get("backbone", {}).get("predicted_hop_strong_db",
                                                                  search_mod.PREDICTED_HOP_STRONG_DB)),
            "coverage": {**{k: coverage[k] for k in ("covered", "solid", "searched", "network", "gap")},
                         "networkB": len(bnet), "corridor": coverage.get("corridor")},
            "endpoints": {"source": search_mod.endpoint_kind(src_node),
                          "target": search_mod.endpoint_kind(target)},
            "chains": chains, "alternatives": _alternatives_json(best, alt), "sites": sites, "existing": existing, "solar": solar,
            "misplaced": misplaced, "solarMissing": solar_missing, "radio": radio,
            "isolated": [_node_json(n) for n in dropped],
            "img": img, "bounds": bounds,
            "stats": {"new_candidates": len(new), "backbone": coverage["network"],
                      "dormant": sum(n.role == "dormant" for n in reusable),
                      "isolated": len(dropped),
                      "links": len(L) // 2}}


def render(data: dict, out: Path):
    web = TEMPLATE.with_name("web")     # versioned, in the image: the report does not depend on a CDN
    html = TEMPLATE.read_text()
    for ext in ("css", "js"):
        html = html.replace(f"/*__LEAFLET_{ext.upper()}__*/", (web / f"leaflet-1.9.4.{ext}").read_text())
    title = data.get("title") or "MeshCore Planner"
    html = html.replace("__TITLE__", title.replace("<", "").replace(">", ""))
    # JSON is embedded in a classic <script> element. Escape HTML-significant characters so a
    # user/OSM name containing </script> cannot terminate it and inject markup or JavaScript.
    blob = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("\ufffd", "")
    blob = (blob.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
            .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))
    html = html.replace("__DATA_JSON__", blob)
    out.write_text(html)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("config", type=Path)
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--top", type=int, default=8)
    a = ap.parse_args()
    data = build(a.config, a.top)
    out = a.out or ROOT / "out" / f"{a.config.stem}.html"
    render(data, out)
    print(f"report: {out} ({out.stat().st_size/1e6:.1f} MB)")


if __name__ == "__main__":
    main()
