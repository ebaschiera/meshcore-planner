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


def test_uncertainty_scenarios_mark_pessimistic_failure(monkeypatch):
    from types import SimpleNamespace

    ch = [SimpleNamespace(), SimpleNamespace()]
    nominal = [SimpleNamespace(margin_db={"bull": 12.0})]

    def fake_hop(a, b, spec):
        margin = 5.0 if spec["position_mode"] == "worst" else 18.0
        return SimpleNamespace(margin_db={"bull": margin})

    monkeypatch.setattr(report, "_scenario_hop", fake_hop)
    scenarios = {s["key"]: s for s in report._uncertainty_scenarios(ch, nominal, 10.0)}
    assert scenarios["pessimistic"]["pass"] is False
    assert scenarios["nominal"]["pass"] is True
    assert scenarios["favorable"]["worst"] == 18.0
