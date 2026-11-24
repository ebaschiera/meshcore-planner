"""Overpass API queries with on-disk cache."""
from __future__ import annotations

import hashlib
import json
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "cache" / "osm"
ENDPOINTS = ["https://overpass-api.de/api/interpreter",
             "https://overpass.kumi.systems/api/interpreter"]


def query(q: str, max_age_days: float = 30) -> dict:
    CACHE.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha1(q.encode()).hexdigest()[:16]
    p = CACHE / f"{key}.json"
    if p.exists() and time.time() - p.stat().st_mtime < max_age_days * 86400:
        return json.loads(p.read_text())
    data = urllib.parse.urlencode({"data": q}).encode()
    last = None
    for url in ENDPOINTS:
        for attempt in range(3):
            try:
                req = urllib.request.Request(url, data=data, headers={"User-Agent": "mcplan/0.1"})
                with urllib.request.urlopen(req, timeout=300) as r:
                    raw = r.read()
                res = json.loads(raw)
                p.write_bytes(raw)
                return res
            except Exception as e:  # rate limit / timeout: back off, then next mirror
                last = e
                time.sleep(10 * (attempt + 1))
    raise RuntimeError(f"Overpass failed: {last}")


def bbox_str(bbox) -> str:
    s, w, n, e = bbox
    return f"{s},{w},{n},{e}"


def candidate_features(bbox) -> list[dict]:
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
    return query(q)["elements"]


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
        for e in _ways_tile(t)["elements"]:
            key = (e["type"], e["id"], "nodes" in e, "tags" in e)
            if key in seen:
                continue
            seen.add(key)
            elements.append(e)
    return {"elements": elements}


def _ways_tile(bbox) -> dict:
    b = bbox_str(bbox)
    q = f"""[out:json][timeout:280];
way["highway"]["highway"!~"^(motorway|motorway_link|construction|proposed|bus_guideway|raceway)$"]({b});
(._;>;);
out skel qt;
way["highway"]["highway"!~"^(motorway|motorway_link|construction|proposed|bus_guideway|raceway)$"]({b});
out tags qt;"""
    return query(q)


def protected_areas(bbox) -> list[dict]:
    b = bbox_str(bbox)
    q = f"""[out:json][timeout:200];
(
  relation["boundary"~"^(national_park|protected_area)$"]({b});
  way["boundary"~"^(national_park|protected_area)$"]({b});
);
out geom tags;"""
    return query(q)["elements"]
