import sqlite3

import pytest

from mcplan import negatives


def _rep(key, name, lat, lon):
    return {"public_key": key, "adv_name": name, "adv_lat": lat, "adv_lon": lon}


REPS = [
    _rep("aaaa" + "0" * 60, "A", 46.00, 12.00),
    _rep("bbbb" + "0" * 60, "B", 46.10, 12.00),
    _rep("cccc" + "0" * 60, "C", 46.20, 12.00),
    _rep("dd01" + "0" * 60, "D1", 46.30, 12.00),
    _rep("dd02" + "0" * 60, "D2", 46.30, 12.10),
    _rep("eeee" + "1" * 60, "E1", 45.90, 12.00),   # E1/E2 collide on the 2-byte hash "eeee"
    _rep("eeee" + "2" * 60, "E2", 45.95, 12.00),
]


def _db(tmp_path, rows):
    db = tmp_path / "bot.db"
    con = sqlite3.connect(db)
    con.execute("create table observed_paths (public_key text, path_hex text, bytes_per_hop int, "
                "observation_count int, first_seen text, last_seen text, packet_type text)")
    con.executemany("insert into observed_paths values (?,?,?,?,?,?, 'advert')", rows)
    con.commit()
    con.close()
    return db


def test_observations_resolve_hops_origin_and_ambiguity(tmp_path):
    db = _db(tmp_path, [
        # origin C (full key) -> bbbb -> aaaa : edges C-B (origin) and B-A
        (REPS[2]["public_key"], "bbbbaaaa", 2, 3, "2026-11-23T10:00:00", "2026-11-25T10:00:00"),
        # ambiguous eeee breaks adjacency between A and B; 1-byte rows are ignored
        (None, "aaaaeeeebbbb", 2, 1, "2026-11-24T10:00:00", "2026-11-24T10:00:00"),
        (None, "aabb", 1, 1, "2026-11-24T10:00:00", "2026-11-24T10:00:00"),
    ])
    obs = negatives.observations(REPS, db)
    key = lambda x, y: tuple(sorted((REPS[x]["public_key"], REPS[y]["public_key"])))
    assert set(obs.edges) == {key(2, 1), key(1, 0)}
    assert obs.edges[key(2, 1)]["origin"] is True
    assert obs.edges[key(1, 0)]["obs"] == 3
    assert obs.skipped["unresolved_hop"] == 1
    a = obs.nodes[REPS[0]["public_key"]]
    assert a.rows == 2 and a.days == {"2026-11-23", "2026-11-25", "2026-11-24"}
    assert obs.span == ("2026-11-23T10:00:00", "2026-11-25T10:00:00")


def test_three_byte_hops_and_node_counted_once_per_path(tmp_path):
    db = _db(tmp_path, [(None, "aaaa00bbbb00aaaa00", 3, 1, "2026-11-23T10:00:00", None)])
    obs = negatives.observations(REPS, db)
    assert obs.nodes[REPS[0]["public_key"]].rows == 1
    assert len(obs.edges) == 1


def test_auc_handles_separation_ties_and_empty_sets():
    assert negatives.auc([3, 4], [1, 2]) == 1.0
    assert negatives.auc([1, 2], [3, 4]) == 0.0
    assert negatives.auc([1, 1], [1, 1]) == 0.5
    assert negatives.auc([2, 1], [1]) == 0.75
    assert negatives.auc([], [1]) != negatives.auc([], [1])   # nan


def test_candidate_pairs_require_activity_and_distance():
    act = lambda i, rows, days: negatives.NodeActivity(REPS[i], rows, {f"2026-11-{d:02d}" for d in days})
    obs = negatives.Observations(
        nodes={REPS[i]["public_key"]: a for i, a in
               ((0, act(0, 10, range(1, 5))), (1, act(1, 10, range(1, 5))),
                (2, act(2, 2, range(1, 5))), (4, act(4, 10, range(1, 5))))},
        edges={tuple(sorted((REPS[0]["public_key"], REPS[1]["public_key"]))): {"obs": 1}},
        skipped={}, span=("", ""))
    good, pairs = negatives.candidate_pairs(obs, max_km=20, min_rows=5, min_days=3)
    assert {g.node["adv_name"] for g in good} == {"A", "B", "D2"}
    names = {(p["a"].node["adv_name"], p["b"].node["adv_name"]): p["edge"] for p in pairs}
    assert names == {("A", "B"): {"obs": 1}}       # D2 is ~34 km away, C too few paths


def test_summarize_counts_observed_fraction_and_bounds():
    pairs = [{"margin": m, "los": "clear", "edge": {"obs": 1} if seen else None}
             for m, seen in ((25, True), (15, False), (5, True), (-5, True), (-20, False))]
    s = negatives.summarize(pairs)
    assert s["table"][("verdict", "reliable")] == [1, 2]
    assert s["table"][("margin", "< 0")] == [1, 2]
    assert ("margin", ">= 30") not in s["table"]
    assert s["fn_strong"] == 1
    assert s["fp_upper"] == pytest.approx(0.5)
    assert s["n_pos"] == 3 and s["n_neg"] == 2


def test_bin_labels_cover_all_margins():
    assert [negatives.bin_label(m) for m in (-50, 0, 12, 25, 99)] == [
        "< 0", "0..10", "10..20", "20..30", ">= 30"]


def _moved(monkeypatch, tmp_path, at="2026-12-25T12:00:00+01:00"):
    from mcplan import observed

    path = tmp_path / "moved.toml"
    path.write_text(f'[[moved]]\nkey = "BBBB0000"\nat = {at}\n')
    monkeypatch.setattr(observed, "MOVED", path)


def test_advert_paths_before_a_move_do_not_count_for_the_moved_repeater(monkeypatch, tmp_path):
    _moved(monkeypatch, tmp_path)
    db = _db(tmp_path, [
        # A - B - C before the move (bot time, Europe/Rome): B is a gap, A and C still count
        (None, "aaaabbbbcccc", 2, 5, "2026-12-20T10:00:00", "2026-12-25T11:59:00"),
        # same row seen again after the move: only the day after it counts for B
        (None, "aaaabbbb", 2, 2, "2026-12-20T10:00:00", "2026-12-26T09:00:00"),
    ])
    obs = negatives.observations(REPS, db)
    a, b, c = (REPS[i]["public_key"] for i in range(3))
    assert set(obs.edges) == {(a, b)} and obs.edges[a, b]["obs"] == 2
    assert obs.nodes[b].rows == 1 and obs.nodes[b].days == {"2026-12-26"}
    assert obs.nodes[a].rows == 2 and obs.nodes[c].rows == 1
    assert obs.skipped["moved"] == 1


def test_links_before_a_move_are_not_observed(monkeypatch, tmp_path):
    from mcplan import observed

    _moved(monkeypatch, tmp_path)
    monkeypatch.setattr(observed.nodes_mod, "repeaters", lambda *a, **kw: REPS)
    db = tmp_path / "links.db"
    con = sqlite3.connect(db)
    con.execute("create table mesh_connections (from_prefix, to_prefix, observation_count, first_seen, last_seen)")
    con.executemany("insert into mesh_connections values (?,?,3,'2026-12-20T10:00:00',?)", [
        ("aaaa", "bbbb", "2026-12-25T11:59:00"),    # before the move
        ("bbbb", "cccc", "2026-12-25T12:01:00"),    # seen again after it
        ("aaaa", "cccc", "2026-12-20T10:00:00"),    # not about the moved repeater
    ])
    con.commit()
    con.close()
    links, skipped = observed.edges(db)
    assert {(e["a"]["adv_name"], e["b"]["adv_name"]) for e in links} == {("B", "C"), ("A", "C")}
    assert skipped["moved"] == 1


def test_a_move_needs_a_time_zone(monkeypatch, tmp_path):
    from mcplan import observed

    _moved(monkeypatch, tmp_path, at="2026-12-25T12:00:00")
    with pytest.raises(ValueError, match="UTC offset"):
        observed.moved_repeaters()


def test_the_versioned_list_of_moved_repeaters_is_readable():
    from mcplan import observed

    assert observed.MOVED.exists() and observed.moved_repeaters()
