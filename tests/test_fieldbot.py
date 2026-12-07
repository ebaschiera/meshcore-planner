import csv
import json
import sqlite3
from datetime import datetime, timezone

import pytest

from mcplan import fieldbot
from mcplan.measurements import FIELDS


def _rep(key, name, lat=45.5, lon=12.1):
    return {"public_key": key, "adv_name": name, "adv_lat": lat, "adv_lon": lon}


FIXED = _rep("0221f1" + "0" * 58, "Mirano")
REPS = [
    FIXED,
    _rep("b3de3d" + "0" * 58, "Other"),
    _rep("aaaa01" + "0" * 58, "A1"),   # A1/A2 collide on the 2-byte hash "aaaa"
    _rep("aaaa02" + "0" * 58, "A2"),
]
TEST_KEY = "7e57" + "0" * 60
START = datetime(2026, 12, 14, 9, 30, tzinfo=timezone.utc)
END = datetime(2026, 12, 14, 10, 0, tzinfo=timezone.utc)


def _ts(h, m):
    return datetime(2026, 12, 14, h, m, tzinfo=timezone.utc).timestamp()


def _db(tmp_path):
    db = tmp_path / "bot.db"
    con = sqlite3.connect(db)
    con.execute("create table message_stats (timestamp int, sender_id text, channel text, content text, "
                "is_dm int, hops int, snr real, rssi int, path text)")
    con.execute("create table complete_contact_tracking (public_key text, name text)")
    con.execute("create table observed_paths (public_key text, path_hex text, bytes_per_hop int, "
                "first_seen text, last_seen text, observation_count int, packet_type text)")
    con.execute("create table packet_stream (timestamp real, data text, type text)")
    msgs = [
        (_ts(9, 31), "TEST-VS", "Public", "VS 01", 0, 1, 13.0, -22, "0221"),           # direct to Mirano
        (_ts(9, 32), "TEST-VS", "Public", "VS 02", 0, 1, 13.0, -22, "0221f1"),         # direct, 3 bytes
        (_ts(9, 33), "TEST-VS", "Public", "VS 03", 0, 2, 12.0, -23, "b3de,0221"),      # via another repeater
        (_ts(9, 34), "TEST-VS", "Public", "VS 05", 0, 2, 12.0, -23, "aaaa,0221"),      # ambiguous first hop
        (_ts(9, 35), "TEST-VS", "Public", "VS 06", 0, 1, 12.0, -23, "02"),             # 1-byte: unresolved
        (_ts(9, 10), "TEST-VS", "Public", "VS 00", 0, 1, 13.0, -22, "0221"),           # before the window
        (_ts(9, 36), "Someone", "Public", "VS 04", 0, 1, 13.0, -22, "0221"),           # other sender
    ]
    con.executemany("insert into message_stats values (?,?,?,?,?,?,?,?,?)", msgs)
    con.execute("insert into complete_contact_tracking values (?, 'TEST-VS')", (TEST_KEY,))
    # local Europe/Rome time = UTC + 1 h in December: 10:31 local is inside the 09:30-10:00 UTC window
    con.executemany("insert into observed_paths values (?,?,?,?,?,?,'advert')", [
        (TEST_KEY, "02210000", 2, "2026-12-14T10:31:00", "2026-12-14T10:31:00", 1),
        (TEST_KEY, "b3de0221", 2, "2026-12-14T10:40:00", "2026-12-14T10:40:00", 1),
        (TEST_KEY, "0221", 2, "2026-12-14T09:45:00", "2026-12-14T09:45:00", 1),   # 08:45 UTC: outside
    ])
    con.executemany("insert into packet_stream values (?,?, 'packet')", [
        (_ts(9, 40), json.dumps({"path": ["58", "0221"]})),
        (_ts(9, 41), json.dumps({"path": ["0221f1"]})),
        (_ts(9, 42), json.dumps({"path": ["02"]})),          # 1-byte last hop: not counted
        (_ts(11, 0), json.dumps({"path": ["0221"]})),        # outside the window
    ])
    con.commit()
    con.close()
    return db


def test_extract_counts_direct_messages_first_hops_and_adverts(tmp_path):
    res = fieldbot.extract(_db(tmp_path), REPS, "TEST-VS", START, END, "0221f1")
    msgs = res["messages"]
    assert [m["num"] for m in msgs] == [1, 2, 3, 5, 6]
    assert [m["direct_fixed"] for m in msgs] == [True, True, False, False, False]
    assert [m["first_hop"] for m in msgs] == ["Mirano", "Mirano", "Other", None, None]
    assert [a["first_hop"] for a in res["adverts"]] == ["Mirano", "Other"]
    assert res["fixed_relayed"] == 2
    text = fieldbot.report(res, expected=6)
    assert "5 di 6 (mancano: 4)" in text
    assert "(percorso = solo lui): 2" in text


def test_draft_rows_follow_the_measurement_format(tmp_path):
    res = fieldbot.extract(_db(tmp_path), REPS, "TEST-VS", START, END, "0221f1")
    rows = fieldbot.draft_rows(res, expected=30, raw_log="vs.json")
    assert [list(r) for r in rows] == [list(FIELDS)] * 2
    up, down = rows
    assert up["direction"] == "TEST-VS->Mirano" and down["direction"] == "Mirano->TEST-VS"
    assert (up["packets_sent"], up["packets_received"]) == (30, 2)
    assert up["outcome"] == "positive" and up["receiver_check"] == "passed"
    assert up["measured_at_utc"] == "2026-12-14T09:31:00Z"
    assert down["outcome"] == "" and down["rx_lat"] == ""
    out = tmp_path / "draft.csv"
    with out.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    assert next(csv.reader(out.open())) == list(FIELDS)


def test_no_direct_message_is_invalid_not_negative(tmp_path):
    res = fieldbot.extract(_db(tmp_path), REPS, "Someone", START, END, "0221f1")
    for m in res["messages"]:
        m["direct_fixed"] = False
    up = fieldbot.draft_rows(res)[0]
    assert up["outcome"] == "invalid" and up["packets_received"] == 0


def test_inputs_are_checked(tmp_path):
    with pytest.raises(ValueError):
        fieldbot.parse_utc("2026-12-14T09:30")
    assert fieldbot.parse_utc("2026-12-14T10:30+01:00") == START
    with pytest.raises(ValueError):
        fieldbot.extract(_db(tmp_path), REPS, "TEST-VS", START, END, "aaaa")
