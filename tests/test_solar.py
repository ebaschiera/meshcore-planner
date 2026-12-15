import numpy as np

from mcplan import solar


def _fake(monkeypatch, temp_c):
    # 2016-2023 hourly keys, constant 200 W/kWp from 10 to 14 UTC
    import datetime as dt
    t0 = dt.datetime(2016, 1, 1)
    n = 24 * (365 * 8 + 2)
    keys = np.array([(t0 + dt.timedelta(hours=i)).strftime("%Y%m%d%H") for i in range(n)])
    hours = np.array([int(k[8:]) for k in keys])
    p = np.where((hours >= 10) & (hours <= 14), 200.0, 0.0)
    monkeypatch.setattr(solar, "pvgis_hourly", lambda *a, **k: (keys, p, p * 2, {}))
    monkeypatch.setattr(solar, "openmeteo_temp", lambda *a, **k: (keys, np.full(n, temp_c)))


def test_warm_site_never_empty(monkeypatch):
    _fake(monkeypatch, 10.0)
    r = solar.simulate("x", 46, 12, solar.SolarSystem(), elev=1000)
    assert sum(r.downtime_h_by_month) == 0 and max(r.blocked_frac_by_month) == 0


def test_frozen_site_blocks_charging(monkeypatch):
    _fake(monkeypatch, -10.0)
    r = solar.simulate("x", 46, 12, solar.SolarSystem(), elev=1000)
    assert min(r.blocked_frac_by_month) == 1.0 and sum(r.downtime_h_by_month) > 1000
    r2 = solar.simulate("x", 46, 12, solar.SolarSystem(charge_min_c=-20), elev=1000)
    assert sum(r2.downtime_h_by_month) == 0


def test_shared_series_gives_the_same_result(monkeypatch):
    import dataclasses
    import pytest
    _fake(monkeypatch, 2.0)
    base = solar.SolarSystem()
    series = solar.site_series(46, 12, base, elev=1000)
    for k in ("A", "C"):        # the default box, and a battery that charges in the cold
        sysp = solar.SolarSystem(**next(v for name, v in solar.VARIANTS.items() if name.startswith(k)))
        assert solar.simulate("x", 46, 12, sysp, series=series) == solar.simulate("x", 46, 12, sysp, elev=1000)
    with pytest.raises(ValueError):
        solar.simulate("x", 46, 12, dataclasses.replace(base, tilt_deg=90.0), series=series)
