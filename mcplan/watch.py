"""Daily job of the cloud planner: read the analyzer, then check that the data sent from home are recent.

When they stop coming nothing breaks: calculations go on with old data, and give other chains or take
longer. So the job writes an error in the log, and an alert of Google Cloud sends it by email
(infra/alerts.tf). A failed reading of the analyzer ends with an error instead, to be repeated.

usage: python -m mcplan.watch
"""
from __future__ import annotations

import json
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from . import analyzer, tilestore
from .observed import BOT_DB, bot_time

BOT_MAX_AGE_H = 30.0        # sent every day: above this, one was missed
# Rebuilt on the first of the month, 31 days apart at most: above this a refresh was missed, and there
# are still two days before the tiles expire (tilestore.SITES_MAX_AGE_DAYS)
SITES_MAX_AGE_DAYS = 32.5
SITES_OLD_SHARE = 0.1       # a few tiles may fail, or be made here by a calculation


def bot_problem(db: Path = BOT_DB, now: datetime | None = None) -> str | None:
    """What is wrong with the extract of the bot database, or None."""
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            last = bot_time(con.execute("select max(last_seen) from observed_paths").fetchone()[0])
        finally:
            con.close()
    except sqlite3.Error as e:
        return f"estratto del bot illeggibile ({e})"
    if last is None:
        return "estratto del bot vuoto"
    age = ((now or datetime.now(timezone.utc)) - last).total_seconds() / 3600
    if age > BOT_MAX_AGE_H:
        return (f"estratto del bot vecchio di {age:.0f} ore: controllare cache/upload_bot_data.log sul server "
                "di casa")
    return None


def sites_problem(root: Path | None = None, now: float | None = None) -> str | None:
    """What is wrong with the prepared sites, or None."""
    folder = (root or tilestore.ROOT) / "cache" / "sites" / tilestore.SITES_FOLDER
    ages = [((now or time.time()) - p.stat().st_mtime) / 86400 for p in folder.glob("*.json")]
    if not ages:
        return f"nessun riquadro pronto in {tilestore.SITES_FOLDER}"
    old = sum(a > SITES_MAX_AGE_DAYS for a in ages)
    if old > SITES_OLD_SHARE * len(ages):
        return (f"{old} riquadri pronti su {len(ages)} hanno più di {SITES_MAX_AGE_DAYS:.0f} giorni: controllare "
                "cache/update_local_data.log sul server di casa")
    return None


def main() -> int:
    if analyzer.main(["--force"]):
        return 1
    problems = [p for p in (bot_problem(), sites_problem()) if p]
    for p in problems:      # on Cloud Run a line of JSON gives its severity to the log entry
        print(json.dumps({"severity": "ERROR", "message": f"dati non aggiornati: {p}"}, ensure_ascii=False))
    if not problems:
        print("dati di casa aggiornati")
    return 0                # repeating the job would not bring the data


if __name__ == "__main__":
    sys.exit(main())
