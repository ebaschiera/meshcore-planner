"""What a calculation needs of the meshcore-bot database, and nothing else: for the planner in the cloud.

The whole database also holds the text of messages and the keys of channels, and must never leave home.
The extract has two tables, with the columns observed.py and negatives.py read:

- mesh_connections: which nodes were seen next to each other;
- observed_paths: the paths of the adverts with hashes of 2 bytes or more. The public key of who sent the
  advert is kept only for a repeater of the map: the others may be personal devices, and are not used.

usage: python -m mcplan.botextract OUT.db
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import nodes as nodes_mod
from .observed import BOT_DB, bot_time

MAX_AGE_DAYS = 1.0      # a bot silent for longer has a problem: better to keep the previous extract

CONNECTIONS = ("from_prefix", "to_prefix", "observation_count", "first_seen", "last_seen")
PATHS = ("public_key", "path_hex", "bytes_per_hop", "observation_count", "first_seen", "last_seen",
         "packet_type")


def extract(out: Path, db: Path = BOT_DB, now: datetime | None = None) -> dict[str, int]:
    """Write the extract to ``out``; -> rows of each table. ValueError when the bot has nothing recent:
    an empty table changes the chains of every calculation."""
    mapped = {n["public_key"].lower() for n in nodes_mod.repeater_index()}
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        con.execute("begin")            # both tables as they are at the same moment
        connections = con.execute(f"select {', '.join(CONNECTIONS)} from mesh_connections").fetchall()
        paths = con.execute(f"select {', '.join(PATHS)} from observed_paths "
                            "where packet_type = 'advert' and bytes_per_hop >= 2").fetchall()
    finally:
        con.close()
    paths = [(key if (key or "").lower() in mapped else "", *rest) for key, *rest in paths]
    for what, rows, seen in (("mesh_connections", connections, CONNECTIONS.index("last_seen")),
                             ("observed_paths", paths, PATHS.index("last_seen"))):
        last = bot_time(max((r[seen] or "" for r in rows), default=""))
        if last is None:
            raise ValueError(f"{what}: nessun dato nel database del bot")
        age = ((now or datetime.now(timezone.utc)) - last).total_seconds() / 86400
        if age > MAX_AGE_DAYS:
            raise ValueError(f"{what}: il bot non registra nulla da {age:.1f} giorni")
    if not any(key for key, *_ in paths):
        raise ValueError("observed_paths: nessun advert di un repeater della mappa")
    out.unlink(missing_ok=True)
    new = sqlite3.connect(out)
    try:
        with new:
            for table, columns, rows in (("mesh_connections", CONNECTIONS, connections),
                                         ("observed_paths", PATHS, paths)):
                new.execute(f"create table {table} ({', '.join(columns)})")
                new.executemany(f"insert into {table} values ({', '.join('?' * len(columns))})", rows)
    finally:
        new.close()
    return {"mesh_connections": len(connections), "observed_paths": len(paths)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Estratto del database del bot per il planner nel cloud")
    ap.add_argument("out", type=Path)
    ap.add_argument("--db", type=Path, default=BOT_DB)
    a = ap.parse_args(argv)
    try:
        rows = extract(a.out, a.db)
    except (ValueError, sqlite3.Error) as e:
        print(f"estratto non fatto: {e}", file=sys.stderr)
        return 1
    print(f"estratto: {', '.join(f'{n} righe di {t}' for t, n in rows.items())}, "
          f"{a.out.stat().st_size / 1e6:.1f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
