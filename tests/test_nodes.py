from datetime import datetime, timezone

import pytest

from mcplan import nodes


NOW = datetime(2026, 11, 24, tzinfo=timezone.utc)


def test_freshness_uses_relative_configurable_windows():
    window = {"active_days": 7, "dormant_days": 30, "future_tolerance_days": 1}
    assert nodes.freshness("2026-11-20T00:00:00Z", NOW, window) == "active"
    assert nodes.freshness("2026-11-10T00:00:00Z", NOW, window) == "dormant"
    assert nodes.freshness("2026-10-01T00:00:00Z", NOW, window) == "dead"
    assert nodes.freshness("2026-11-26T00:00:00Z", NOW, window) == "unknown"


def test_freshness_handles_bad_old_and_naive_timestamps():
    assert nodes.freshness("not-a-date", NOW) == "unknown"
    assert nodes.freshness("1970-01-01T00:00:00Z", NOW) == "dead"
    assert nodes.freshness("2026-11-23T00:00:00", NOW) == "active"


def test_freshness_window_rejects_invalid_ranges():
    with pytest.raises(ValueError, match="cannot exceed"):
        nodes.FreshnessWindow.from_mapping({"active_days": 31, "dormant_days": 30})


def test_repeaters_filters_by_class_not_calendar_cutoff(monkeypatch):
    raw = [
        {"type": 2, "adv_lat": 46.0, "adv_lon": 12.0, "last_advert": "2026-11-23T00:00:00Z"},
        {"type": 2, "adv_lat": 46.1, "adv_lon": 12.1, "last_advert": "2026-09-01T00:00:00Z"},
        {"type": 2, "adv_lat": 46.2, "adv_lon": 12.2, "last_advert": "2020-01-01T00:00:00Z"},
    ]
    monkeypatch.setattr(nodes, "repeater_index", lambda: raw)
    got = nodes.repeaters((45, 11, 47, 13), now=NOW,
                          include_freshness={"active", "dormant"})
    assert [n["freshness"] for n in got] == ["active", "dormant"]


def test_last_heard_prefers_map_reception_over_node_clock():
    stuck = {"last_advert": "2024-05-15T08:57:57.000Z", "updated_date": "2026-11-20T19:58:37.000Z"}
    assert nodes.last_heard(stuck) == "2026-11-20T19:58:37.000Z"
    assert nodes.last_heard({"last_advert": "2026-11-20T00:00:00Z", "updated_date": "garbage"}) \
        == "2026-11-20T00:00:00Z"
    assert nodes.last_heard({"last_advert": "2026-11-20T00:00:00Z"}) == "2026-11-20T00:00:00Z"
    assert nodes.last_heard({}) == ""


def test_repeaters_classify_stuck_rtc_by_map_reception(monkeypatch):
    raw = [
        {"type": 2, "adv_lat": 46.0, "adv_lon": 12.0, "last_advert": "2024-05-15T00:00:00Z",
         "updated_date": "2026-11-22T00:00:00Z"},
        {"type": 2, "adv_lat": 46.1, "adv_lon": 12.1, "last_advert": "1970-01-01T00:00:00Z",
         "updated_date": "2026-09-01T00:00:00Z"},
        {"type": 2, "adv_lat": 46.2, "adv_lon": 12.2, "last_advert": "2026-11-23T00:00:00Z",
         "updated_date": "2025-01-01T00:00:00Z"},
    ]
    monkeypatch.setattr(nodes, "repeater_index", lambda: raw)
    got = nodes.repeaters((45, 11, 47, 13), now=NOW)
    assert [n["freshness"] for n in got] == ["active", "dormant", "dead"]
    assert got[0]["last_heard"] == "2026-11-22T00:00:00Z"


def test_prefix_index_matches_by_prefix():
    reps = [{"public_key": k} for k in ("AB12ff", "ab12cd", "ab34", "cd56", "ab1")]
    lookup = nodes.PrefixIndex(reps)
    for p in ("ab12", "AB12", "ab", "ab12ff", "ab12ffee", "ef", "", "c"):
        assert lookup(p) == nodes.by_prefix(reps, p)
    assert lookup("ab12") is not lookup("ab12")       # callers may change the list they get
