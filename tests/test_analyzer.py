from datetime import datetime, timedelta, timezone

from mcplan import analyzer

NOW = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)


def _node(key, last, role="repeater", lat=40.0, lon=16.0, **kw):
    return dict(public_key=key * 8, role=role, lat=lat, lon=lon, last_heard=last, name=key, **kw)


def test_record_collects_distinct_days_and_keeps_latest_fields():
    h = {"fetched": None, "nodes": {}}
    analyzer.record(h, [_node("aaaa", "2026-12-08T09:00:00Z", advert_count=10),
                        _node("bbbb", "2026-12-08T09:00:00Z", role="companion")])
    analyzer.record(h, [_node("aaaa", "2026-12-08T20:00:00Z", advert_count=12)])        # same day
    analyzer.record(h, [_node("aaaa", "2026-12-10T07:00:00Z", advert_count=15)], NOW)
    e = h["nodes"]["aaaa" * 8]
    assert e["days"] == ["2026-12-08", "2026-12-10"]
    assert e["advert_count"] == 15 and e["last_heard"] == "2026-12-10T07:00:00Z"
    assert "bbbb" * 8 not in h["nodes"]                       # companions are not kept
    assert h["fetched"].startswith("2026-12-10T12:00")


def test_record_never_moves_last_heard_back_and_drops_old_days():
    h = {"nodes": {}}
    analyzer.record(h, [_node("aaaa", "2026-11-20T09:00:00Z"), _node("cccc", "2026-11-20T09:00:00Z")])
    analyzer.record(h, [_node("aaaa", "2026-12-10T09:00:00Z")])
    analyzer.record(h, [_node("aaaa", "2026-12-09T09:00:00Z")])               # an older snapshot
    assert h["nodes"]["aaaa" * 8]["last_heard"] == "2026-12-10T09:00:00Z"
    assert h["nodes"]["aaaa" * 8]["days"] == ["2026-12-09", "2026-12-10"]    # 2026-11-20 is past KEEP_DAYS
    assert "cccc" * 8 not in h["nodes"]


def test_activity_counts_days_in_the_window_and_needs_a_position():
    h = {"nodes": {"aaaa" * 8: {"days": ["2026-12-01", "2026-12-04", "2026-12-07", "2026-12-09"],
                                "last_heard": "2026-12-09T10:00:00Z", "lat": 40.0, "lon": 16.0},
                   "bbbb" * 8: {"days": ["2026-12-09"], "last_heard": "2026-12-09T10:00:00Z",
                                "lat": 0, "lon": 0},
                   "cccc" * 8: {"days": ["2026-12-01"], "last_heard": "2026-12-01T10:00:00Z",
                                "lat": 40.0, "lon": 16.0}}}
    act = analyzer.activity(h, NOW)
    assert set(act) == {"aaaaaaaa"}                    # no position / silent for more than 7 days
    assert act["aaaaaaaa"]["days"] == 3                # 2026-12-01 is outside the 7-day window


def test_refresh_fetches_once_a_day_and_survives_errors(monkeypatch, tmp_path):
    path = tmp_path / "h.json"
    calls = []

    def fetch():
        calls.append(1)
        return [_node("aaaa", (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat())]

    monkeypatch.setattr(analyzer, "fetch_nodes", fetch)
    h = analyzer.refresh(path=path)
    assert len(calls) == 1 and "aaaa" * 8 in h["nodes"] and path.exists()
    analyzer.refresh(path=path)                       # fresh: no second download
    assert len(calls) == 1

    def broken():
        raise OSError("down")

    monkeypatch.setattr(analyzer, "fetch_nodes", broken)
    logs = []
    h = analyzer.refresh(max_age_h=0, path=path, log=logs.append)
    assert "aaaa" * 8 in h["nodes"] and "non raggiungibile" in logs[0]


def test_refresh_returns_the_new_data_when_the_history_cannot_be_saved(monkeypatch, tmp_path):
    """A read-only cache used to discard the whole analyzer evidence."""
    recent = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    monkeypatch.setattr(analyzer, "fetch_nodes", lambda: [_node("aaaa", recent)])

    def read_only(history, path=None):
        raise OSError("read-only file system")

    monkeypatch.setattr(analyzer, "save", read_only)
    logs = []
    h = analyzer.refresh(path=tmp_path / "h.json", log=logs.append)
    assert "aaaa" * 8 in h["nodes"]
    assert len(logs) == 1 and "read-only" in logs[0]


def test_missing_analyzer_data_is_reported(monkeypatch):
    from mcplan import search

    problems = []                                     # offline and with no history (see conftest)
    assert search.analyzer_activity(None, problems) == {}
    assert [t for t, _ in problems] == [search.ANALYZER_NO_ACTIVITY]

    recent = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    monkeypatch.setattr(analyzer, "fetch_nodes", lambda: [_node("aaaa", recent)])
    problems = []
    assert set(search.analyzer_activity(None, problems)) == {"aaaaaaaa"} and problems == []


def test_forced_refresh_fails_when_nothing_new_is_saved(monkeypatch, tmp_path):
    """The daily job in the cloud: an error must mark the execution as failed, so that it is repeated."""
    path = tmp_path / "history.json"
    monkeypatch.setattr(analyzer, "HISTORY", path)
    monkeypatch.setattr(analyzer, "fetch_nodes", lambda: [])
    assert analyzer.main(["--force"]) == 0 and path.exists()
    assert [p.name for p in tmp_path.iterdir()] == ["history.json"]         # no temporary file left

    def down():
        raise OSError("unreachable")
    monkeypatch.setattr(analyzer, "fetch_nodes", down)
    assert analyzer.main(["--force"]) == 1
    assert analyzer.main([]) == 0           # recent enough: nothing to do
