"""Phase 0 (minimal): MeshCore public map nodes, cached, with freshness classes."""
from __future__ import annotations

import json
import math
import time
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Mapping
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "cache" / "nodes.json"
URL = "https://map.meshcore.io/api/v1/nodes"
REPEATER = 2


@dataclass(frozen=True)
class FreshnessWindow:
    """Relative age windows used to classify map adverts."""

    active_days: float = 14.0
    dormant_days: float = 180.0
    future_tolerance_days: float = 2.0

    @classmethod
    def from_mapping(cls, values: Mapping | None = None) -> "FreshnessWindow":
        values = values or {}
        window = cls(**{k: float(values[k]) for k in (
            "active_days", "dormant_days", "future_tolerance_days") if k in values})
        nums = (window.active_days, window.dormant_days, window.future_tolerance_days)
        if not all(math.isfinite(v) and v >= 0 for v in nums):
            raise ValueError("freshness windows must be finite and non-negative")
        if window.active_days > window.dormant_days:
            raise ValueError("freshness.active_days cannot exceed freshness.dormant_days")
        return window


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


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        t = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def last_heard(node: Mapping) -> str:
    """When the public map last received the node.

    ``updated_date`` is set by the map server when an uploader reports the node; ``last_advert`` is the
    timestamp written by the node itself, and many repeaters have an RTC stuck in 2024 or 1970 after a
    reboot. The node clock is used only when the server date is missing or unreadable.
    """
    for key in ("updated_date", "last_advert"):
        if _parse_time(node.get(key)) is not None:
            return node[key]
    return ""


def freshness(last_advert: str, now: datetime | None = None,
              window: FreshnessWindow | Mapping | None = None) -> str:
    window = window if isinstance(window, FreshnessWindow) else FreshnessWindow.from_mapping(window)
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    t = _parse_time(last_advert)
    if t is None:
        return "unknown"
    age = (now - t).total_seconds() / 86400
    if age < -window.future_tolerance_days:
        return "unknown"       # clock too far in the future
    if age < window.active_days:
        return "active"
    if age < window.dormant_days:
        return "dormant"
    return "dead"


def repeaters(bbox=(43.5, 10.5, 47.2, 14.2), *,
              window: FreshnessWindow | Mapping | None = None,
              include_freshness: set[str] | frozenset[str] | None = None,
              now: datetime | None = None) -> list[dict]:
    """Repeaters inside bbox, optionally filtered by relative freshness class."""
    la0, lo0, la1, lo1 = bbox
    window = window if isinstance(window, FreshnessWindow) else FreshnessWindow.from_mapping(window)
    now = now or datetime.now(timezone.utc)
    out = []
    for n in fetch():
        if n.get("type") != REPEATER or not n.get("adv_lat"):
            continue
        if not (la0 < n["adv_lat"] < la1 and lo0 < n["adv_lon"] < lo1):
            continue
        heard = last_heard(n)
        state = freshness(heard, now=now, window=window)
        if include_freshness is not None and state not in include_freshness:
            continue
        n = dict(n, freshness=state, last_heard=heard)
        out.append(n)
    return out


def by_prefix(nodes: list[dict], prefix: str) -> list[dict]:
    p = prefix.lower()
    return [n for n in nodes if n["public_key"].lower().startswith(p)]
