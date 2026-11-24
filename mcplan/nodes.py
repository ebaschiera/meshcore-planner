"""Phase 0 (minimal): MeshCore public map nodes, cached, with freshness classes."""
from __future__ import annotations

import json
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "cache" / "nodes.json"
URL = "https://map.meshcore.io/api/v1/nodes"
REPEATER = 2


def fetch(max_age_h: float = 24) -> list[dict]:
    if CACHE.exists() and time.time() - CACHE.stat().st_mtime < max_age_h * 3600:
        return json.loads(CACHE.read_text())
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(URL, headers={"User-Agent": "mcplan/0.1"})
    with urllib.request.urlopen(req, timeout=120) as r:
        data = r.read()
    tmp = CACHE.with_suffix(".part")
    tmp.write_bytes(data)
    tmp.rename(CACHE)
    return json.loads(data)


def freshness(last_advert: str, now: datetime | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    try:
        t = datetime.fromisoformat(last_advert.replace("Z", "+00:00"))
    except Exception:
        return "unknown"
    age = (now - t).total_seconds() / 86400
    if age < -2 or t.year < 2020:
        return "unknown"       # clock garbage (future / 1970)
    if age < 14:
        return "active"
    if age < 180:
        return "dormant"
    return "dead"


def repeaters(bbox=(43.5, 10.5, 47.2, 14.2), min_last="2026-01") -> list[dict]:
    """Repeaters with a position inside bbox (lat0, lon0, lat1, lon1)."""
    la0, lo0, la1, lo1 = bbox
    out = []
    for n in fetch():
        if n.get("type") != REPEATER or not n.get("adv_lat"):
            continue
        if not (la0 < n["adv_lat"] < la1 and lo0 < n["adv_lon"] < lo1):
            continue
        if (n.get("last_advert") or "") < min_last:
            continue
        n = dict(n, freshness=freshness(n.get("last_advert", "")))
        out.append(n)
    return out


def by_prefix(nodes: list[dict], prefix: str) -> list[dict]:
    p = prefix.lower()
    return [n for n in nodes if n["public_key"].lower().startswith(p)]
