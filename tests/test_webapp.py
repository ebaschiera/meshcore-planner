from mcplan.webapp import JobParams, make_cfg

from starlette.requests import Request

REQUEST = Request({"type": "http", "method": "POST", "headers": [], "client": ("127.0.0.1", 1)})


def test_make_cfg_bbox_and_sector():
    cfg = make_cfg(JobParams(name="Thule", lat=46.44574, lon=12.0612, sector_from=180, sector_to=360,
                             target_ant_preset="custom", repeater_ant_preset="custom",
                             target_ant_dbi=4, target_loss_db=1.2,
                             target_beamwidth_deg=60, target_tilt_deg=3,
                             repeater_ant_dbi=6, repeater_loss_db=0.8,
                             repeater_beamwidth_deg=35, min_link_margin_db=12,
                             target_position_uncertainty_m=25, repeater_micrositing_radius_m=45))
    s, w, n, e = cfg["gap"]["bbox"]
    assert s < 46.44574 < n and w < 12.0612 < e
    assert all(round(v / 0.05, 6) == round(v / 0.05) for v in cfg["gap"]["bbox"])   # snapped -> cache hits
    assert cfg["target"]["sector_deg"] == [180, 360]
    assert cfg["target"]["hardware"] == "target"
    assert cfg["gap"]["auto"] == {"pad_km": 30, "start_km": 15}
    assert cfg["hardware"]["target"]["ant_dbi"] == 4
    assert cfg["hardware"]["target"]["loss_db"] == 1.2
    assert cfg["hardware"]["p1pro"]["ant_dbi"] == 6
    assert cfg["hardware"]["p1pro"]["loss_db"] == 0.8
    assert cfg["hardware"]["target"]["ant_beamwidth_deg"] == 60
    assert cfg["hardware"]["target"]["ant_tilt_deg"] == 3
    assert cfg["hardware"]["p1pro"]["ant_beamwidth_deg"] == 35
    assert cfg["target"]["position_uncertainty_m"] == 25
    assert cfg["hardware"]["p1pro"]["micrositing_radius_m"] == 45
    assert cfg["constraints"]["min_margin_db"] == 12
    assert cfg["freshness"] == {"active_days": 14, "dormant_days": 180,
                                "future_tolerance_days": 2}
    assert cfg["discreet"]["enabled"] is False


def test_full_circle_and_discreet():
    cfg = make_cfg(JobParams(lat=46.0, lon=12.0, sector_from=0, sector_to=360, discreet=True))
    assert cfg["target"]["sector_deg"] == [0, 360]
    assert cfg["discreet"]["enabled"] is True


def test_stock_antenna_preset_uses_manufacturer_gain():
    cfg = make_cfg(JobParams(lat=46.0, lon=12.0, repeater_ant_preset="p1pro_stock",
                             repeater_ant_dbi=9, repeater_loss_db=4))
    hw = cfg["hardware"]["p1pro"]
    assert hw["ant_dbi"] == 2 and hw["loss_db"] == 0.5
    assert hw["ant_source_type"] == "manufacturer_nominal"


def test_custom_relative_freshness_windows():
    cfg = make_cfg(JobParams(lat=46.0, lon=12.0, active_days=10, dormant_days=90))
    assert cfg["freshness"]["active_days"] == 10
    assert cfg["freshness"]["dormant_days"] == 90


def test_invalid_freshness_window_is_rejected():
    import pytest

    with pytest.raises(ValueError, match="active_days"):
        JobParams(lat=46.0, lon=12.0, active_days=30, dormant_days=20)


def test_explicit_source_survives_job_parameter_roundtrip():
    p = JobParams(lat=46.0, lon=12.0, radius_km=10, source={
        "name": "Partenza", "lat": 45.8, "lon": 11.8, "h_agl": 5, "ant_dbi": 4,
    })
    saved = JobParams.model_validate_json(p.model_dump_json())
    cfg = make_cfg(saved)
    assert "backbone" not in cfg
    assert cfg["source"] == {"name": "Partenza", "lat": 45.8, "lon": 11.8,
                             "h_agl": 5, "hardware": "source", "companion": True}
    assert cfg["hardware"]["source"]["ant_dbi"] == 4
    assert cfg["hardware"]["source"]["clutter_r_m"] == 0.0
    south, west, north, east = cfg["gap"]["bbox"]
    assert south <= 45.8 < 46.0 < north and west <= 11.8 < 12.0 < east
    # the existing network is read around both ends, beyond the area for new sites
    ns, nw, nn, ne = cfg["network"]["bbox"]
    assert ns <= south and nw <= west and nn >= north and ne >= east
    assert ns <= 45.8 - 0.3 and nw <= 11.8 - 0.4


def test_points_default_to_low_companions_and_repeaters_by_key():
    p = JobParams(lat=46.0, lon=12.0, source={"name": "Monte", "lat": 45.8, "lon": 11.8,
                                               "repeater": "abcdef12"})
    assert p.h_agl == 1.5 and p.target_ant_preset == "custom"
    cfg = make_cfg(p)
    assert cfg["source"] == {"repeater": "abcdef12", "name": "Monte"}
    assert "source" not in cfg["hardware"]
    assert cfg["target"]["companion"] is True and cfg["target"]["clutter_r_m"] == 0.0
    cfg = make_cfg(JobParams(lat=46.0, lon=12.0, target_companion=False, target_repeater="0011aabb"))
    assert cfg["target"] == {"repeater": "0011aabb", "name": "Arrivo", "sector_deg": [0, 360]}
    cfg = make_cfg(JobParams(lat=46.0, lon=12.0, target_companion=False))
    assert cfg["target"]["companion"] is False and cfg["target"]["clutter_r_m"] == 15.0

    import pytest
    with pytest.raises(ValueError):
        JobParams(lat=46.0, lon=12.0, target_repeater="not-a-key")


def test_job_rejects_coincident_endpoints():
    import pytest

    with pytest.raises(ValueError, match="coordinate diverse"):
        JobParams(lat=46.0, lon=12.0, source={"lat": 46.0, "lon": 12.0})
    # 2026-12-07: the departure's coordinates typed in the arrival's fields, 75 m apart
    with pytest.raises(ValueError, match="a 75 m"):
        JobParams(lat=45.4893, lon=12.1175, source={"lat": 45.48878, "lon": 12.11689})
    JobParams(lat=46.02, lon=12.0, source={"lat": 46.0, "lon": 12.0})       # 2.2 km: fine


def test_rf_options_reach_the_scenario():
    cfg = make_cfg(JobParams(lat=46.0, lon=12.0))
    assert cfg["rf"] == {"exclude": False} and cfg["hardware"]["p1pro"]["rx_filter"] is False
    cfg = make_cfg(JobParams(lat=46.0, lon=12.0, rf_exclude=True, rx_filter=True))
    assert cfg["rf"] == {"exclude": True} and cfg["hardware"]["p1pro"]["rx_filter"] is True


def test_discreet_preference_is_on_by_default():
    cfg = make_cfg(JobParams(lat=46.0, lon=12.0))
    assert cfg["discreet"]["prefer"] is True and cfg["discreet"]["enabled"] is False
    cfg = make_cfg(JobParams(lat=46.0, lon=12.0, prefer_discreet=False))
    assert cfg["discreet"]["prefer"] is False


def test_page_and_reports_show_the_engine_version(tmp_path):
    from mcplan import ENGINE_VERSION, report, webapp

    page = webapp.index(REQUEST)
    assert "__ENGINE__" not in page and f'const ENGINE = "{ENGINE_VERSION}"' in page
    out = report.render({"title": "t", "engine": ENGINE_VERSION}, tmp_path / "r.html")
    assert f'"engine":"{ENGINE_VERSION}"' in out.read_text()


def test_job_list_keeps_the_departure_name(tmp_path, monkeypatch):
    import json

    from mcplan import jobs, webapp
    from mcplan.auth import LOCAL

    monkeypatch.setattr(jobs, "JOBS", tmp_path)
    monkeypatch.setattr(webapp.launcher, "start", lambda jid: None)
    jid = webapp.create_job(REQUEST, JobParams(name="Arrivo", lat=46.0, lon=12.0, source={
        "name": "Casa", "lat": 45.8, "lon": 11.8}), LOCAL)["id"]
    assert webapp.job(jid, LOCAL)["source"] == "Casa"
    # jobs saved before the departure was stored: recovered from params.json
    st = tmp_path / jid / "state.json"
    old = json.loads(st.read_text())
    del old["source"]
    st.write_text(json.dumps(old))
    assert [j["source"] for j in webapp.list_jobs(LOCAL)] == ["Casa"]
    jid = webapp.create_job(REQUEST, JobParams(name="Solo", lat=46.0, lon=12.0), LOCAL)["id"]
    assert webapp.job(jid, LOCAL)["source"] is None


def test_verified_network_has_no_regional_list_and_europe_is_accepted():
    import pytest

    cfg = make_cfg(JobParams(name="Fjell", lat=61.5, lon=8.5))
    assert cfg["backbone"]["proven"] == [] and cfg["backbone"]["auto"] == {"pad_deg": 0.3, "max_km": 300.0}
    assert "bbox" not in cfg["backbone"]
    assert cfg["title"] == "Rete verificata → Fjell"
    with pytest.raises(ValueError):
        JobParams(lat=80.0, lon=12.0)


def test_departure_and_arrival_farther_than_the_limit_are_refused():
    import pytest

    src = {"name": "A", "lat": 46.0, "lon": 12.0}
    JobParams(lat=48.65, lon=12.0, source=src)                   # 295 km: accepted
    with pytest.raises(ValueError, match="al massimo 300 km"):
        JobParams(lat=48.8, lon=12.0, source=src)                # 311 km


def test_new_nodes_are_an_adaptive_budget():
    cfg = make_cfg(JobParams(name="X", lat=46.0, lon=12.0))
    assert cfg["constraints"]["max_new_nodes"] == 6 and cfg["search"] == {"extra_new": 1}
    # an explicit ceiling from an older client is still honoured
    assert make_cfg(JobParams(name="X", lat=46.0, lon=12.0, max_new_nodes=2))["constraints"]["max_new_nodes"] == 2


def test_new_repeater_height_is_a_parameter():
    cfg = make_cfg(JobParams(lat=46.0, lon=12.0, h_agl=3))
    assert cfg["hardware"]["p1pro"]["h_agl"] == 1.5 and cfg["hardware"]["target"]["h_agl"] == 3
    cfg = make_cfg(JobParams(lat=46.0, lon=12.0, repeater_h_agl=2.5))
    assert cfg["hardware"]["p1pro"]["h_agl"] == 2.5
    assert cfg["hardware"]["existing"]["h_agl"] == 3.0      # the repeaters of the map do not move


def test_repeater_index_matches_the_map_and_follows_the_file(tmp_path, monkeypatch):
    import json
    import os

    from mcplan import nodes

    now = "2026-12-13T10:00:00Z"
    rep = {"type": 2, "adv_lat": 46.0, "adv_lon": 12.0, "updated_date": now, "last_advert": now, "params": {"freq": 869.6}, "link": "x"}
    data = [{**rep, "public_key": "aa", "adv_name": "R1"}, {**rep, "public_key": "bb", "adv_name": "C", "type": 1},
            {**rep, "public_key": "cc", "adv_name": "no position", "adv_lat": None},
            {**rep, "public_key": "dd", "adv_name": "R2", "adv_lon": 12.5}]
    monkeypatch.setattr(nodes, "CACHE", tmp_path / "nodes.json")
    monkeypatch.setattr(nodes, "_index", None)
    nodes.CACHE.write_text(json.dumps(data))
    box = (45, 11, 47, 13)
    full, light = nodes.repeaters(box), nodes.repeaters(box, nodes=nodes.repeater_index())
    assert [n["adv_name"] for n in light] == ["R1", "R2"]
    assert [{k: n[k] for k in light[0]} for n in full] == light
    assert nodes.repeater_index() is nodes.repeater_index()      # read once
    nodes.CACHE.write_text(json.dumps(data[:1]))
    os.utime(nodes.CACHE, (os.stat(nodes.CACHE).st_mtime - 60,) * 2)
    assert len(nodes.repeater_index()) == 1                      # a new file is noticed


def test_ready_areas_do_not_ask_for_a_place(monkeypatch):
    import math
    from mcplan import tilestore, webapp
    calls = []
    monkeypatch.setattr(webapp, "_ready", (-math.inf, {}))
    monkeypatch.setattr(tilestore, "ready_tiles", lambda: calls.append(1) or {"mountain_hiking": ["46.25_12.00"]})
    first = webapp.ready()
    assert first["tile"] == 0.25 and first["tiles"] == {"mountain_hiking": ["46.25_12.00"]}
    assert webapp.ready() == first and len(calls) == 1      # listed once a minute, not at every page


def test_the_web_app_does_not_load_the_geographic_libraries():
    """They took 15 s on a cloud server just started: the calculation needs them, the page does not."""
    import subprocess
    import sys
    code = ("import sys, mcplan.webapp as w; w.ready(); "
            "print([m for m in ('shapely', 'scipy', 'rasterio') if m in sys.modules])")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]"
