"""Link-existence observations from the meshcore-bot DB (adjacent hops in received paths).

Only multi-byte hashes (>=2 bytes) that resolve to exactly one mapped repeater are used.
Each edge = two consecutive forwarders in a real packet path => an RF link that worked at least once.
"""
from __future__ import annotations

import math
import os
import sqlite3
import tomllib
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from . import nodes as nodes_mod

BOT_DB = Path(os.environ.get("MCPLAN_BOT_DB",
                           Path.home() / "docker/meshcore-bot/data/databases/meshcore_bot.db"))
# the bot stores naive local timestamps (its container runs with TZ=Europe/Rome)
BOT_TZ = ZoneInfo(os.environ.get("MCPLAN_BOT_TZ", "Europe/Rome"))


# repeaters moved to another place: what the bot saw of them before is not about where they are now
MOVED = Path(__file__).resolve().parent.parent / "config" / "moved_repeaters.toml"


def bot_time(value: str | None) -> datetime | None:
    """A bot timestamp (naive = the bot's local time) as an aware UTC datetime."""
    try:
        t = datetime.fromisoformat(value or "")
    except ValueError:
        return None
    return (t if t.tzinfo else t.replace(tzinfo=BOT_TZ)).astimezone(timezone.utc)


def moved_repeaters(path: Path | None = None) -> dict[str, datetime]:
    """Public key prefix (lower case) -> when the repeater was moved to its current place."""
    path = path or MOVED
    if not path.exists():
        return {}
    out = {}
    for m in tomllib.loads(path.read_text()).get("moved", []):
        if m["at"].tzinfo is None:
            raise ValueError(f"{path.name}: 'at' needs a UTC offset ({m['key']})")
        out[m["key"].lower()] = m["at"]
    return out


def before_move(public_key: str, seen: str | None, moved: dict[str, datetime]) -> bool:
    """True when the bot's sighting ``seen`` of a moved repeater is older than its move (or undated)."""
    at = next((t for k, t in moved.items() if public_key.lower().startswith(k)), None)
    if at is None:
        return False
    t = bot_time(seen)
    return t is None or t < at


def _km(a, b):
    p1, p2 = math.radians(a["adv_lat"]), math.radians(b["adv_lat"])
    dl = math.radians(b["adv_lon"] - a["adv_lon"])
    return 6371 * 2 * math.asin(math.sqrt(math.sin((p2 - p1) / 2) ** 2
                                          + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2))


def edges(db: Path = BOT_DB, min_prefix_hex: int = 4, max_km: float = 150.0):
    reps = nodes_mod.repeaters()
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    rows = con.execute("select from_prefix,to_prefix,observation_count,first_seen,last_seen "
                       "from mesh_connections").fetchall()
    lookup = nodes_mod.PrefixIndex(reps)
    merged: dict[tuple, dict] = {}
    skipped = {"short_hash": 0, "ambiguous": 0, "too_far": 0, "moved": 0}
    moved = moved_repeaters()
    for f, t, cnt, fs, ls in rows:
        if len(f) < min_prefix_hex or len(t) < min_prefix_hex:
            skipped["short_hash"] += 1
            continue
        a, b = lookup(f), lookup(t)
        if len(a) != 1 or len(b) != 1 or a[0]["public_key"] == b[0]["public_key"]:
            skipped["ambiguous"] += 1
            continue
        a, b = a[0], b[0]
        if any(before_move(n["public_key"], ls, moved) for n in (a, b)):
            skipped["moved"] += 1
            continue
        km = _km(a, b)
        if km > max_km:
            skipped["too_far"] += 1
            continue
        key = tuple(sorted((a["public_key"], b["public_key"])))
        e = merged.setdefault(key, {"a": a, "b": b, "km": km, "obs": 0, "directions": set(), "last": ""})
        e["obs"] += cnt
        e["directions"].add((a["public_key"][:4], b["public_key"][:4]))
        e["last"] = max(e["last"], ls or "")
    return list(merged.values()), skipped
