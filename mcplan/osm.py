"""OpenStreetMap data: the local store (osm_local.py) where it covers the area, otherwise Overpass API
queries with an on-disk cache."""
from __future__ import annotations

import hashlib
import json
import math
import time
import urllib.parse
import urllib.request
from http.client import HTTPException
from pathlib import Path

from . import osm_local
from .osm_local import TILE

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "cache" / "osm"
ENDPOINTS = ["https://overpass.private.coffee/api/interpreter",
             "https://overpass-api.de/api/interpreter"]
EUROPE_ENDPOINT = "https://ovp.dresel.systems/api/interpreter"
# where EUROPE_ENDPOINT is tried first: the area the web app accepts. Probed 2026-12-10 with highway
# counts from Reykjavik and Lisbon to Helsinki and Athens; the public endpoints often answer 502 to
# tile queries north of the Alps
EUROPE_BBOX = (34.0, -25.0, 72.0, 45.0)
RETRY_S = 600           # after every endpoint refused, expired answers are used without asking again
_refused_at = -math.inf     # time.time() of the last query no endpoint answered
_stale_at = -math.inf       # time.time() of the last expired answer used


def used_stale(since: float) -> bool:
    """Whether an expired answer stood in for an unreachable Overpass after ``since`` or shortly before
    (tiles stay in memory for their neighbours)."""
    return _stale_at > since - RETRY_S


def query(q: str, max_age_days: float = 30, *, bbox=None, log=None) -> dict:
    """Overpass answer, from the cache while younger than ``max_age_days``; older when no endpoint
    answers."""
    global _refused_at
    CACHE.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha1(q.encode()).hexdigest()[:16]
    p = CACHE / f"{key}.json"
    if p.exists():
        age_days = (time.time() - p.stat().st_mtime) / 86400
        if age_days < max_age_days:
            return json.loads(p.read_text())
        if time.time() - _refused_at < RETRY_S:
            return _stale(p, age_days, log)
    data = urllib.parse.urlencode({"data": q}).encode()
    endpoints = ENDPOINTS
    s0, w0, n0, e0 = EUROPE_BBOX
    if bbox and s0 <= bbox[0] <= bbox[2] <= n0 and w0 <= bbox[1] <= bbox[3] <= e0:
        endpoints = [EUROPE_ENDPOINT, *ENDPOINTS]
    failures = []
    for url in endpoints:
        host = urllib.parse.urlsplit(url).hostname
        if log:
            log(f"OpenStreetMap: richiesta a {host}")
        try:
            req = urllib.request.Request(url, data=data, headers={
                "User-Agent": "MeshCorePlanner/0.1 (https://github.com/ebaschiera/meshcore-planner)",
            })
            with urllib.request.urlopen(req, timeout=90) as r:
                raw = r.read()
            res = json.loads(raw)
            if not isinstance(res, dict) or not isinstance(res.get("elements"), list):
                raise ValueError("risposta Overpass incompleta")
            if res.get("remark"):
                raise ValueError(res["remark"])
        except (OSError, HTTPException, ValueError) as e:
            failures.append(f"{host}: {e}")
            if log:
                log(f"OpenStreetMap: {failures[-1]}")
            continue
        p.write_bytes(raw)
        return res
    _refused_at = time.time()
    if p.exists():
        return _stale(p, age_days, log)
    raise RuntimeError("Dati OpenStreetMap non disponibili. " + " | ".join(failures))


def _stale(path: Path, age_days: float, log) -> dict:
    global _stale_at
    _stale_at = time.time()
    if log:
        log(f"OpenStreetMap: Overpass non risponde, uso i dati in cache di {age_days:.0f} giorni fa")
    return json.loads(path.read_text())


def bbox_str(bbox) -> str:
    s, w, n, e = bbox
    return f"{s},{w},{n},{e}"


def candidate_features(bbox, log=None) -> list[dict]:
    if osm_local.covers(bbox):
        return osm_local.features(bbox)
    b = bbox_str(bbox)
    q = f"""[out:json][timeout:200];
(
  node["natural"="peak"]({b});
  nwr["tourism"~"^(alpine_hut|wilderness_hut)$"]({b});
  nwr["amenity"="shelter"]["shelter_type"~"^(basic_hut|lean_to|weather_shelter)$"]({b});
  nwr["man_made"~"^(mast|tower|communications_tower)$"]({b});
  node["aerialway"="station"]({b});
  nwr["building"~"^(farm_auxiliary|cabin|hut)$"]["name"]({b});
);
out center tags;"""
    return query(q, bbox=bbox, log=log)["elements"]


def _tiles(bbox):
    s, w, n, e = bbox
    for i in range(math.floor(s / TILE), math.ceil(n / TILE)):
        for j in range(math.floor(w / TILE), math.ceil(e / TILE)):
            yield (round(i * TILE, 2), round(j * TILE, 2), round((i + 1) * TILE, 2), round((j + 1) * TILE, 2))


def _ways_tile(bbox, log=None) -> dict:
    if osm_local.covers(bbox):
        return osm_local.ways(bbox)
    b = bbox_str(bbox)
    q = f"""[out:json][timeout:280];
way["highway"]["highway"!~"^(motorway|motorway_link|construction|proposed|bus_guideway|raceway)$"]({b});
(._;>;);
out skel qt;
way["highway"]["highway"!~"^(motorway|motorway_link|construction|proposed|bus_guideway|raceway)$"]({b});
out tags qt;"""
    return query(q, bbox=bbox, log=log)


def protected_areas(bbox, log=None) -> list[dict]:
    """Protected areas touching one fixed tile, with their whole geometry (osm_local.area_polygon)."""
    if osm_local.covers(bbox):
        return osm_local.protected(bbox)
    b = bbox_str(bbox)
    s, w, n, e = bbox
    # a bbox only finds areas whose boundary crosses it: is_in adds those that contain the whole tile
    q = f"""[out:json][timeout:200];
is_in({(s + n) / 2},{(w + e) / 2})->.c;
(
  relation["boundary"~"^(national_park|protected_area)$"]({b});
  way["boundary"~"^(national_park|protected_area)$"]({b});
  relation(pivot.c)["boundary"~"^(national_park|protected_area)$"];
  way(pivot.c)["boundary"~"^(national_park|protected_area)$"];
);
out geom;"""
    return query(q, bbox=bbox, log=log)["elements"]
