"""Overpass API queries with on-disk cache."""
from __future__ import annotations

import hashlib
import json
import time
import urllib.parse
import urllib.request
from http.client import HTTPException
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "cache" / "osm"
ENDPOINTS = ["https://overpass.private.coffee/api/interpreter",
             "https://overpass-api.de/api/interpreter"]
EUROPE_ENDPOINT = "https://ovp.dresel.systems/api/interpreter"


def query(q: str, max_age_days: float = 30, *, bbox=None, log=None) -> dict:
    CACHE.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha1(q.encode()).hexdigest()[:16]
    p = CACHE / f"{key}.json"
    if p.exists() and time.time() - p.stat().st_mtime < max_age_days * 86400:
        return json.loads(p.read_text())
    data = urllib.parse.urlencode({"data": q}).encode()
    endpoints = ENDPOINTS
    if bbox and 35 <= bbox[0] <= bbox[2] <= 48 and 6 <= bbox[1] <= bbox[3] <= 19:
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
    raise RuntimeError("Dati OpenStreetMap non disponibili. " + " | ".join(failures))


def bbox_str(bbox) -> str:
    s, w, n, e = bbox
    return f"{s},{w},{n},{e}"


def candidate_features(bbox, log=None) -> list[dict]:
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


TILE = 0.25


def _tiles(bbox):
    import math
    s, w, n, e = bbox
    for i in range(math.floor(s / TILE), math.ceil(n / TILE)):
        for j in range(math.floor(w / TILE), math.ceil(e / TILE)):
            yield (round(i * TILE, 2), round(j * TILE, 2), round((i + 1) * TILE, 2), round((j + 1) * TILE, 2))


def ways_network(bbox, log=None) -> dict:
    """Highway network for bbox, fetched and cached in fixed 0.25° tiles (merged, de-duplicated)."""
    tiles = list(_tiles(bbox))
    seen, elements = set(), []
    for k, t in enumerate(tiles, 1):
        if log:
            log(f"rete sentieri OSM: riquadro {k}/{len(tiles)}")
        for e in _ways_tile(t, log=log)["elements"]:
            key = (e["type"], e["id"], "nodes" in e, "tags" in e)
            if key in seen:
                continue
            seen.add(key)
            elements.append(e)
    return {"elements": elements}


def _ways_tile(bbox, log=None) -> dict:
    b = bbox_str(bbox)
    q = f"""[out:json][timeout:280];
way["highway"]["highway"!~"^(motorway|motorway_link|construction|proposed|bus_guideway|raceway)$"]({b});
(._;>;);
out skel qt;
way["highway"]["highway"!~"^(motorway|motorway_link|construction|proposed|bus_guideway|raceway)$"]({b});
out tags qt;"""
    return query(q, bbox=bbox, log=log)


def protected_areas(bbox, log=None) -> list[dict]:
    b = bbox_str(bbox)
    q = f"""[out:json][timeout:200];
(
  relation["boundary"~"^(national_park|protected_area)$"]({b});
  way["boundary"~"^(national_park|protected_area)$"]({b});
);
out geom tags;"""
    return query(q, bbox=bbox, log=log)["elements"]
