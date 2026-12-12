"""Accessibility: walking time from the nearest car-accessible road, over OSM ways.

- Car network: public roads (no track unless explicitly open to motor vehicles), no access=no/private.
- Walk network: every highway, minus ferratas (_ferrata) and sac_scale above the configured max.
- Walking speed: Tobler hiking function on DSM slope (direction-aware), clipped.
- Off-trail tail from the nearest walk node to the site at a slow fixed speed.
- Difficulty of the approach (AccessModel.approach, hard_access): a warning for the reader, and the
  sites that likely need mountaineering are penalised by the search. The walking time ignores it.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from collections import OrderedDict
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from scipy.ndimage import label
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra
from scipy.spatial import cKDTree

from . import dem, osm

ROOT = Path(__file__).resolve().parent.parent
CACHE_VERSION = 3  # bump whenever road eligibility or path-cost semantics change
SAC_ORDER = ["hiking", "mountain_hiking", "demanding_mountain_hiking",
             "alpine_hiking", "demanding_alpine_hiking", "difficult_alpine_hiking"]
CAR_HW = {"trunk", "primary", "secondary", "tertiary", "unclassified", "residential",
          "living_street", "service", "trunk_link", "primary_link", "secondary_link", "tertiary_link"}
NO = {"no", "private", "forestry", "agricultural", "delivery", "destination_no"}
OFFTRAIL_KMH = 1.5
OFFTRAIL_VERT_MH = 300.0   # off-trail climbing rate (m/h)


def _car_ok(t: dict) -> bool:
    hw = t.get("highway")
    mv = t.get("motor_vehicle", t.get("motorcar", t.get("vehicle", t.get("access", ""))))
    if hw in CAR_HW:
        if mv in NO:
            return False
        if hw == "service" and t.get("service") == "parking_aisle":
            return False
        return True
    if hw == "track":
        return mv in {"yes", "permissive", "designated"}
    return False


def _walk_ok(t: dict, max_sac: str) -> bool:
    return _walk_level(t) <= SAC_ORDER.index(max_sac)


WALK_NEVER = 127


def _ferrata(t: dict) -> bool:
    """A via ferrata, however it is mapped: many are highway=path with a via_ferrata_scale. Scale 0 is
    a walking trail with a few secured spots, not a ferrata."""
    return t.get("highway") == "via_ferrata" or t.get("via_ferrata_scale", "no") not in {"no", "0"}


def _walk_level(t: dict) -> int:
    """Lowest max_sac (index in SAC_ORDER) that lets a hiker use the way; WALK_NEVER: never."""
    if _ferrata(t) or t.get("highway") in {"motorway", "trunk"} or t.get("foot") == "no":
        return WALK_NEVER
    sac = t.get("sac_scale")
    return SAC_ORDER.index(sac) if sac in SAC_ORDER else 0


# Difficulty of a way, for the warnings: index in SAC_ORDER, FERRATA, or UNTAGGED
FERRATA = len(SAC_ORDER)
UNTAGGED = -1
T3 = SAC_ORDER.index("demanding_mountain_hiking")


def _difficulty(t: dict) -> int:
    """How hard a way is, whether or not it may be walked (_walk_level)."""
    if _ferrata(t):
        return FERRATA
    sac = t.get("sac_scale")
    d = SAC_ORDER.index(sac) if sac in SAC_ORDER else UNTAGGED
    if any(t.get(k, "no") != "no" for k in ("assisted_trail", "safety_rope", "ladder", "rungs", "via_ferrata_scale")):
        d = max(d, T3)
    return d


TAIL_MIN_M = 20.0       # shorter off-trail tails are position noise of the summit or of the path
TAIL_MAX_M = 400.0      # longer ones are far beyond any sensible max_offtrail_m: not analysed
HARDER_REACH_M = 40.0   # a harder trail passing this close to the site is the one that goes there
# Slopes over 20 m of the fine terrain model. Checked 2026-12-12 on the trails of three Dolomite tiles:
# 45 deg is exceeded on 81% of the ferratas and 70% of the T6 trails, 9% of the T2 ones (PLAN.md).
STEEP_DEG = 40.0
CLIMB_DEG = 45.0


def tail_slope(lat0: float, lon0: float, lat: float, lon: float, fine: bool = True) -> float:
    """Steepest slope (deg) met on the gentlest line from (lat0, lon0) to (lat, lon): whoever goes
    around a wall does not meet it, whoever must climb it does. Slopes over 20 m of the fine terrain
    model or, without it, over 60 m of the GLO-30 DSM, which smooths rock faces."""
    step, h = 10.0, 1 if fine else 3
    mx = 111_320 * math.cos(math.radians(lat))
    x0, y0 = (lon0 - lon) * mx, (lat0 - lat) * 110_574
    c = int((math.hypot(x0, y0) + 100) // step)         # cells from the site to the edge
    k = np.arange(-c - h, c + h + 1) * step
    X, Y = np.meshgrid(k, k)
    z = (dem.fine_elevation if fine else dem.elevation)(
        (lat + Y / 110_574).ravel(), (lon + X / mx).ravel()).reshape(X.shape)
    gy = (z[2 * h:, h:-h] - z[:-2 * h, h:-h]) / (2 * h * step)
    gx = (z[h:-h, 2 * h:] - z[h:-h, :-2 * h]) / (2 * h * step)
    s = np.nan_to_num(np.degrees(np.arctan(np.hypot(gx, gy))))
    i, j = c + round(y0 / step), c + round(x0 / step)
    for deg in range(math.ceil(max(s[c, c], s[i, j])), 90):
        zones, _ = label(s <= deg, np.ones((3, 3)))
        if zones[c, c] == zones[i, j]:
            return float(deg)
    return 90.0


def hard_access(approach: dict) -> dict | None:
    """Warning on a demanding approach (``approach``: see AccessModel.approach), None if nothing in
    the data calls for one. {"climb": likely mountaineering ground, "why": [reasons, in Italian]}.
    No warning does not mean easy: OSM often lacks the difficulty and the DSM smooths short steps."""
    climb, why = False, []

    def trail(d):
        return "via ferrata o sentiero attrezzato" if d == FERRATA else f"sentiero T{d + 1}"

    on_path, harder, slope, trail_deg = (approach.get(k) for k in ("difficulty", "harder", "tail_deg", "trail_deg"))
    if on_path is not None and on_path >= T3:
        climb |= on_path > T3
        steep = trail_deg is not None and trail_deg >= STEEP_DEG
        climb |= steep and trail_deg >= CLIMB_DEG
        why.append(f"il percorso comprende un tratto di {trail(on_path)}"
                   + (f", su terreno che arriva almeno a {trail_deg:.0f}° anche per la via meno ripida" if steep else ""))
    if harder is not None:
        climb |= harder > T3
        why.append(f"al sito arriva solo un tratto di {trail(harder)}, oltre la difficoltà ammessa")
    if slope is not None and slope >= STEEP_DEG:
        climb |= slope >= CLIMB_DEG
        why.append(f"fuori sentiero il terreno arriva almeno a {slope:.0f}° anche per la via meno ripida")
    return {"climb": climb, "why": why} if why else None


def tobler_kmh(slope: np.ndarray) -> np.ndarray:
    s = np.clip(slope, -1.0, 1.0)
    return 6.0 * np.exp(-3.5 * np.abs(s + 0.05))


@dataclass
class AccessModel:
    lat: np.ndarray
    lon: np.ndarray
    z: np.ndarray
    minutes: np.ndarray      # walking minutes from nearest car node
    climb: np.ndarray        # D+ along that best path (m)
    tree: cKDTree
    max_sac: str
    difficulty: np.ndarray   # hardest way along that path (_difficulty)
    easy: np.ndarray         # (n, 2) lat, lon where that path leaves the trails easier than T3 (nan: never)
    unknown_m: np.ndarray    # metres of that path on footpaths without a difficulty in OSM
    harder_tree: cKDTree | None      # nodes of the ways left out because harder than max_sac
    harder: np.ndarray       # and their difficulty

    def approach(self, lat: float, lon: float, fine: bool = True) -> dict:
        """What the data says on how hard the way to a site is, for hard_access: ``difficulty`` of the
        path (None: never tagged) and ``unknown_m``; when the site is off the trail, ``tail_deg``
        (tail_slope) and ``harder``, the difficulty of a trail that does get there but was left out
        as harder than max_sac (None: no such trail). ``trail_deg``: the same slope over a T3 stretch that
        leads to the site, so that the judgement does not depend on max_sac. ``fine``: see tail_slope."""
        p = np.ravel(_xy(lat, lon))
        d, i = self.tree.query(p)
        out = {"difficulty": int(self.difficulty[i]) if self.difficulty[i] != UNTAGGED else None,
               "unknown_m": round(float(self.unknown_m[i])), "tail_deg": None, "trail_deg": None, "harder": None}
        if out["difficulty"] == T3:
            la, lo = map(float, self.easy[i])
            if TAIL_MIN_M < np.hypot(*(np.ravel(_xy(la, lo)) - p)) <= TAIL_MAX_M:
                out["trail_deg"] = tail_slope(la, lo, lat, lon, fine)
        if TAIL_MIN_M < d <= TAIL_MAX_M:
            out["tail_deg"] = tail_slope(float(self.lat[i]), float(self.lon[i]), lat, lon, fine)
            if self.harder_tree is not None:
                near = self.harder_tree.query_ball_point(p, min(HARDER_REACH_M, d))
                if near:
                    out["harder"] = int(self.harder[near].min())
        return out

    def query(self, lat: float, lon: float):
        """-> (minutes, climb_m, offtrail_m, node_z)"""
        x, y = _xy(np.array([lat]), np.array([lon]))
        d, i = self.tree.query(np.c_[x, y][0])
        zs = float(dem.elevation(lat, lon)[0])
        off_climb = max(zs - self.z[i], 0)
        mins = self.minutes[i] + d / 1000 / OFFTRAIL_KMH * 60 + off_climb / OFFTRAIL_VERT_MH * 60
        climb = self.climb[i] + off_climb
        return float(mins), float(climb), float(d), float(self.z[i])


LAT0 = 46.3


def _xy(lat, lon):
    return (np.asarray(lon) * 111_320 * math.cos(math.radians(LAT0)), np.asarray(lat) * 110_574)


_TILES: "OrderedDict[tuple, SimpleNamespace]" = OrderedDict()
TILES_IN_MEMORY = 16     # a 3 x 3 block of tiles and the next row of a corridor, ~10 MB each


def _tile_arrays(tile: tuple, log=None) -> SimpleNamespace:
    """One fixed OSM tile of ways (osm._ways_tile) as compact arrays: node ids, lat, lon; for every
    way its id, nodes (concatenated, ``ptr`` offsets), car flag, walk level (_walk_level), difficulty
    (_difficulty) and whether it is a footpath without one.
    The last TILES_IN_MEMORY are kept while neighbouring tiles of a corridor are processed."""
    if tile in _TILES:
        _TILES.move_to_end(tile)
        return _TILES[tile]
    _TILES[tile] = arr = _parse_tile(tile, log)
    while len(_TILES) > TILES_IN_MEMORY:
        _TILES.popitem(last=False)
    return arr


def _parse_tile(tile, log=None) -> SimpleNamespace:
    ids, lat, lon, wnodes, wtags = [], [], [], {}, {}
    for e in osm._ways_tile(tile, log=log)["elements"]:
        if e["type"] == "node":
            ids.append(e["id"])
            lat.append(e["lat"])
            lon.append(e["lon"])
        elif e["type"] == "way":    # ways come twice: skel (nodes, no tags) and tags (no nodes)
            if "nodes" in e:
                wnodes.setdefault(e["id"], e["nodes"])
            if "tags" in e:
                wtags.setdefault(e["id"], e["tags"])
    wids = list(wnodes)
    lens = np.array([len(wnodes[w]) for w in wids], dtype=np.int64)
    return SimpleNamespace(
        ids=np.array(ids, dtype=np.int64), lat=np.array(lat, dtype=float), lon=np.array(lon, dtype=float),
        way_ids=np.array(wids, dtype=np.int64), ptr=np.r_[0, np.cumsum(lens)],
        nodes=np.array([n for w in wids for n in wnodes[w]], dtype=np.int64),
        car=np.array([_car_ok(wtags.get(w, {})) for w in wids], dtype=bool),
        level=np.array([_walk_level(wtags[w]) if w in wtags else 0 for w in wids], dtype=np.int16),
        diff=np.array([_difficulty(wtags.get(w, {})) for w in wids], dtype=np.int8),
        unknown=np.array([wtags.get(w, {}).get("highway") == "path"
                          and _difficulty(wtags[w]) == UNTAGGED for w in wids], dtype=bool))


def build_box(box, max_sac: str = "mountain_hiking", log=None) -> AccessModel:
    """Access model of the walking network inside ``box`` (s, w, n, e), from the fixed OSM tiles it
    overlaps (kept in memory, see _tile_arrays). Ways are cut at the box edge: a site is reached only
    over paths inside the box, so the box needs a margin of a walk around the sites it serves."""
    s, w, n, e = box
    parts = [_tile_arrays(t, log) for t in osm._tiles(box)]
    ids = np.concatenate([p.ids for p in parts])
    lat = np.concatenate([p.lat for p in parts])
    lon = np.concatenate([p.lon for p in parts])
    _, first = np.unique(ids, return_index=True)
    first = first[(lat[first] >= s) & (lat[first] <= n) & (lon[first] >= w) & (lon[first] <= e)]
    ids, lat, lon = ids[first], lat[first], lon[first]
    if not len(ids):
        raise RuntimeError("nessun nodo raggiungibile: rete OSM vuota o parsing errato")
    order = np.argsort(ids)
    ids, lat, lon = ids[order], lat[order], lon[order]
    # every way once (a way crossing tiles appears in each), as a flat list of node positions
    seen = np.zeros(0, dtype=np.int64)
    pos, way_of, car_w, walk_w, diff_w, unk_w, nw = [], [], [], [], [], [], 0
    for p in parts:
        new = ~np.isin(p.way_ids, seen)
        seen = np.concatenate([seen, p.way_ids[new]])
        sel = np.flatnonzero(new)
        lens = p.ptr[sel + 1] - p.ptr[sel]
        idx = np.repeat(p.ptr[sel] - np.r_[0, np.cumsum(lens)[:-1]], lens) + np.arange(lens.sum())
        wn = p.nodes[idx]
        k = np.minimum(np.searchsorted(ids, wn), len(ids) - 1)
        pos.append(np.where(ids[k] == wn, k, -1))
        way_of.append(np.repeat(np.arange(nw, nw + len(sel)), lens))
        car_w.append(p.car[sel])
        walk_w.append(p.level[sel] <= SAC_ORDER.index(max_sac))
        diff_w.append(p.diff[sel])
        unk_w.append(p.unknown[sel])
        nw += len(sel)
    pos, way_of = np.concatenate(pos), np.concatenate(way_of)
    car_w, walk_w = np.concatenate(car_w), np.concatenate(walk_w)
    diff_w, unk_w = np.concatenate(diff_w), np.concatenate(unk_w)
    car = np.zeros(len(ids), bool)
    on_car = (pos >= 0) & car_w[way_of]
    car[pos[on_car]] = True
    a, b = pos[:-1], pos[1:]
    seg = (way_of[:-1] == way_of[1:]) & (a >= 0) & (b >= 0) & walk_w[way_of[:-1]]
    a, b, w = a[seg], b[seg], way_of[:-1][seg]
    out = (pos >= 0) & ~walk_w[way_of] & (diff_w[way_of] > UNTAGGED)
    harder = (pos[out], diff_w[way_of[out]])
    return _solve(lat, lon, np.r_[a, b], np.r_[b, a], car, max_sac, log,
                  diff=np.r_[diff_w[w], diff_w[w]], unknown=np.r_[unk_w[w], unk_w[w]], harder=harder)


def _solve(lat, lon, src, dst, car, max_sac, log=None, *, diff, unknown, harder) -> AccessModel:
    """Walking minutes and climb from the nearest car-accessible node over the directed edges
    src -> dst (Tobler speed on the DSM slope), with the difficulty met on the way: ``diff`` and
    ``unknown`` for every edge, ``harder`` = (nodes, difficulty) of the ways left out."""
    if log:
        log("calcolo tempi a piedi sulla rete dei sentieri...")
    z = dem.elevation(lat, lon)
    z = np.where(np.isnan(z), 0, z)
    x, y = _xy(lat, lon)
    dist = np.hypot(x[dst] - x[src], y[dst] - y[src])
    dz = z[dst] - z[src]
    slope = np.where(dist > 1, dz / np.maximum(dist, 1), 0)
    minutes = dist / 1000 / tobler_kmh(slope) * 60 + 1e-6
    n = len(lat)
    g = csr_matrix((minutes, (src, dst)), shape=(n, n))
    sources = np.flatnonzero(car)
    tmin, pred, _ = dijkstra(g, directed=True, indices=sources, min_only=True,
                             return_predecessors=True)
    # the edge pred[i] -> i of every reached node (the easiest way, where two share the edge)
    edge = np.full(n, -1)
    inner = np.flatnonzero(pred >= 0)
    if len(inner):
        key = src.astype(np.int64) * n + dst
        by_key = np.lexsort((diff, key))
        edge[inner] = by_key[np.searchsorted(key[by_key], pred[inner].astype(np.int64) * n + inner)]
        del key, by_key
    in_diff = np.where(edge >= 0, diff[edge], UNTAGGED) if len(diff) else np.full(n, UNTAGGED)
    in_unknown = np.where((edge >= 0) & unknown[edge], dist[edge], 0.0) if len(diff) else np.zeros(n)
    del g, src, dst, dist, dz, slope, minutes, edge, inner  # free the graph before the KD-tree
    # D+ along best path: process nodes in order of time, climb = climb[pred] + max(dz,0)
    climb = np.full(n, np.inf)
    climb[car] = 0
    hardest, unknown_m, easy = np.full(n, UNTAGGED), np.zeros(n), np.full((n, 2), np.nan)
    order = np.argsort(tmin)
    for i in order:
        if not np.isfinite(tmin[i]):
            break
        p = pred[i]
        if p >= 0 and np.isfinite(climb[p]):
            climb[i] = climb[p] + max(z[i] - z[p], 0)
            hardest[i] = max(hardest[p], in_diff[i])
            unknown_m[i] = unknown_m[p] + in_unknown[i]
            if hardest[i] >= T3:
                easy[i] = easy[p] if hardest[p] >= T3 else (lat[p], lon[p])
    reach = np.isfinite(tmin)
    if not reach.any():
        raise RuntimeError("nessun nodo raggiungibile: rete OSM vuota o parsing errato")
    return AccessModel(lat[reach], lon[reach], z[reach], tmin[reach], climb[reach],
                       cKDTree(np.c_[x[reach], y[reach]]), max_sac, hardest[reach], easy[reach], unknown_m[reach],
                       cKDTree(np.c_[x[harder[0]], y[harder[0]]]) if len(harder[0]) else None, harder[1])
