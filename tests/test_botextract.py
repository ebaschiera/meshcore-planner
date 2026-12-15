"""The extract of the bot database sent to the cloud (botextract.py)."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from mcplan import botextract, nodes
from mcplan.negatives import observations
from mcplan.observed import edges

NOW = datetime(2026, 12, 14, 12, tzinfo=timezone.utc)
REPEATERS = [{"public_key": k * 8, "type": 2, "adv_name": k, "adv_lat": 46.0, "adv_lon": 12.0 + i / 10,
              "updated_date": "2026-12-14T00:00:00Z"} for i, k in enumerate(("aaaa", "bbbb", "cccc"))]
PHONE = "dddd" * 8


@pytest.fixture
def bot(tmp_path, monkeypatch):
    """-> function that writes a bot database whose last sighting is ``last``."""
    monkeypatch.setattr(nodes, "repeater_index", lambda *a: REPEATERS)
    monkeypatch.setattr(nodes, "fetch", lambda *a: REPEATERS)

    def write(last: str = "2026-12-14T12:30:00", paths: bool = True):
        db = tmp_path / "bot.db"
        db.unlink(missing_ok=True)
        con = sqlite3.connect(db)
        con.execute("create table message_stats (content)")
        con.execute("insert into message_stats values ('a private message')")
        con.execute("create table channels (key)")
        con.execute("insert into channels values ('a channel key')")
        con.execute("create table mesh_connections (id, from_prefix, to_prefix, from_public_key, "
                    "observation_count, first_seen, last_seen)")
        con.execute("insert into mesh_connections values (1, 'aaaa', 'bbbb', ?, 3, '2026-12-01', ?)",
                    (PHONE, last))
        con.execute("create table observed_paths (id, public_key, packet_hash, path_hex, bytes_per_hop, "
                    "packet_type, observation_count, first_seen, last_seen)")
        if paths:
            con.executemany("insert into observed_paths values (?, ?, 'h', ?, ?, ?, 1, '2026-12-01', ?)", [
                (1, REPEATERS[0]["public_key"].upper(), "bbbbcccc", 2, "advert", last),
                (2, PHONE, "aaaabbbb", 2, "advert", last),
                (3, REPEATERS[0]["public_key"], "bbcc", 1, "advert", last),       # 1-byte hashes: ambiguous
                (4, PHONE, "aaaacccc", 2, "message", last)])
        con.commit()
        con.close()
        return db
    return write


def test_only_what_a_calculation_reads_leaves_home(bot, tmp_path):
    out = tmp_path / "out.db"
    assert botextract.extract(out, bot(), NOW) == {"mesh_connections": 1, "observed_paths": 2}
    con = sqlite3.connect(out)
    assert {n for n, in con.execute("select name from sqlite_master")} == {"mesh_connections", "observed_paths"}
    assert con.execute("select distinct packet_type, bytes_per_hop from observed_paths").fetchall() == [
        ("advert", 2)]
    data = out.read_bytes()
    assert b"private" not in data and b"channel key" not in data and PHONE.encode() not in data


def test_the_extract_gives_the_same_evidence(bot, tmp_path):
    db, out = bot(), tmp_path / "out.db"
    botextract.extract(out, db, NOW)
    assert observations(REPEATERS, out) == observations(REPEATERS, db)
    assert edges(out) == edges(db) and len(edges(out)[0]) == 1


def test_no_extract_from_a_silent_or_empty_bot(bot, tmp_path):
    out = tmp_path / "out.db"
    with pytest.raises(ValueError, match="non registra nulla"):
        botextract.extract(out, bot((NOW - timedelta(days=3)).isoformat()), NOW)
    with pytest.raises(ValueError, match="observed_paths: nessun dato"):
        botextract.extract(out, bot(paths=False), NOW)
    assert botextract.main([str(out), "--db", str(tmp_path / "absent.db")]) == 1
    assert not out.exists()         # the script then leaves the previous extract in the bucket
