import json
from datetime import datetime, timedelta, timezone

import pytest

from mcplan import edgecollect as ec

REP_KEY = "b0ffb458f755f7489f3ff28c7a1a0bbed278c6d34ae325e657fc9ec0a0cd95a1"


def obs(oid, path, observer="OBS1", rssi=-110, snr=-5, ts="2026-12-20T10:15:00.000Z"):
    return {"id": oid, "observer_id": observer, "path_json": json.dumps(path), "rssi": rssi, "snr": snr,
            "timestamp": ts}


def packet(observations, route=1, payload=5, decoded=None):
    return {"route_type": route, "payload_type": payload, "observations": observations,
            "decoded_json": json.dumps(decoded) if decoded is not None else None,
            "timestamp": "2026-12-20T10:15:00Z"}


def advert(observations, repeater=True):
    return packet(observations, payload=4,
                  decoded={"type": "ADVERT", "pubKey": REP_KEY, "flags": {"repeater": repeater}})


@pytest.fixture
def con(tmp_path):
    return ec.connect(tmp_path / "e.db")


def rows(con, table):
    return con.execute(f"SELECT * FROM {table} ORDER BY 1, 2, 3").fetchall()


def test_consecutive_hops_become_edges_with_hour_mask(con):
    ec.process(con, [packet([obs(1, ["AB12", "cd34", "ef56"])]),
                     packet([obs(2, ["ab12", "cd34"], ts="2026-12-20T13:00:00Z")])])
    assert rows(con, "edges") == [("ab12", "cd34", "2026-12-20", 2, (1 << 10) | (1 << 13)),
                                  ("cd34", "ef56", "2026-12-20", 1, 1 << 10)]
    assert [r[:4] for r in rows(con, "edge_observers")] == [("ab12", "cd34", "obs1", 2),
                                                            ("cd34", "ef56", "obs1", 1)]


def test_last_hop_reception_keeps_signal_sums(con):
    ec.process(con, [packet([obs(1, ["ab12", "cd34"], rssi=-100, snr=4),
                             obs(2, ["cd34"], rssi=-120, snr=-8)])])
    (h, o, d, n, rssi, snr, p, sq, lo, hi), = rows(con, "receptions")
    assert (h, o, d, n) == ("cd34", "obs1", "2026-12-20", 2)
    assert (rssi, snr, p, lo, hi) == (-220, -4, -228, -128, -100)
    assert sq == 100 ** 2 + 128 ** 2


def test_same_answer_twice_counts_once(con):
    body = [packet([obs(1, ["ab12", "cd34"])])]
    ec.process(con, body)
    s = ec.process(con, body)
    assert s["new"] == 0
    assert rows(con, "edges")[0][3] == 1
    assert rows(con, "receptions")[0][3] == 1


def test_short_hashes_and_direct_routes_are_ignored(con):
    ec.process(con, [packet([obs(1, ["ab", "cd", "ef"])]),
                     packet([obs(2, ["ab12", "cd34"])], route=2)])
    assert rows(con, "edges") == []
    assert rows(con, "receptions") == []


def test_repeater_advert_adds_origin_hop_and_zero_hop_reception(con):
    ec.process(con, [advert([obs(1, ["ab12"]), obs(2, [], observer="OBS2")])])
    assert [r[:2] for r in rows(con, "edges")] == [(REP_KEY[:8], "ab12")]
    assert [r[:2] for r in rows(con, "receptions")] == [("ab12", "obs1"), (REP_KEY[:8], "obs2")]


def test_keys_of_non_repeaters_are_never_stored(con):
    ec.process(con, [advert([obs(1, ["ab12", "cd34"]), obs(2, [], observer="OBS2")], repeater=False)])
    assert [r[:2] for r in rows(con, "edges")] == [("ab12", "cd34")]
    assert [r[:2] for r in rows(con, "receptions")] == [("cd34", "obs1")]
    assert REP_KEY[:8] not in json.dumps(rows(con, "edges") + rows(con, "receptions"))


def test_poll_asks_from_previous_good_poll_and_records_failures(con, monkeypatch):
    asked = []

    def fake_get(path, params=None):
        asked.append(params)
        return json.dumps({"packets": [packet([obs(len(asked), ["ab12", "cd34"])])]}).encode(), 100

    monkeypatch.setattr(ec, "get", fake_get)
    ec.poll(con)
    assert "since" not in asked[0]
    first = ec.last_ok(con)
    con.execute("UPDATE polls SET t = ?", (ec._stamp(first - timedelta(minutes=8)),))
    ec.poll(con)
    assert ec._time(asked[1]["since"]) == first - timedelta(minutes=8, seconds=ec.OVERLAP_S)

    def broken(path, params=None):
        raise OSError("down")

    monkeypatch.setattr(ec, "get", broken)
    with pytest.raises(OSError):
        ec.poll(con)
    assert con.execute("SELECT count(*), sum(ok) FROM polls").fetchone() == (3, 2)
    assert "down" in con.execute("SELECT error FROM polls WHERE ok = 0").fetchone()[0]


def test_gaps_longer_than_the_window(con):
    t = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
    for minutes in (0, 8, 16, 46):
        con.execute("INSERT INTO polls (t, ok) VALUES (?, 1)", (ec._stamp(t + timedelta(minutes=minutes)),))
    con.execute("INSERT INTO polls (t, ok) VALUES (?, 0)", (ec._stamp(t + timedelta(minutes=24)),))
    assert ec.gaps(con) == [("2026-12-20T10:16:00Z", "2026-12-20T10:46:00Z", 20 * 60)]
