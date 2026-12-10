"""Accessibility: walking time from the nearest car-accessible road, over OSM ways.

- Car network: public roads (no track unless explicitly open to motor vehicles), no access=no/private.
- Walk network: every highway, minus via_ferrata and sac_scale above the configured max.
- Walking speed: Tobler hiking function on DSM slope (direction-aware), clipped.
- Off-trail tail from the nearest walk node to the site at a slow fixed speed.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from collections import OrderedDict
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra
from scipy.spatial import cKDTree

from . import dem, osm

ROOT = Path(__file__).resolve().parent.parent
CACHE_VERSION = 2  # bump whenever road eligibility or path-cost semantics change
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


def _walk_level(t: dict) -> int:
    """Lowest max_sac (index in SAC_ORDER) that lets a hiker use the way; WALK_NEVER: never."""
    if t.get("highway") in {"via_ferrata", "motorway", "trunk"} or t.get("foot") == "no":
        return WALK_NEVER
    sac = t.get("sac_scale")
    return SAC_ORDER.index(sac) if sac in SAC_ORDER else 0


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
    way its id, nodes (concatenated, ``ptr`` offsets), car flag and walk level (_walk_level).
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
        level=np.array([_walk_level(wtags[w]) if w in wtags else 0 for w in wids], dtype=np.int16))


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
    pos, way_of, car_w, walk_w, nw = [], [], [], [], 0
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
        nw += len(sel)
    pos, way_of = np.concatenate(pos), np.concatenate(way_of)
    car_w, walk_w = np.concatenate(car_w), np.concatenate(walk_w)
    car = np.zeros(len(ids), bool)
    on_car = (pos >= 0) & car_w[way_of]
    car[pos[on_car]] = True
    a, b = pos[:-1], pos[1:]
    seg = (way_of[:-1] == way_of[1:]) & (a >= 0) & (b >= 0) & walk_w[way_of[:-1]]
    a, b = a[seg], b[seg]
    return _solve(lat, lon, np.r_[a, b], np.r_[b, a], car, max_sac, log)


def _solve(lat, lon, src, dst, car, max_sac, log=None) -> AccessModel:
    """Walking minutes and climb from the nearest car-accessible node over the directed edges
    src -> dst (Tobler speed on the DSM slope)."""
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
    del g, src, dst, dist, dz, slope, minutes  # free the graph before the KD-tree
    # D+ along best path: process nodes in order of time, climb = climb[pred] + max(dz,0)
    climb = np.full(n, np.inf)
    climb[car] = 0
    order = np.argsort(tmin)
    for i in order:
        if not np.isfinite(tmin[i]):
            break
        p = pred[i]
        if p >= 0 and np.isfinite(climb[p]):
            climb[i] = climb[p] + max(z[i] - z[p], 0)
    reach = np.isfinite(tmin)
    if not reach.any():
        raise RuntimeError("nessun nodo raggiungibile: rete OSM vuota o parsing errato")
    return AccessModel(lat[reach], lon[reach], z[reach], tmin[reach], climb[reach],
                       cKDTree(np.c_[x[reach], y[reach]]), max_sac)
