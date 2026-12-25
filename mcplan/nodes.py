"""Phase 0 (minimal): MeshCore public map nodes, cached, with freshness classes."""
from __future__ import annotations

import json
import math
import threading
import time
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from http.client import HTTPException
from typing import Mapping
from pathlib import Path

from .files import Unavailable, replacing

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


RETRY_S = 600                       # after a failed download the old copy is used without asking again
_failed: tuple[float, str] = (-math.inf, "")        # when the last download failed, and why
_index: tuple[float, list[dict]] | None = None
_index_lock = threading.Lock()


def _parse(raw: bytes) -> list[dict]:
    """The repeaters with a position. Reading the whole file takes 600 MB: other nodes and the fields
    nobody uses here are dropped while parsing. ValueError when it is not the list of nodes."""
    def keep(d: dict):
        if "public_key" not in d:
            return d                   # a dict inside a node
        if d.get("type") != REPEATER or not d.get("adv_lat"):
            return None
        return {k: d.get(k) for k in ("public_key", "type", "adv_name", "adv_lat", "adv_lon",
                                      "updated_date", "last_advert")}

    try:
        data = json.loads(raw, object_hook=keep)
    except ValueError:
        data = None
    if not isinstance(data, list):
        raise ValueError("risposta non valida, servizio forse in manutenzione")
    return [n for n in data if isinstance(n, dict) and "public_key" in n]


def _age_h() -> float:
    try:
        return (time.time() - CACHE.stat().st_mtime) / 3600
    except FileNotFoundError:
        return math.inf


def _download() -> list[dict] | None:
    """Replace CACHE with the map of now -> its repeaters. None when the service does not give a usable
    answer, now or less than RETRY_S ago: CACHE is left as it was."""
    global _failed
    if time.time() - _failed[0] < RETRY_S:
        return None
    try:
        req = urllib.request.Request(URL, headers={"User-Agent": "mcplan/0.1"})
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read()
        found = _parse(raw)
        if not found:                  # valid JSON, but the map is never empty
            raise ValueError("nessun repeater nella risposta")
    except (OSError, HTTPException, ValueError) as e:
        _failed = time.time(), str(e)
        return None
    with replacing(CACHE) as tmp:      # the web app and a calculation may refresh it at the same time
        tmp.write_bytes(raw)
    _failed = -math.inf, ""
    return found


def repeater_index(max_age_h: float = 24) -> list[dict]:
    """The repeaters of the map, kept in memory until the file changes: the web app asks for them at
    every move of the map. The file is refreshed when older than ``max_age_h``; when the service is down
    the old copy is used, whatever its age (see ``outage``). ``Unavailable`` without any copy."""
    global _index
    with _index_lock:
        if _age_h() >= max_age_h and (found := _download()) is not None:
            _index = CACHE.stat().st_mtime, found
        for again in (True, False):
            try:
                changed = CACHE.stat().st_mtime
                if _index is None or _index[0] != changed:
                    _index = changed, _parse(CACHE.read_bytes())
                return _index[1]
            except (FileNotFoundError, ValueError):     # no copy, or one saved before answers were checked
                if again and (found := _download()) is not None:
                    _index = CACHE.stat().st_mtime, found
        raise Unavailable(f"Mappa dei repeater MeshCore non disponibile ({_failed[1]}): riprovare più tardi")


def outage(max_age_h: float = 24) -> tuple[float, str] | None:
    """(age in hours of the copy in use, reason) when the map could not be refreshed, otherwise None."""
    age = _age_h()
    return (age, _failed[1]) if _failed[1] and max_age_h <= age < math.inf else None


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
