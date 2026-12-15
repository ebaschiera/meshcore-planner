"""Repeaters heard by the MeshCore Italia analyzer (CoreScope), as evidence of a working network.

The analyzer's node list (``/api/nodes``) holds every node heard by its observers in the last 7
days, with first_seen, last_heard and advert_count, but no per-day history. We keep one: each
refresh records the UTC day of every repeater's last_heard in ``cache/analyzer_nodes/history.json``,
so after a few daily refreshes a repeater can be judged like the bot does ("heard on at least
MIN_DAYS distinct days of the last 7"). One call a day (~750 KB) is enough: the list changes by a
few percent a day and the evidence is judged over a 7-day window.

Positions are the ones declared in the adverts, the same as on the public MeshCore map (identical
for 1274 of 1281 repeaters on 2026-12-10): the analyzer proves that a repeater transmits, not where.

usage: python -m mcplan.analyzer            refresh the history if older than 20 h, print a summary
       python -m mcplan.analyzer --force    refresh now
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .files import replacing

ROOT = Path(__file__).resolve().parent.parent
URL = "https://analyzer.meshcoreitalia.it/api/nodes?limit=10000&sortBy=lastSeen"
HISTORY = Path(os.environ.get("MCPLAN_ANALYZER_HISTORY", ROOT / "cache" / "analyzer_nodes" / "history.json"))
KEEP_DAYS = 14          # days of history kept per repeater
MAX_AGE_H = 20.0        # a daily refresh, with slack for a timer that drifts
WINDOW_DAYS = 7.0       # evidence window, as for the bot (search.BOT_RECENT_DAYS)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _time(value: str | None) -> datetime | None:
    try:
        t = datetime.fromisoformat((value or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def fetch_nodes() -> list[dict]:
    """The analyzer's node list (network)."""
    req = urllib.request.Request(URL, headers={"User-Agent": "mcplan/0.1"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read())["nodes"]


def load(path: Path | None = None) -> dict:
    path = path or HISTORY
    try:
        return json.loads(path.read_text())
    except (FileNotFoundError, ValueError):     # another error must not pass for an empty history: the
        return {"fetched": None, "nodes": {}}   # next save would wipe the days collected so far


def record(history: dict, nodes: list[dict], fetched: datetime | None = None) -> dict:
    """Add one node list to the history (in place): the day of each repeater's last_heard joins its
    days, the other fields are replaced when present. Only repeaters with a position are kept.
    ``fetched`` (a real refresh) is stored as the time of the last refresh."""
    out = history.setdefault("nodes", {})
    for n in nodes:
        if n.get("role", "repeater") != "repeater":
            continue
        t = _time(n.get("last_heard"))
        if t is None:
            continue
        e = out.setdefault(n["public_key"].lower(), {"days": []})
        for k in ("name", "lat", "lon", "first_seen", "advert_count"):
            if n.get(k) is not None:
                e[k] = n[k]
        if t >= (_time(e.get("last_heard")) or t):
            e["last_heard"] = t.isoformat().replace("+00:00", "Z")
        e["days"] = sorted(set(e["days"]) | {t.date().isoformat()})
    latest = max((_time(e.get("last_heard")) for e in out.values()), default=None) or fetched or _now()
    cut = (latest - timedelta(days=KEEP_DAYS)).date().isoformat()
    for k in list(out):
        out[k]["days"] = [d for d in out[k]["days"] if d >= cut]
        if not out[k]["days"]:
            del out[k]
    if fetched is not None:
        history["fetched"] = fetched.isoformat().replace("+00:00", "Z")
    return history


def save(history: dict, path: Path | None = None) -> None:
    path = path or HISTORY
    with replacing(path) as tmp:        # a calculation and the daily reading may write at the same time
        tmp.write_text(json.dumps(history, separators=(",", ":")))


def refresh(max_age_h: float = MAX_AGE_H, path: Path | None = None, log=None) -> dict:
    """The history, refreshed from the analyzer when the last refresh is older than ``max_age_h``.
    On a network error the stored history is returned: its evidence fades out by itself. A history
    that cannot be saved (e.g. a read-only cache) is still returned, for this calculation only."""
    history = load(path)
    last = _time(history.get("fetched"))
    if last is not None and (_now() - last).total_seconds() < max_age_h * 3600:
        return history
    try:
        nodes = fetch_nodes()
    except Exception as e:   # keep the stored history; the next call retries
        if log:
            log(f"analyzer MeshCore Italia non raggiungibile ({type(e).__name__}): uso lo storico")
        return history
    record(history, nodes, _now())
    try:
        save(history, path)
    except OSError as e:
        if log:
            log(f"ATTENZIONE: storico dell'analyzer non salvato ({type(e).__name__}: {e})")
    return history


def activity(history: dict, now: datetime | None = None,
             window_days: float = WINDOW_DAYS) -> dict[str, dict]:
    """8-char key prefix -> {"days": distinct days heard in the window, "last": last_heard,
    "lat", "lon", "name"} for repeaters with a position heard within ``window_days``."""
    now = now or _now()
    since = now - timedelta(days=window_days)
    first = since.date().isoformat()
    out = {}
    for k, e in history.get("nodes", {}).items():
        t = _time(e.get("last_heard"))
        if t is None or t < since or not e.get("lat") or not e.get("lon"):
            continue
        out[k[:8]] = {"days": sum(1 for d in e["days"] if d >= first), "last": e["last_heard"],
                      "lat": e["lat"], "lon": e["lon"], "name": e.get("name", "")}
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Aggiorna lo storico dei repeater sentiti dall'analyzer")
    ap.add_argument("--force", action="store_true", help="scarica anche se lo storico è recente")
    args = ap.parse_args(argv)
    start = _now()
    h = refresh(0 if args.force else MAX_AGE_H, log=print)
    from .negatives import MIN_DAYS
    act = activity(h)
    print(f"storico: {HISTORY} (ultimo aggiornamento {h.get('fetched')})")
    print(f"repeater sentiti negli ultimi 7 giorni: {len(act)}, "
          f"in almeno {MIN_DAYS} giorni: {sum(a['days'] >= MIN_DAYS for a in act.values())}")
    # what is on disk, not what is in memory: for the daily job a reading not saved is a failure
    saved = _time(load().get("fetched"))
    return 1 if args.force and (saved is None or saved < start) else 0


if __name__ == "__main__":
    sys.exit(main())
