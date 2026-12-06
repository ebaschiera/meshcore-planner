"""Candidate repeater sites from OSM + accessibility + protected areas."""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
from shapely.geometry import Point, Polygon, MultiPolygon
from shapely.ops import unary_union

from scipy.ndimage import maximum_filter, minimum_filter

from . import access, dem, landcover, osm, rf

INFRA_KINDS = {"aerialway", "comm_tower", "mast", "alpine_hut", "wilderness_hut", "shelter", "hut",
               "observation_tower"}

KIND_PRIORITY = {  # lower = better host when deduplicating sites closer than dedup_m
    # masts come after huts: their own transmitters can desensitise the LoRa receiver (see rf.py)
    "aerialway": 0, "alpine_hut": 1, "comm_tower": 2, "mast": 2, "hut": 2,
    "wilderness_hut": 2, "shelter": 3, "observation_tower": 3, "peak": 4,
}


@dataclass
class Site:
    id: str
    name: str
    kind: str
    lat: float
    lon: float
    ele: float                       # DSM
    walk_min: float = math.inf
    climb_m: float = math.inf
    offtrail_m: float = math.inf
    winter_lift_km: float = math.inf  # distance to nearest aerialway station
    protected: list = field(default_factory=list)
    existing: dict | None = None     # set for existing MeshCore repeaters
    tags: dict = field(default_factory=dict)
    landcover: int = 0               # ESA WorldCover dominant class within 30 m
    tree_frac: float = 0.0
    infra_m: float = math.inf        # distance to nearest hut/lift/tower/building feature
    summit_cross: bool = False
    rf_near: dict = field(default_factory=dict)  # class -> (m, label) of nearest risky transmitter
    rf_risk: dict | None = None      # set by the search from the scenario's [rf] rule
    not_discreet: list = field(default_factory=list)  # why the site is not discreet (empty = it is)

    def label(self) -> str:
        return f"{self.name or '(senza nome)'} [{self.kind}]"


def _kind(t: dict) -> str | None:
    if "aerialway" in t:
        return "aerialway"
    mm = t.get("man_made")
    if mm in ("mast", "communications_tower"):
        return "comm_tower" if mm == "communications_tower" else "mast"
    if mm == "tower":
        tt = t.get("tower:type", "")
        if tt in ("communication", "radio", "transmission"):
            return "comm_tower"
        if tt == "observation":
            return "observation_tower"
        return None                   # bell towers, cooling, unknown
    tour = t.get("tourism")
    if tour in ("alpine_hut", "wilderness_hut"):
        return tour
    if t.get("amenity") == "shelter":
        return "shelter"
    if t.get("building") in ("hut", "cabin", "farm_auxiliary"):
        return "hut"
    if t.get("natural") == "peak":
        return "peak"
    return None


def _protected_polys(bbox, log=None):
    out = []
    for e in osm.protected_areas(bbox, log=log):
        name = e.get("tags", {}).get("name", "area protetta")
        rings = []
        if e["type"] == "way" and "geometry" in e:
            rings.append([(p["lon"], p["lat"]) for p in e["geometry"]])
        for m in e.get("members", []):
            if m.get("role") == "outer" and "geometry" in m:
                rings.append([(p["lon"], p["lat"]) for p in m["geometry"]])
        polys = [Polygon(r) for r in rings if len(r) >= 4]
        polys = [p if p.is_valid else p.buffer(0) for p in polys]
        if polys:
            # outer members are often split ways: union then polygonize closes them only if rings closed
            out.append((name, unary_union(polys)))
    return out


def dem_points(bbox, step_m=100.0, window_m=900.0, min_relief_m=40.0) -> list[Site]:
    """Unnamed high points (knolls, ridge shoulders) from the DSM: local maxima over window_m with at
    least min_relief_m of relief inside the window."""
    s, w, n, e = bbox
    dlat = step_m / 110_574
    dlon = step_m / (111_320 * math.cos(math.radians((s + n) / 2)))
    lats = np.arange(n, s, -dlat)
    lons = np.arange(w, e, dlon)
    LON, LAT = np.meshgrid(lons, lats)
    z = np.nan_to_num(dem.elevation(LAT.ravel(), LON.ravel()).reshape(LAT.shape), nan=-1e4)
    k = max(3, int(window_m / step_m) | 1)
    mx = maximum_filter(z, size=k, mode="nearest")
    mn = minimum_filter(z, size=k, mode="nearest")
    peak = (z >= mx) & (z - mn >= min_relief_m)
    out = []
    for i, j in zip(*np.nonzero(peak)):
        out.append(Site(f"dem{i}_{j}", f"quota {z[i, j]:.0f}", "dem_point",
                        float(LAT[i, j]), float(LON[i, j]), float(z[i, j])))
    return out


def build(bbox, max_sac="mountain_hiking", dedup_m=120.0, with_dem_points=False, log=None,
          known_tx=()) -> list[Site]:
    log = log or (lambda m: None)
    log("siti candidati da OSM (cime, rifugi, tralicci, impianti)...")
    feats = osm.candidate_features(bbox, log=log)
    am = access.build(bbox, max_sac, log=log)
    log("aree protette...")
    prot = _protected_polys(bbox, log=log)
    txs = rf.transmitters(feats, known_tx)
    lifts = [(e.get("lat") or e["center"]["lat"], e.get("lon") or e["center"]["lon"])
             for e in feats if "aerialway" in e.get("tags", {})]
    lift_xy = np.array([access._xy(np.array([a]), np.array([b])) for a, b in lifts]).reshape(-1, 2)
    sites: list[Site] = []
    for e in feats:
        t = e.get("tags", {})
        k = _kind(t)
        if not k:
            continue
        lat = e.get("lat") or e.get("center", {}).get("lat")
        lon = e.get("lon") or e.get("center", {}).get("lon")
        if lat is None:
            continue
        sites.append(Site(f"{e['type'][0]}{e['id']}", t.get("name", ""), k, lat, lon, 0.0, tags=t,
                          summit_cross=t.get("summit:cross") == "yes" or t.get("summit:register") == "yes"))
    infra_xy = np.array([np.r_[access._xy(np.array([x.lat]), np.array([x.lon]))]
                         for x in sites if x.kind in INFRA_KINDS]).reshape(-1, 2)
    if with_dem_points:
        sites += dem_points(bbox)
    # dedup: keep best kind within dedup_m (named OSM features win over DEM points)
    sites.sort(key=lambda s: KIND_PRIORITY.get(s.kind, 9))
    kept, xy, grid = [], [], {}
    for s in sites:
        x, y = access._xy(np.array([s.lat]), np.array([s.lon]))
        p = np.array([x[0], y[0]])
        cx, cy = int(p[0] // dedup_m), int(p[1] // dedup_m)
        near = [q for i in (-1, 0, 1) for j in (-1, 0, 1) for q in grid.get((cx + i, cy + j), [])]
        if any(np.hypot(*(p - q)) < dedup_m for q in near):
            continue
        grid.setdefault((cx, cy), []).append(p)
        kept.append(s)
        xy.append(p)
    log(f"quota, accesso e copertura del suolo di {len(kept)} siti...")
    ele = dem.elevation([s.lat for s in kept], [s.lon for s in kept])
    for s, z, p in zip(kept, ele, xy):
        s.ele = float(z)
        s.walk_min, s.climb_m, s.offtrail_m, _ = am.query(s.lat, s.lon)
        if len(lift_xy):
            s.winter_lift_km = float(np.min(np.hypot(*(lift_xy - p).T)) / 1000)
        pt = Point(s.lon, s.lat)
        s.protected = [n for n, poly in prot if poly.contains(pt)]
        if len(infra_xy):
            s.infra_m = float(np.min(np.hypot(*(infra_xy - p).T)))
        s.landcover, s.tree_frac = landcover.around(bbox, s.lat, s.lon, 30.0)
        s.rf_near = rf.nearest(s.lat, s.lon, txs)
    return kept
