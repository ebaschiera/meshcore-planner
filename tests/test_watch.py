"""The daily check of the data sent to the cloud (watch.py)."""
from __future__ import annotations

import json
import os
import sqlite3
import time
from datetime import datetime, timedelta, timezone

import pytest

from mcplan import analyzer, tilestore, watch

NOW = datetime(2026, 12, 14, 23, 30, tzinfo=timezone.utc)


def _bot(path, last):
    con = sqlite3.connect(path)
    con.execute("create table observed_paths (last_seen)")
    con.executemany("insert into observed_paths values (?)", [(t.isoformat(),) for t in last])
    con.commit()
    con.close()
    return path


def test_bot_extract(tmp_path):
    ok = _bot(tmp_path / "ok.db", [NOW - timedelta(days=9), NOW - timedelta(hours=20)])
    assert watch.bot_problem(ok, NOW) is None
    assert "44 ore" in watch.bot_problem(_bot(tmp_path / "old.db", [NOW - timedelta(hours=44)]), NOW)
    assert "vuoto" in watch.bot_problem(_bot(tmp_path / "empty.db", []), NOW)
    assert "illeggibile" in watch.bot_problem(tmp_path / "absent.db", NOW)


@pytest.mark.parametrize("old, problem", [(0, False), (1, False), (3, True)])
def test_prepared_sites(tmp_path, old, problem):
    folder = tmp_path / "cache" / "sites" / tilestore.SITES_FOLDER
    assert "nessun riquadro" in watch.sites_problem(tmp_path)
    folder.mkdir(parents=True)
    for i in range(20):
        p = folder / f"46.{i:02}_12.00_mountain_hiking.json"
        p.write_text("{}")
        t = time.time() - (33 if i < old else 31) * 86400
        os.utime(p, (t, t))
    assert bool(watch.sites_problem(tmp_path)) is problem


def test_old_data_are_an_error_in_the_log_and_not_a_failure(monkeypatch, capsys):
    monkeypatch.setattr(analyzer, "main", lambda argv: 0)
    monkeypatch.setattr(watch, "sites_problem", lambda: None)
    monkeypatch.setattr(watch, "bot_problem", lambda: "estratto vecchio")
    assert watch.main() == 0
    line = json.loads(capsys.readouterr().out)
    assert line["severity"] == "ERROR" and "estratto vecchio" in line["message"]
    monkeypatch.setattr(watch, "bot_problem", lambda: None)
    assert watch.main() == 0 and "ERROR" not in capsys.readouterr().out
    monkeypatch.setattr(analyzer, "main", lambda argv: 1)
    assert watch.main() == 1                # repeated by Cloud Run
