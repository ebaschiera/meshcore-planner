"""Continuous collector of the links seen by the MeshCore Italia analyzer (CoreScope).

The analyzer's packet API keeps only ~10 minutes of packets, so we poll it every 8 minutes, asking only
for packets since the previous poll (with an overlap; observations are deduplicated by id). MeshCore
Italia allowed this regular polling on 2026-12-20, asking to keep the load reasonable: one request per
poll, gzip, a recognisable User-Agent, and a growing pause after errors.

Nothing of the packets is kept but aggregates, in SQLite (``cache/analyzer_edges/edges.db``):

- ``edges``: consecutive hops of flood paths (origin side first), one row per hash pair and UTC day, with
  the number of observations and a 24-bit mask of the hours they were seen in. An advert from a repeater
  adds the hop from its own key to the first hash. Like the bot's ``mesh_connections``, hashes are kept as
  seen and resolved against the map when read: only hashes of at least 2 bytes are stored.
- ``edge_observers``: which observers saw each pair, to tell a link seen by many from a hash collision.
- ``receptions``: the last hop into each observer (the last hash, or the repeater whose advert came with an
  empty path) per day, with the sums of RSSI, SNR and of the power used by the calibration
  (RSSI + min(SNR, 0)), for later calibration of the radio model.
- ``observers``: positions and radio settings of the observers, refreshed every 6 hours.
- ``polls``: every poll, failed ones included, so that gaps longer than the API window are known.

usage: python -m mcplan.edgecollect            poll forever (run as a service)
       python -m mcplan.edgecollect --once     one poll
       python -m mcplan.edgecollect --stats    summary of the database
"""
from __future__ import annotations

import argparse
import gzip
import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode

from . import ENGINE_VERSION

ROOT = Path(__file__).resolve().parent.parent
API = os.environ.get("MCPLAN_ANALYZER_API", "https://analyzer.meshcoreitalia.it/api")
DB = Path(os.environ.get("MCPLAN_EDGES_DB", ROOT / "cache" / "analyzer_edges" / "edges.db"))
UA = f"meshcore-planner/{ENGINE_VERSION} (link statistics, github.com/ebaschiera/meshcore-planner)"

POLL_S = 480            # the API keeps ~10 minutes of packets (measured 2026-12-06)
OVERLAP_S = 120         # asked again from the previous poll, deduplicated by observation id
WINDOW_S = 600          # a pause longer than this between two polls loses packets
MAX_BACKOFF_S = 3600    # after repeated errors, at most one request an hour
OBSERVERS_S = 6 * 3600
SEEN_KEEP_S = 2 * 3600  # observation ids kept for deduplication
LIMIT = 20000           # packets per request; a poll returned at most 530 in the 48 h collection
FLOOD = {0, 1}          # transport flood and flood: the path is the route actually travelled
MIN_HASH_HEX = 4        # 1-byte hashes match too many repeaters
ORIGIN_HEX = 8          # prefix stored for the key of a repeater that sent an advert

SCHEMA = """
CREATE TABLE IF NOT EXISTS edges (
    from_hash TEXT NOT NULL, to_hash TEXT NOT NULL, day TEXT NOT NULL,
    n INTEGER NOT NULL, hours INTEGER NOT NULL,
    PRIMARY KEY (from_hash, to_hash, day)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS edge_observers (
    from_hash TEXT NOT NULL, to_hash TEXT NOT NULL, observer TEXT NOT NULL,
    n INTEGER NOT NULL, first_day TEXT NOT NULL, last_day TEXT NOT NULL,
    PRIMARY KEY (from_hash, to_hash, observer)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS receptions (
    hash TEXT NOT NULL, observer TEXT NOT NULL, day TEXT NOT NULL,
    n INTEGER NOT NULL, rssi_sum REAL NOT NULL, snr_sum REAL NOT NULL,
    p_sum REAL NOT NULL, p_sq REAL NOT NULL, p_min REAL NOT NULL, p_max REAL NOT NULL,
    PRIMARY KEY (hash, observer, day)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS observers (
    id TEXT PRIMARY KEY, name TEXT, lat REAL, lon REAL, radio TEXT, role TEXT, updated TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS seen (id INTEGER PRIMARY KEY, t REAL NOT NULL);
CREATE TABLE IF NOT EXISTS polls (
    id INTEGER PRIMARY KEY, t TEXT NOT NULL, since TEXT, ok INTEGER NOT NULL, packets INTEGER, observations INTEGER,
    new INTEGER, wire_bytes INTEGER, error TEXT);
"""


def log(msg: str) -> None:
    print(f"{datetime.now(timezone.utc):%Y-%m-%dT%H:%M:%SZ} {msg}", flush=True)


def connect(path: Path | None = None) -> sqlite3.Connection:
    path = path or DB
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.execute("PRAGMA journal_mode=WAL")      # the planner may read while the collector writes
    con.executescript(SCHEMA)
    return con


def get(path: str, params: dict | None = None) -> tuple[bytes, int]:
    """Body of one API answer (network) and the bytes that crossed the wire."""
    url = f"{API}{path}" + (f"?{urlencode(params)}" if params else "")
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Encoding": "gzip"})
    with urllib.request.urlopen(req, timeout=120) as r:
        body = r.read()
        wire = len(body)
        if r.headers.get("Content-Encoding") == "gzip":
            body = gzip.decompress(body)
    return body, wire


def _time(value: str | None) -> datetime | None:
    try:
        t = datetime.fromisoformat((value or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def _stamp(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _origin(packet: dict) -> str | None:
    """Key prefix of the repeater that sent an advert; None for other packets and other senders, whose
    keys may belong to personal devices and are never stored."""
    if packet.get("payload_type") != 4:
        return None
    try:
        d = json.loads(packet.get("decoded_json") or "")
    except (TypeError, ValueError):
        return None
    if not isinstance(d, dict) or not (d.get("flags") or {}).get("repeater"):
        return None
    key = str(d.get("pubKey") or "").lower()
    return key[:ORIGIN_HEX] if len(key) >= ORIGIN_HEX else None


def _hops(path: list, origin: str | None) -> list[str]:
    """The hashes of a path usable as nodes, origin first; [] if the hashes are too short."""
    hops = [str(h).lower() for h in path]
    if any(len(h) < MIN_HASH_HEX for h in hops):
        return []
    return ([origin] if origin else []) + hops


def process(con: sqlite3.Connection, packets: list[dict], now: float | None = None) -> dict:
    """Add the new flood observations of one answer to the aggregates, in one transaction."""
    now = time.time() if now is None else now
    edges: dict[tuple, list] = defaultdict(lambda: [0, 0])
    eobs: dict[tuple, list] = {}
    recs: dict[tuple, list] = {}
    stats = {"packets": len(packets), "observations": 0, "new": 0}
    ids = []
    for p in packets:
        if p.get("route_type") not in FLOOD:
            continue
        for o in p.get("observations") or []:
            stats["observations"] += 1
            oid = o.get("id")
            if oid is None:
                continue
            ids.append(int(oid))
    seen = set()
    for chunk in range(0, len(ids), 500):
        part = ids[chunk:chunk + 500]
        seen.update(r[0] for r in con.execute(
            f"SELECT id FROM seen WHERE id IN ({','.join('?' * len(part))})", part))
    for p in packets:
        if p.get("route_type") not in FLOOD:
            continue
        origin = _origin(p)
        for o in p.get("observations") or []:
            oid = o.get("id")
            if oid is None or int(oid) in seen:
                continue
            seen.add(int(oid))
            stats["new"] += 1
            t = _time(o.get("timestamp")) or _time(p.get("timestamp")) or datetime.fromtimestamp(now, timezone.utc)
            day, hour = t.date().isoformat(), t.hour
            observer = str(o.get("observer_id") or "").lower()
            try:
                path = json.loads(o.get("path_json") or "[]")
            except (TypeError, ValueError):
                continue
            hops = _hops(path, origin) if path else ([origin] if origin else [])
            for a, b in zip(hops, hops[1:]):
                if a == b:
                    continue
                e = edges[(a, b, day)]
                e[0] += 1
                e[1] |= 1 << hour
                if observer:
                    x = eobs.setdefault((a, b, observer), [0, day, day])
                    x[0] += 1
                    x[1], x[2] = min(x[1], day), max(x[2], day)
            rssi, snr = o.get("rssi"), o.get("snr")
            if hops and observer and rssi is not None and snr is not None:
                pw = float(rssi) + min(float(snr), 0.0)
                r = recs.setdefault((hops[-1], observer, day), [0, 0.0, 0.0, 0.0, 0.0, pw, pw])
                r[0] += 1
                r[1] += float(rssi)
                r[2] += float(snr)
                r[3] += pw
                r[4] += pw * pw
                r[5], r[6] = min(r[5], pw), max(r[6], pw)
    with con:
        con.executemany("INSERT OR IGNORE INTO seen VALUES (?, ?)", [(i, now) for i in seen])
        con.execute("DELETE FROM seen WHERE t < ?", (now - SEEN_KEEP_S,))
        con.executemany(
            "INSERT INTO edges VALUES (?, ?, ?, ?, ?) ON CONFLICT DO UPDATE SET "
            "n = n + excluded.n, hours = hours | excluded.hours",
            [(a, b, d, n, h) for (a, b, d), (n, h) in edges.items()])
        con.executemany(
            "INSERT INTO edge_observers VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT DO UPDATE SET "
            "n = n + excluded.n, first_day = min(first_day, excluded.first_day), "
            "last_day = max(last_day, excluded.last_day)",
            [(a, b, ob, n, f, la) for (a, b, ob), (n, f, la) in eobs.items()])
        con.executemany(
            "INSERT INTO receptions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO UPDATE SET "
            "n = n + excluded.n, rssi_sum = rssi_sum + excluded.rssi_sum, "
            "snr_sum = snr_sum + excluded.snr_sum, p_sum = p_sum + excluded.p_sum, "
            "p_sq = p_sq + excluded.p_sq, p_min = min(p_min, excluded.p_min), "
            "p_max = max(p_max, excluded.p_max)",
            [(h, ob, d, *v) for (h, ob, d), v in recs.items()])
    stats["edges"] = len(edges)
    return stats


def save_observers(con: sqlite3.Connection) -> int:
    body, _ = get("/observers")
    rows = json.loads(body)["observers"]
    now = _stamp(datetime.now(timezone.utc))
    with con:
        con.executemany(
            "INSERT INTO observers VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO UPDATE SET "
            "name = excluded.name, lat = excluded.lat, lon = excluded.lon, radio = excluded.radio, "
            "role = excluded.role, updated = excluded.updated",
            [(str(o["id"]).lower(), o.get("name"), o.get("lat"), o.get("lon"), o.get("radio"),
              o.get("nodeRole"), now) for o in rows if o.get("id")])
    return len(rows)


def last_ok(con: sqlite3.Connection) -> datetime | None:
    row = con.execute("SELECT max(t) FROM polls WHERE ok = 1").fetchone()
    return _time(row[0]) if row and row[0] else None


def poll(con: sqlite3.Connection) -> dict:
    """One request for the packets since the previous good poll; the outcome is recorded either way."""
    start = datetime.now(timezone.utc)
    prev = last_ok(con)
    since = _stamp(prev - timedelta(seconds=OVERLAP_S)) if prev else None
    params = {"limit": LIMIT, "expand": "observations"}
    if since:
        params["since"] = since
    try:
        body, wire = get("/packets", params)
        packets = json.loads(body).get("packets", [])
        stats = process(con, packets, start.timestamp())
    except Exception as e:
        with con:
            con.execute("INSERT INTO polls (t, since, ok, error) VALUES (?, ?, 0, ?)",
                        (_stamp(start), since, f"{type(e).__name__}: {e}"[:500]))
        raise
    stats["wire_bytes"] = wire
    with con:
        con.execute("INSERT INTO polls (t, since, ok, packets, observations, new, wire_bytes) "
                    "VALUES (?, ?, 1, ?, ?, ?, ?)",
                    (_stamp(start), since, stats["packets"], stats["observations"], stats["new"], wire))
    if len(packets) >= LIMIT:
        log(f"ATTENZIONE: {len(packets)} pacchetti, il limite della richiesta: alcuni possono mancare")
    return stats


def gaps(con: sqlite3.Connection, window_s: float = WINDOW_S) -> list[tuple[str, str, float]]:
    """Intervals between two good polls longer than the API window: packets were lost there.
    Returns (from, to, lost seconds)."""
    times = [_time(r[0]) for r in con.execute("SELECT t FROM polls WHERE ok = 1 ORDER BY t")]
    out = []
    for a, b in zip(times, times[1:]):
        lost = (b - a).total_seconds() - window_s
        if lost > 0:
            out.append((_stamp(a), _stamp(b), lost))
    return out


def run() -> None:
    con = connect()
    log(f"start: {DB}, una richiesta ogni {POLL_S} s, {UA}")
    next_observers = 0.0
    failures = 0
    while True:
        t0 = time.time()
        wait = POLL_S
        try:
            if t0 >= next_observers:
                log(f"osservatori: {save_observers(con)}")
                next_observers = t0 + OBSERVERS_S
            s = poll(con)
            failures = 0
            log(f"{s['packets']} pacchetti, {s['new']} ricezioni nuove su {s['observations']}, "
                f"{s['edges']} archi, {s['wire_bytes']} byte")
        except Exception as e:                  # keep collecting, but back off: their server comes first
            failures += 1
            wait = min(POLL_S * 2 ** failures, MAX_BACKOFF_S)
            if isinstance(e, urllib.error.HTTPError) and e.code == 429:
                try:
                    wait = max(wait, float(e.headers.get("Retry-After") or 0))
                except ValueError:
                    pass
            log(f"errore ({failures} di fila), prossimo tentativo fra {wait:.0f} s: {type(e).__name__}: {e}")
        time.sleep(max(0.0, wait - (time.time() - t0)))


def stats(con: sqlite3.Connection) -> str:
    ok, bad, first, last = con.execute(
        "SELECT sum(ok), sum(1 - ok), min(t), max(t) FROM polls").fetchone()
    wire = con.execute("SELECT coalesce(sum(wire_bytes), 0), coalesce(sum(new), 0) FROM polls").fetchone()
    pairs, days = con.execute("SELECT count(DISTINCT from_hash || '>' || to_hash), count(DISTINCT day) "
                              "FROM edges").fetchone()
    g = gaps(con)
    lines = [f"database: {DB}",
             f"richieste: {ok or 0} riuscite, {bad or 0} fallite, dal {first} al {last}",
             f"scaricati {wire[0] / 1e6:.1f} MB, {wire[1]} ricezioni nuove",
             f"archi: {pairs} coppie di hash in {days} giorni",
             f"ricezioni: {con.execute('SELECT count(*) FROM receptions').fetchone()[0]} righe, "
             f"osservatori: {con.execute('SELECT count(*) FROM observers').fetchone()[0]}",
             f"buchi oltre la finestra dell'API: {len(g)}, {sum(x[2] for x in g) / 60:.0f} minuti persi"]
    lines += [f"  {a} -> {b}: {lost / 60:.0f} min" for a, b, lost in g[-10:]]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--once", action="store_true", help="one poll and exit")
    ap.add_argument("--stats", action="store_true", help="summary of the database")
    args = ap.parse_args(argv)
    if args.stats:
        print(stats(connect()))
        return 0
    if args.once:
        con = connect()
        print(poll(con))
        return 0
    run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
