"""Candidate repeater sites from OSM + accessibility + protected areas."""
from __future__ import annotations

import json
import math
import os
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np
from shapely.geometry import Point

from scipy.ndimage import maximum_filter, minimum_filter

from . import access, dem, landcover, osm, osm_local, rf
from .files import Unavailable, replacing
from .tilestore import SITES_FOLDER, SITES_MAX_AGE_DAYS, TILE_SECONDS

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
    approach: dict = field(default_factory=dict)  # difficulty of the way there (access.AccessModel.approach)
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
    hard: dict | None = None         # set by the search: demanding approach (access.hard_access)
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


def _protected_polys(tile, log=None):
    """[(name, polygon)] of the protected areas touching a tile."""
    areas = ((e, osm_local.area_polygon(e)) for e in osm.protected_areas(tile, log=log))
    return [(e.get("tags", {}).get("name", "area protetta"), poly) for e, poly in areas if poly is not None]


def dem_points(bbox, step_m=100.0, window_m=900.0, min_relief_m=40.0) -> list[Site]:
    """Unnamed high points (knolls, ridge shoulders) from the DSM: local maxima over window_m with at
    least min_relief_m of relief inside the window.

    The grid is anchored to fixed multiples of its step (the longitude step taken at the centre of
    the tile row), so a point does not move with the area asked: overlapping tiles agree."""
    s, w, n, e = bbox
    ref = (math.floor((s + n) / 2 / osm.TILE) + 0.5) * osm.TILE
    dlat = step_m / 110_574
    dlon = step_m / (111_320 * math.cos(math.radians(ref)))
    lats = np.arange(math.floor(n / dlat), math.ceil(s / dlat) - 1, -1) * dlat
    lons = np.arange(math.ceil(w / dlon), math.floor(e / dlon) + 1) * dlon
    LON, LAT = np.meshgrid(lons, lats)
    z = np.nan_to_num(dem.elevation(LAT.ravel(), LON.ravel()).reshape(LAT.shape), nan=-1e4)
    k = max(3, int(window_m / step_m) | 1)
    mx = maximum_filter(z, size=k, mode="nearest")
    mn = minimum_filter(z, size=k, mode="nearest")
    peak = (z >= mx) & (z - mn >= min_relief_m)
    out = []
    for i, j in zip(*np.nonzero(peak)):
        # id from the position: unique across tiles, stable across runs
        out.append(Site(f"dem{LAT[i, j]:.5f}_{LON[i, j]:.5f}", f"quota {z[i, j]:.0f}", "dem_point",
                        float(LAT[i, j]), float(LON[i, j]), float(z[i, j])))
    return out


RELOCATE_M = 150.0          # how far a DEM point near buildings may move to open ground
BUILT_NEAR_M = 100.0        # around a DEM point at most MAX_BUILT_SHARE of the land may be built-up
MAX_BUILT_SHARE = 0.2


def _open_ground(x: Site, lc_box) -> Site | None:
    """A DEM point on open ground away from buildings, moved there if needed, or None.

    The DSM sees roofs: in the plain the local maximum of a knoll or terrace edge is often the roof of a
    shed a few metres above the field next to it. And a node 1.5 m above the ground among sheds sits
    behind obstacles that the 30 m DSM flattens. A point built-up within 30 m, or with more than
    MAX_BUILT_SHARE built-up within BUILT_NEAR_M, moves to the highest open ground within RELOCATE_M
    that has neither, or is dropped."""
    if (landcover.around(lc_box, x.lat, x.lon, 30.0)[0] != landcover.BUILT
            and landcover.built_share(lc_box, x.lat, x.lon, BUILT_NEAR_M) <= MAX_BUILT_SHARE):
        return x
    lats, lons = landcover.open_cells(lc_box, x.lat, x.lon, RELOCATE_M, far_m=BUILT_NEAR_M,
                                      far_built=MAX_BUILT_SHARE)
    if not len(lats):
        return None
    z = np.asarray(dem.elevation(lats, lons), float)
    dist = np.hypot((lats - x.lat) * 110_574, (lons - x.lon) * 111_320 * math.cos(math.radians(x.lat)))
    i = int(np.lexsort((dist, -np.round(z, 1)))[0])       # highest, then nearest
    return Site(f"dem{lats[i]:.5f}_{lons[i]:.5f}", f"quota {z[i]:.0f}", "dem_point",
                float(lats[i]), float(lons[i]), float(z[i]))


# Sites are built and cached per fixed OSM tile (osm.TILE), so that a corridor of any length needs
# memory for one tile at a time and a second calculation in the same area reuses every tile ready.
FEAT_PAD = 0.1              # deg of latitude around a tile: neighbours for de-duplication, distances
                            # to huts and lifts, transmitters (longitude: scaled by FEAT_LON)
FEAT_LON = 1.4
ACCESS_PAD = (0.12, 0.16)   # deg lat, lon around a tile: the walking network (~13 km, a long walk)
DEDUP_M = 120.0


def tiles_of(bbox) -> list[tuple]:
    return list(osm._tiles(bbox))


def _cache_path(tile, max_sac) -> Path:
    return (osm.ROOT / "cache" / "sites" / SITES_FOLDER
            / f"{tile[0]:.2f}_{tile[1]:.2f}_{max_sac}.json")


def _fresh(path: Path) -> bool:
    return path.exists() and time.time() - path.stat().st_mtime < SITES_MAX_AGE_DAYS * 86400


LOCAL_TILE_SECONDS = 15     # TILE_SECONDS with the local OSM store, 2026-12-12


def _pad(box, dlat, dlon) -> tuple:
    s, w, n, e = box
    return (round(s - dlat, 4), round(w - dlon, 4), round(n + dlat, 4), round(e + dlon, 4))


def _inside(tile, lat, lon) -> bool:
    s, w, n, e = tile
    return s <= lat < n and w <= lon < e


def _landcover_box(tile) -> tuple:
    return _pad(tile, 0.002, 0.003)      # ~220 m of margin: room for the radii asked around a site


def tree_share(lat: float, lon: float, r_m: float) -> float:
    """Tree-cover fraction within ``r_m`` (up to ~200 m) of a point, from the window of its tile."""
    la, lo = (math.floor(v / osm.TILE) * osm.TILE for v in (lat, lon))
    tile = (round(la, 2), round(lo, 2), round(la + osm.TILE, 2), round(lo + osm.TILE, 2))
    return landcover.around(_landcover_box(tile), lat, lon, r_m)[1]


def tile_sites(tile, max_sac="mountain_hiking", log=None, rebuild=False) -> dict:
    """Candidate sites of one tile, every kind included (DEM points too) and without the rules of a
    scenario: {"sites": [Site fields], "tx": [OSM transmitters within FEAT_PAD]}. Cached on disk."""
    path = _cache_path(tile, max_sac)
    if _fresh(path) and not rebuild:
        return json.loads(path.read_text())
    start = time.time()
    data = _build_tile(tile, max_sac, log or (lambda m: None))
    with replacing(path) as tmp:
        tmp.write_text(json.dumps(data))
        # built on expired OSM data or without the fine terrain: ready for a day, then asked again
        if osm.used_stale(start) or data.get("coarse"):
            old = time.time() - (SITES_MAX_AGE_DAYS - 1) * 86400
            os.utime(tmp, (old, old))
    return data


def _build_tile(tile, max_sac, log) -> dict:
    fbox = _pad(tile, FEAT_PAD, FEAT_PAD * FEAT_LON)
    feats = osm.candidate_features(fbox, log=log)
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
    lifts = [(x.lat, x.lon) for x in sites if x.kind == "aerialway"]
    lift_xy = np.array([access._xy(np.array([a]), np.array([b])) for a, b in lifts]).reshape(-1, 2)
    # DEM points on a margin wide enough for the local-maximum window, kept only inside the tile
    sites += [d for d in dem_points(_pad(tile, 0.02, 0.03)) if _inside(_pad(tile, 0.01, 0.015), d.lat, d.lon)]
    kept = [x for x in _dedup(sites) if _inside(tile, x.lat, x.lon)]
    lc_box = _landcover_box(tile)
    if any(x.kind == "dem_point" for x in kept):
        moved = [_open_ground(x, lc_box) if x.kind == "dem_point" else x for x in kept]
        kept = _dedup([x for x in moved if x is not None])
    out = {"sites": [], "tx": [{"lat": e.get("lat") or e["center"]["lat"],
                                "lon": e.get("lon") or e["center"]["lon"], "tags": e.get("tags", {})}
                               for e in feats if rf.is_transmitter(e.get("tags", {}))
                               and (e.get("lat") or e.get("center"))]}
    if not kept:
        return out
    log(f"quota, accesso e copertura del suolo di {len(kept)} siti (riquadro {tile[0]:.2f} {tile[1]:.2f})...")
    am = access.build_box(_pad(tile, *ACCESS_PAD), max_sac, log=log)
    prot = _protected_polys(tile, log=log)
    fine = True
    ele = dem.elevation([x.lat for x in kept], [x.lon for x in kept])
    for x, z in zip(kept, ele):
        px, py = access._xy(np.array([x.lat]), np.array([x.lon]))
        p = np.array([px[0], py[0]])
        x.ele = float(z)
        x.walk_min, x.climb_m, x.offtrail_m, _ = am.query(x.lat, x.lon)
        try:
            x.approach = am.approach(x.lat, x.lon, fine)
        except OSError as err:        # one refusal is enough: no waiting on it for every site
            log(f"modello fine del terreno non disponibile ({err}): pendenze dal DSM a 30 m")
            fine = False
            out["coarse"] = True
            x.approach = am.approach(x.lat, x.lon, fine)
        if len(lift_xy):
            x.winter_lift_km = float(np.min(np.hypot(*(lift_xy - p).T)) / 1000)
        pt = Point(x.lon, x.lat)
        x.protected = list(dict.fromkeys(nm for nm, poly in prot if poly.contains(pt)))
        if len(infra_xy):
            x.infra_m = float(np.min(np.hypot(*(infra_xy - p).T)))
        x.landcover, x.tree_frac = landcover.around(lc_box, x.lat, x.lon, 30.0)
        d = asdict(x)
        for k in ("rf_near", "rf_risk", "hard", "not_discreet", "existing"):
            d.pop(k)
        out["sites"].append(d)
    return out


def _dedup(sites: list[Site], dedup_m: float = DEDUP_M) -> list[Site]:
    """Keep the best kind within dedup_m (named OSM features win over DEM points)."""
    sites = sorted(sites, key=lambda x: KIND_PRIORITY.get(x.kind, 9))
    kept, grid = [], {}
    for x in sites:
        px, py = access._xy(np.array([x.lat]), np.array([x.lon]))
        p = np.array([px[0], py[0]])
        cx, cy = int(p[0] // dedup_m), int(p[1] // dedup_m)
        near = [q for i in (-1, 0, 1) for j in (-1, 0, 1) for q in grid.get((cx + i, cy + j), [])]
        if any(np.hypot(*(p - q)) < dedup_m for q in near):
            continue
        grid.setdefault((cx, cy), []).append(p)
        kept.append(x)
    return kept


def build(bbox, max_sac="mountain_hiking", with_dem_points=False, log=None, known_tx=(), *,
          tiles=None, keep=None) -> list[Site]:
    """Candidate sites in ``bbox`` (or in ``tiles``, filtered by ``keep(lat, lon)``), from the tile
    cache (tile_sites), with the distance to the nearest transmitter of each class (``known_tx``:
    checked by hand, they replace OSM entries close by)."""
    log = log or (lambda m: None)
    if tiles is None:
        tiles = tiles_of(bbox)
        s, w, n, e = bbox
        keep = keep or (lambda la, lo: s <= la <= n and w <= lo <= e)
    log(f"siti candidati da OSM e DEM (cime, rifugi, tralicci, impianti): {len(tiles)} riquadri...")
    todo = [t for t in tiles if not _fresh(_cache_path(t, max_sac))]
    if todo:
        secs = sum(LOCAL_TILE_SECONDS if osm_local.covers(t) else TILE_SECONDS for t in todo)
        log(f"primo calcolo in questa zona: {len(todo)} riquadri da preparare, circa "
            f"{max(1, round(secs / 60))} minuti (dati OpenStreetMap e WorldCover); "
            "i calcoli successivi nella zona li riusano")
    out = []
    for k, t in enumerate(tiles, 1):
        try:
            data = tile_sites(t, max_sac, log)
        except (RuntimeError, Unavailable) as e:     # OSM, terrain or land cover: what is ready stays cached
            ready = sum(_fresh(_cache_path(x, max_sac)) for x in tiles)
            raise RuntimeError(f"{e}. Riquadri della zona già pronti: {ready} su {len(tiles)}, restano in "
                               "cache: riprovando più tardi il calcolo riparte da lì") from e
        near = _pad(t, 0.01, 0.015)
        txs = rf.transmitters(data["tx"], [x for x in known_tx if _inside(near, x["lat"], x["lon"])])
        for d in data["sites"]:
            if (d["kind"] == "dem_point" and not with_dem_points) or (keep and not keep(d["lat"], d["lon"])):
                continue
            x = Site(**d)
            x.rf_near = rf.nearest(x.lat, x.lon, txs)
            out.append(x)
        if k % 10 == 0:
            log(f"  riquadri pronti: {k}/{len(tiles)}")
    return out
