"""Phase 0 (minimal): MeshCore public map nodes, cached, with freshness classes."""
from __future__ import annotations

import json
import math
import threading
import time
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Mapping
from pathlib import Path

from .files import replacing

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


def _download(max_age_h: float) -> None:
    """Bring CACHE up to date when it is missing or too old."""
    if CACHE.exists() and time.time() - CACHE.stat().st_mtime < max_age_h * 3600:
        return
    req = urllib.request.Request(URL, headers={"User-Agent": "mcplan/0.1"})
    with urllib.request.urlopen(req, timeout=120) as r:
        data = r.read()
    with replacing(CACHE) as tmp:      # the web app and a calculation may refresh it at the same time
        tmp.write_bytes(data)


def fetch(max_age_h: float = 24) -> list[dict]:
    _download(max_age_h)
    return json.loads(CACHE.read_text())


_index: tuple[float, list[dict]] | None = None
_index_lock = threading.Lock()


def repeater_index(max_age_h: float = 24) -> list[dict]:
    """The repeaters of the map, kept in memory until the file changes: for the web app, which asks for
    them at every move of the map. Reading the whole file takes 600 MB: other nodes and the fields nobody
    uses here are dropped while parsing."""
    global _index

    def keep(d: dict):
        if "public_key" not in d:
            return d                   # a dict inside a node
        if d.get("type") != REPEATER or not d.get("adv_lat"):
            return None
        return {k: d.get(k) for k in ("public_key", "type", "adv_name", "adv_lat", "adv_lon",
                                      "updated_date", "last_advert")}

    with _index_lock:
        _download(max_age_h)
        changed = CACHE.stat().st_mtime
        if _index is None or _index[0] != changed:
            _index = changed, [n for n in json.loads(CACHE.read_bytes(), object_hook=keep) if n]
        return _index[1]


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
              now: datetime | None = None, nodes: list[dict] | None = None) -> list[dict]:
    """Repeaters inside bbox, optionally filtered by relative freshness class. ``nodes``: where to look,
    the repeaters of the whole map by default (``repeater_index``: the file is parsed once, not at
    every call)."""
    la0, lo0, la1, lo1 = bbox
    window = window if isinstance(window, FreshnessWindow) else FreshnessWindow.from_mapping(window)
    now = now or datetime.now(timezone.utc)
    out = []
    for n in repeater_index() if nodes is None else nodes:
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


class PrefixIndex:
    """``by_prefix`` over the same nodes many times (thousands of path hashes): one dict per prefix
    length, built at the first lookup of that length. Same results, in the same order."""

    def __init__(self, nodes: list[dict]):
        self._nodes = nodes
        self._by_len: dict[int, dict[str, list[dict]]] = {}

    def __call__(self, prefix: str) -> list[dict]:
        p = prefix.lower()
        table = self._by_len.get(len(p))
        if table is None:
            table = self._by_len[len(p)] = {}
            for n in self._nodes:
                table.setdefault(n["public_key"].lower()[:len(p)], []).append(n)
        return list(table.get(p, ()))
