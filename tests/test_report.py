from mcplan import report


def test_render_escapes_script_terminators(tmp_path):
    out = tmp_path / "report.html"
    marker = "</script><script>alert('injected')</script>"
    report.render({"title": "test", "name": marker}, out)
    html = out.read_text()

    assert marker not in html
    assert "\\u003c/script\\u003e\\u003cscript\\u003e" in html


def test_antenna_gain_sensitivity_counts_both_ends_of_new_new_hop():
    from types import SimpleNamespace
    from mcplan.link import Station

    roles = ("backbone", "new", "new", "target")
    ch = [SimpleNamespace(role=r, station=Station(r, 46, 12, ant_dbi=2, loss_db=.5)) for r in roles]
    # floor is -10 dB, therefore equal directional SNRs are margin-10.
    hops = [SimpleNamespace(margin_db={"bull": m}, snr_ab_db={"bull": m - 10},
                            snr_ba_db={"bull": m - 10}) for m in (21.9, 18.1, 40.0)]
    scenarios = report._antenna_scenarios(ch, hops, current_gain=2.0)

    by_gain = {s["gain"]: s for s in scenarios}
    assert by_gain[2.0]["worst"] == 18.1
    assert by_gain[6.0]["worst"] == 25.9
    assert by_gain[6.0]["delta"] == 7.8


def test_uncertainty_scenarios_pessimistic_only_needs_the_link_to_close(monkeypatch):
    from types import SimpleNamespace

    ch = [SimpleNamespace(), SimpleNamespace()]
    nominal = [SimpleNamespace(margin_db={"bull": 12.0})]

    def fake_hop(a, b, spec):
        margin = worst_case if spec["position_mode"] == "worst" else 18.0
        return SimpleNamespace(margin_db={"bull": margin})

    monkeypatch.setattr(report, "_scenario_hop", fake_hop)
    # the pessimistic case only needs the link to close (>= 0 dB), not the nominal 10 dB margin
    worst_case = 5.0
    scenarios = {s["key"]: s for s in report._uncertainty_scenarios(ch, nominal, 10.0)}
    assert scenarios["pessimistic"]["pass"] is True
    assert scenarios["pessimistic"]["threshold"] == 0.0
    assert scenarios["nominal"]["pass"] is True and scenarios["nominal"]["threshold"] == 10.0
    assert scenarios["favorable"]["worst"] == 18.0
    worst_case = -0.5
    scenarios = {s["key"]: s for s in report._uncertainty_scenarios(ch, nominal, 10.0)}
    assert scenarios["pessimistic"]["pass"] is False


def test_landscape_widens_tall_bbox_only():
    from mcplan import report

    s, w, n, e = report._landscape((45.4, 11.7, 46.6, 12.4))
    assert (s, n) == (45.4, 46.6) and w < 11.7 and e > 12.4
    assert abs((w + e) / 2 - 12.05) < 1e-9
    wide = (46.0, 10.0, 46.2, 13.0)
    assert report._landscape(wide) == wide


def test_place_label_adds_coordinates_only_to_unnamed_sites():
    unnamed = {"name": "(senza nome) [mast]", "lat": 46.123456, "lon": 11.987654}
    named = {"name": "Pala di Cagnon [peak]", "lat": 46.1, "lon": 11.9}
    assert report.place_label(unnamed) == "(senza nome, 46.123, 11.988) [mast]"
    assert report.place_label(named) == "Pala di Cagnon [peak]"


def test_scenario_hop_keeps_the_clutter_radius_of_the_search(monkeypatch):
    """Scenarios must use the endpoint model of the search: a station's own clutter radius, or
    analyze's default when it has none, never the raw DSM of the declared point."""
    from types import SimpleNamespace
    from mcplan.link import Station

    calls = []

    def fake_analyze(a, b, radio, **kw):
        calls.append((a.clutter_r_m, b.clutter_r_m, kw))
        return SimpleNamespace(margin_db={"bull": 10.0})

    monkeypatch.setattr(report, "analyze", fake_analyze)
    existing = SimpleNamespace(station=Station("map repeater", 46, 12, clutter_r_m=60.0,
                                               position_uncertainty_m=60.0))
    new = SimpleNamespace(station=Station("new site", 46.1, 12.1, clutter_r_m=None,
                                          micrositing_radius_m=30.0))
    for spec in report.UNCERTAINTY_SCENARIOS.values():
        calls.clear()
        report._scenario_hop(new, existing, spec)
        assert calls
        assert all(ca is None and cb == 60.0 and "clutter_r_m" not in kw for ca, cb, kw in calls)


def test_woods_notice_for_clearings_but_not_for_masts(monkeypatch):
    from types import SimpleNamespace

    share = 0.4
    monkeypatch.setattr(report.candidates, "tree_share", lambda lat, lon, r_m: share)
    peak = SimpleNamespace(kind="dem_point", lat=46.1, lon=12.48)
    assert report._woods(peak) == {"pct": 40, "m": 100}
    assert report._woods(SimpleNamespace(kind="mast", lat=46.1, lon=12.48)) is None
    share = 0.17
    assert report._woods(peak) is None


def test_woods_notice_is_skipped_when_worldcover_is_unreachable(monkeypatch):
    from types import SimpleNamespace

    def offline(*a):
        raise OSError("no network")

    monkeypatch.setattr(report.candidates, "tree_share", offline)
    assert report._woods(SimpleNamespace(kind="peak", lat=46.1, lon=12.48)) is None


def test_tree_share_reads_the_window_of_the_site_tile(monkeypatch):
    from mcplan import candidates

    seen = []
    monkeypatch.setattr(candidates.landcover, "around",
                        lambda box, lat, lon, r: seen.append((box, r)) or (30, 0.4))
    assert candidates.tree_share(46.10125, 12.48016, 100) == 0.4
    assert seen == [(candidates._landcover_box((46.0, 12.25, 46.25, 12.5)), 100)]


# ---------- observed links the model excludes ----------
def _doubts_network(monkeypatch, margins):
    """A hub with one observed link per margin, and what the model says of each."""
    from types import SimpleNamespace
    from mcplan import doubts, observed, search

    hub = search.Node(key="aaaaaaaa", name="Hub", lat=45.0, lon=12.0, role="backbone", station=None, info={})
    rows = [{"a": {"public_key": "aaaaaaaa" * 8, "adv_lat": 45.0, "adv_lon": 12.0},
             "b": {"public_key": f"bbbbbb{i:02d}" * 8, "adv_name": f"N{i}", "adv_lat": 45.1, "adv_lon": 12.0 + i / 10},
             "km": 10.0} for i in range(len(margins))]
    monkeypatch.setattr(observed, "edges", lambda: (rows, {}))
    monkeypatch.setattr(search, "_station", lambda *a, **k: None)
    model = {f"bbbbbb{i:02d}": m for i, m in enumerate(margins)}
    monkeypatch.setattr(search, "_analyze_pair", lambda p: (p[0].key, p[1].key, SimpleNamespace(
        margin=model.get(p[0].key, model.get(p[1].key)))))
    seen = {frozenset(("aaaaaaaa", k)) for k in model}
    return doubts, hub, seen, search


def test_a_repeater_whose_observed_links_are_impossible_is_likely_misplaced(monkeypatch):
    doubts, hub, seen, _ = _doubts_network(monkeypatch, [-20, -5, -3, -1, 12])
    margins, wrong = doubts.check([hub], seen, {})
    assert wrong == {"aaaaaaaa": {"bad": 4, "of": 5}} and margins[frozenset(("aaaaaaaa", "bbbbbb00"))] == -20
    seen.discard(frozenset(("aaaaaaaa", "bbbbbb00")))           # too few links left to say so
    assert doubts.check([hub], seen, {})[1] == {}
    doubts, hub, seen, _ = _doubts_network(monkeypatch, [-20, -5, -3, 11, 12])
    assert doubts.check([hub], seen, {})[1] == {}


def test_observed_links_of_a_path_get_the_model_margin(monkeypatch):
    doubts, hub, seen, search = _doubts_network(monkeypatch, [-7.04])
    n = search.Node(key="bbbbbb00", name="N0", lat=45.1, lon=12.0, role="backbone", station=None,
                    info={"reach": {"how": "observed", "via": "aaaaaaaa"}})
    by_key = {x.key: x for x in (hub, n)}
    assert doubts.annotate([[n]], by_key, seen, {}) == {}
    assert n.info["reach"]["model"] == -7.0 and n.info["reach"]["modelVerdict"] == "no"
    n.info["reach"] = {"how": "predicted", "via": "aaaaaaaa"}      # only observed links are checked
    doubts.annotate([[n]], by_key, seen, {})
    assert "model" not in n.info["reach"]


def test_a_failed_check_of_the_observed_links_keeps_the_report(monkeypatch):
    doubts, hub, seen, _ = _doubts_network(monkeypatch, [5])
    from mcplan import observed

    def broken():
        raise OSError("db")

    monkeypatch.setattr(observed, "edges", broken)
    log = []
    assert doubts.annotate([[hub]], {hub.key: hub}, seen, {}, log.append) == {} and "OSError" in log[0]


def test_full_path_starts_from_the_departure():
    sites = {"source": {}, "relay": {"reach": {"via": "source"}}, "hook": {"reach": {"via": "relay"}},
             "new": {}, "target": {}}
    assert report.full_path(["hook", "new", "target"], sites) == ["source", "relay", "hook", "new", "target"]
    assert report.full_path(["source", "new", "target"], sites) == ["source", "new", "target"]
    # a repeater of the verified network, and a loop in the data: neither goes on
    assert report.full_path(["h", "target"], {"h": {"reach": None}}) == ["h", "target"]
    loop = {"a": {"reach": {"via": "b"}}, "b": {"reach": {"via": "a"}}}
    assert report.full_path(["a", "target"], loop) == ["b", "a", "target"]
