"""Accessibility: walking time from the nearest car-accessible road, over OSM ways.

- Car network: public roads (no track unless explicitly open to motor vehicles), no access=no/private.
- Walk network: every highway, minus via_ferrata and sac_scale above the configured max.
- Walking speed: Tobler hiking function on DSM slope (direction-aware), clipped.
- Off-trail tail from the nearest walk node to the site at a slow fixed speed.
"""
from __future__ import annotations

import math
import pickle
from dataclasses import dataclass
from pathlib import Path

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
    if t.get("highway") in {"via_ferrata", "motorway", "trunk"} or t.get("foot") == "no":
        return False
    sac = t.get("sac_scale")
    if sac in SAC_ORDER and SAC_ORDER.index(sac) > SAC_ORDER.index(max_sac):
        return False
    return True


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


def _parse_network(tiles, max_sac: str):
    """Overpass tiles -> (node ids, lat, lon, [(way node ids, car_ok, walk_ok)]).

    Each tile is reduced to arrays before the next one is read, so only one tile's JSON is in
    memory at a time. Elements repeated across tiles are kept once; nodes and ways keep their order
    of first appearance, so the graph is the same as when the tiles were merged up front.
    """
    ids, lat, lon = [], [], []
    wnodes, wflags = {}, {}
    for elements in tiles:
        ti, tla, tlo = [], [], []
        for e in elements:  # ways come twice: skel (nodes, no tags) and tags (no nodes)
            if e["type"] == "node":
                ti.append(e["id"])
                tla.append(e["lat"])
                tlo.append(e["lon"])
            elif e["type"] == "way":
                wid = e["id"]
                if "nodes" in e and wid not in wnodes:
                    wnodes[wid] = np.array(e["nodes"], dtype=np.int64)
                if "tags" in e and wid not in wflags:
                    wflags[wid] = (_car_ok(e["tags"]), _walk_ok(e["tags"], max_sac))
        del elements  # release this tile before the generator loads the next one
        ids.append(np.array(ti, dtype=np.int64))
        lat.append(np.array(tla, dtype=float))
        lon.append(np.array(tlo, dtype=float))
    ids, lat, lon = np.concatenate(ids), np.concatenate(lat), np.concatenate(lon)
    if not len(ids):
        raise RuntimeError("nessun nodo raggiungibile: rete OSM vuota o parsing errato")
    _, first = np.unique(ids, return_index=True)
    keep = np.sort(first)
    ways = [(wn, *wflags.get(wid, (False, True))) for wid, wn in wnodes.items()]
    return ids[keep], lat[keep], lon[keep], ways


def build(bbox, max_sac: str = "mountain_hiking", log=None) -> AccessModel:
    key = ROOT / "cache" / f"access_v{CACHE_VERSION}_{'_'.join(map(str, bbox))}_{max_sac}.pkl"
    if key.exists():
        return pickle.loads(key.read_bytes())
    ids, lat, lon, ways = _parse_network(osm.ways_tiles(bbox, log=log), max_sac)
    if log:
        log("calcolo tempi a piedi sulla rete dei sentieri...")
    z = dem.elevation(lat, lon)
    z = np.where(np.isnan(z), 0, z)
    x, y = _xy(lat, lon)

    # node id -> index, through the sorted ids (a dict of millions of ints costs hundreds of MB)
    by_id = np.argsort(ids, kind="stable")
    sorted_ids = ids[by_id]
    src, dst, car = [], [], np.zeros(len(ids), bool)
    for wn, car_ok, walk_ok in ways:
        pos = np.minimum(np.searchsorted(sorted_ids, wn), len(ids) - 1)
        nl = by_id[pos[sorted_ids[pos] == wn]]
        if len(nl) < 2:
            continue
        if car_ok:
            car[nl] = True
        if not walk_ok:
            continue
        a, b = nl[:-1], nl[1:]
        src += [a, b]
        dst += [b, a]
    del ways
    src, dst = np.concatenate(src), np.concatenate(dst)
    dist = np.hypot(x[dst] - x[src], y[dst] - y[src])
    dz = z[dst] - z[src]
    slope = np.where(dist > 1, dz / np.maximum(dist, 1), 0)
    minutes = dist / 1000 / tobler_kmh(slope) * 60 + 1e-6
    n = len(ids)
    g = csr_matrix((minutes, (src, dst)), shape=(n, n))
    sources = np.flatnonzero(car)
    tmin, pred, _ = dijkstra(g, directed=True, indices=sources, min_only=True,
                             return_predecessors=True)
    del g, src, dst, dist, dz, slope, minutes  # free the graph before the KD-tree and the pickle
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
    m = AccessModel(lat[reach], lon[reach], z[reach], tmin[reach], climb[reach],
                    cKDTree(np.c_[x[reach], y[reach]]), max_sac)
    with key.open("wb") as f:  # stream: dumps() would hold the whole pickle in memory
        pickle.dump(m, f)
    return m
