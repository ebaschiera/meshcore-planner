"""Phase 3: winter solar viability of a repeater site, hour by hour.

Data:
- PVGIS seriescalc (SARAH3 + DEM horizon): hourly PV output for the panel orientation (1 kWp, rescaled).
- Open-Meteo archive (ERA5 downscaled to the site elevation): hourly air temperature. PVGIS T2m comes
  from a ~30 km grid and is several degrees too warm on peaks.

Battery model (Li-ion 18650, as SenseCAP P1-Pro):
- charging only when T_batt in [charge_min_c, charge_max_c]  (P1-Pro: 0..50 °C)
- T_batt = air temperature + sun heating of the box (k_sun * G/1000), smoothed with time constant tau_h
- usable capacity derated in the cold (linear 100% at >=20 °C -> cold_cap_frac at -20 °C)
- PV -> battery efficiency charge_eff (small panels with linear/buck chargers, no MPPT)
"""
from __future__ import annotations

import argparse
import http.client
import json
import math
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, asdict, field
from pathlib import Path

import numpy as np

from . import dem
from .files import replacing

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "cache" / "solar"
YEARS = (2016, 2023)


@dataclass
class SolarSystem:
    panel_wp: float = 5.0
    tilt_deg: float = 70.0          # steep: sheds snow, favours low winter sun
    aspect_deg: float = 0.0         # PVGIS convention: 0 = south, 90 = west, -90 = east
    pv_loss_pct: float = 14.0       # PVGIS system loss (soiling, wiring, temperature)
    charge_eff: float = 0.65        # PV -> battery
    battery_wh: float = 49.6        # 4 x 18650 3350 mAh @ 3.7 V
    usable_frac: float = 0.85       # BMS window
    cold_cap_frac: float = 0.70     # usable capacity fraction at -20 °C
    load_wh_day: float = 1.0        # repeater average (nRF52 + SX1262 RX ~25 mW + TX)
    charge_min_c: float = 0.0
    charge_max_c: float = 50.0
    k_sun: float = 0.0              # °C of box heating at 1000 W/m² (0 = pessimistic)
    tau_h: float = 3.0              # thermal time constant of box/batteries


class Unavailable(RuntimeError):
    """The solar or weather data of a site cannot be had. ``down``: the service itself does not work, so
    asking for another site is useless; otherwise it refused this site only."""

    def __init__(self, msg: str, down: bool = True):
        super().__init__(msg)
        self.down = down


def _parse(raw: bytes, key: str) -> dict | None:
    """The answer, or None when it is not the expected JSON (PVGIS closed for maintenance redirects to an
    HTML page with status 200)."""
    try:
        d = json.loads(raw)
    except ValueError:
        return None
    return d if isinstance(d, dict) and key in d else None


def _get(url: str, cache_name: str, key: str, cached_only: bool = False, retries: int = 2) -> dict:
    """The JSON at ``url``, which must have ``key``. Only valid answers enter the cache, and an invalid file
    already there is downloaded again."""
    p = CACHE / cache_name
    if p.exists() and (d := _parse(p.read_bytes(), key)) is not None:
        return d
    host = urllib.parse.urlsplit(url).hostname
    if cached_only:
        raise Unavailable(f"{host}: dati non in cache")
    last = None
    for i in range(retries):
        if i:
            time.sleep(5)
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "mcplan/0.1"})
            with urllib.request.urlopen(req, timeout=90) as r:
                raw = r.read()
        except urllib.error.HTTPError as e:
            if e.code == 400:                # e.g. a point outside the PVGIS maps
                raise Unavailable(f"{host}: sito rifiutato (HTTP 400)", down=False) from e
            last = e
        except (OSError, http.client.HTTPException) as e:
            last = e
        else:
            d = _parse(raw, key)
            if d is None:                    # a courtesy page: it will not change in a few seconds
                raise Unavailable(f"{host}: risposta non valida, servizio forse in manutenzione")
            with replacing(p) as tmp:
                tmp.write_bytes(raw)
            return d
    raise Unavailable(f"{host}: download fallito ({last})")


def pvgis_hourly(lat, lon, tilt, aspect, loss, years=YEARS, cached_only=False):
    """-> (keys 'YYYYmmddHH', P_W_per_kWp, G_poa) for 1 kWp."""
    url = ("https://re.jrc.ec.europa.eu/api/v5_3/seriescalc?"
           f"lat={lat:.5f}&lon={lon:.5f}&peakpower=1&loss={loss}&angle={tilt}&aspect={aspect}"
           f"&pvcalculation=1&startyear={years[0]}&endyear={years[1]}&usehorizon=1&outputformat=json")
    name = f"pvgis_{lat:.5f}_{lon:.5f}_{tilt}_{aspect}_{loss}_{years[0]}_{years[1]}.json"
    d = _get(url, name, "outputs", cached_only)
    h = d["outputs"]["hourly"]
    keys = np.array([r["time"][:8] + r["time"][9:11] for r in h])
    return keys, np.array([r["P"] for r in h], float), np.array([r["G(i)"] for r in h], float), d["inputs"]


def openmeteo_temp(lat, lon, elev, years=YEARS, cached_only=False):
    url = ("https://archive-api.open-meteo.com/v1/archive?"
           f"latitude={lat:.5f}&longitude={lon:.5f}&elevation={elev:.0f}"
           f"&start_date={years[0]}-01-01&end_date={years[1]}-12-31&hourly=temperature_2m&timezone=GMT")
    name = f"om_{lat:.5f}_{lon:.5f}_{elev:.0f}_{years[0]}_{years[1]}.json"
    d = _get(url, name, "hourly", cached_only)
    t = d["hourly"]["time"]
    keys = np.array([s[0:4] + s[5:7] + s[8:10] + s[11:13] for s in t])
    return keys, np.array([np.nan if v is None else v for v in d["hourly"]["temperature_2m"]], float)


@dataclass
class SolarResult:
    name: str
    lat: float
    lon: float
    elev: float
    system: dict
    hours: int
    downtime_h_by_month: list            # mean hours/month with battery empty
    downtime_days_by_month: list         # mean days/month with any outage
    blocked_frac_by_month: list          # share of PV energy lost to cold-charging block
    pv_wh_day_by_month: list             # mean PV energy available (after charge_eff) per day
    worst_outage_h: float
    min_soc_winter: float
    t_mean_by_month: list
    verdict: str = ""
    notes: list = field(default_factory=list)


@dataclass(frozen=True, eq=False)
class SiteSeries:
    """Hourly inputs of one site and panel orientation: the same for every variant of a check, so
    they are read and aligned once (``site_series``) and passed to ``simulate``."""
    elev: float
    orient: tuple                        # (tilt_deg, aspect_deg, pv_loss_pct) of the PVGIS series
    p_kw: np.ndarray                     # PV output per kWp, W
    g: np.ndarray                        # plane-of-array irradiance, W/m²
    t_air: np.ndarray                    # °C, gaps interpolated
    month: np.ndarray
    day: np.ndarray                      # 'YYYYmmdd'


def site_series(lat, lon, sysp: SolarSystem, elev: float | None = None, cached_only: bool = False) -> SiteSeries:
    """Raises ``Unavailable`` when a service does not give the data; ``cached_only``: do not ask it."""
    elev = float(dem.elevation(lat, lon)[0]) if elev is None else elev
    kp, p_kw, g, _ = pvgis_hourly(lat, lon, sysp.tilt_deg, sysp.aspect_deg, sysp.pv_loss_pct,
                               cached_only=cached_only)
    kt, temp = openmeteo_temp(lat, lon, elev, cached_only=cached_only)
    tmap = dict(zip(kt, temp))
    t_air = np.array([tmap.get(k, np.nan) for k in kp])
    # fill gaps by interpolation
    if np.isnan(t_air).any():
        idx = np.arange(len(t_air))
        ok = ~np.isnan(t_air)
        t_air = np.interp(idx, idx[ok], t_air[ok])
    return SiteSeries(elev, (sysp.tilt_deg, sysp.aspect_deg, sysp.pv_loss_pct), p_kw, g, t_air,
                      np.array([int(k[4:6]) for k in kp]), np.array([k[:8] for k in kp]))


def simulate(name, lat, lon, sysp: SolarSystem, elev: float | None = None,
             series: SiteSeries | None = None) -> SolarResult:
    """Hourly battery simulation over YEARS. ``series``: the site's inputs from ``site_series``, to
    share between the variants of one site (it must have the orientation of ``sysp``)."""
    if series is None:
        series = site_series(lat, lon, sysp, elev)
    elif series.orient != (sysp.tilt_deg, sysp.aspect_deg, sysp.pv_loss_pct):
        raise ValueError("serie solare con un orientamento diverso da quello del sistema")
    elev, p_kw, g, t_air, month, day = (series.elev, series.p_kw, series.g, series.t_air,
                                        series.month, series.day)
    pv_wh = p_kw * sysp.panel_wp / 1000.0 * sysp.charge_eff      # Wh per hour into battery
    load_h = sysp.load_wh_day / 24.0
    a = 1 - math.exp(-1 / sysp.tau_h)
    cap_nom = sysp.battery_wh * sysp.usable_frac
    soc = cap_nom                                                   # Wh, start full (Jan 1)
    n = len(pv_wh)
    # plain Python floats in the hourly loop: same IEEE arithmetic as numpy scalars, twice as fast
    t_l, g_l, pv_l = t_air.tolist(), g.tolist(), pv_wh.tolist()
    tb = t_l[0]
    empty_l = [False] * n
    blocked_l = [0.0] * n
    socs_l = [0.0] * n
    k_sun, cold, cmin, cmax = sysp.k_sun, sysp.cold_cap_frac, sysp.charge_min_c, sysp.charge_max_c
    for i in range(n):
        target = t_l[i] + k_sun * g_l[i] / 1000.0
        tb += a * (target - tb)
        capf = 1.0 if tb >= 20 else max(cold, cold + (1 - cold) * (tb + 20) / 40)
        cap = cap_nom * capf
        charge = pv_l[i]
        if not (cmin <= tb <= cmax):
            blocked_l[i] = charge
            charge = 0.0
        soc = min(soc + charge, cap) - load_h
        if soc <= 0:
            soc = 0.0
            empty_l[i] = True
        socs_l[i] = soc / cap_nom
    empty = np.array(empty_l, bool)
    blocked = np.array(blocked_l)
    socs = np.array(socs_l)
    nyears = YEARS[1] - YEARS[0] + 1
    dt_h, dt_d, bl, pvd, tm = [], [], [], [], []
    for m in range(1, 13):
        mm = month == m
        dt_h.append(round(float(empty[mm].sum()) / nyears, 1))
        dt_d.append(round(len(set(day[mm & empty])) / nyears, 1))
        tot = pv_wh[mm].sum()
        bl.append(round(float(blocked[mm].sum() / tot) if tot > 0 else 0.0, 3))
        pvd.append(round(float(tot / (mm.sum() / 24)), 2))
        tm.append(round(float(t_air[mm].mean()), 1))
    # longest outage
    worst, cur = 0, 0
    for e in empty_l:
        cur = cur + 1 if e else 0
        worst = max(worst, cur)
    winter = np.isin(month, [11, 12, 1, 2])
    res = SolarResult(name, lat, lon, elev, asdict(sysp), n, dt_h, dt_d, bl, pvd, float(worst),
                      round(float(socs[winter].min()), 3), tm)
    total_down = sum(dt_h)
    res.verdict = "OK" if total_down == 0 else ("MARGINALE" if total_down < 24 else "NO")
    if max(bl[0], bl[1], bl[11]) > 0.2:
        res.notes.append("blocco carica sotto 0 °C rilevante in inverno")
    return res


def report(r: SolarResult) -> str:
    mesi = "G F M A M G L A S O N D".split()
    s = [f"\n== {r.name}  ({r.lat:.5f}, {r.lon:.5f}, {r.elev:.0f} m)  -> {r.verdict}",
         f"   pannello {r.system['panel_wp']} W tilt {r.system['tilt_deg']}° aspect {r.system['aspect_deg']}°, "
         f"batteria {r.system['battery_wh']} Wh, carico {r.system['load_wh_day']} Wh/g, k_sun {r.system['k_sun']}",
         "   mese        " + " ".join(f"{m:>5s}" for m in mesi),
         "   T media °C  " + " ".join(f"{v:5.1f}" for v in r.t_mean_by_month),
         "   PV Wh/g     " + " ".join(f"{v:5.1f}" for v in r.pv_wh_day_by_month),
         "   PV bloccata " + " ".join(f"{100*v:4.0f}%" for v in r.blocked_frac_by_month),
         "   ore spento  " + " ".join(f"{v:5.0f}" for v in r.downtime_h_by_month),
         f"   blackout più lungo {r.worst_outage_h:.0f} h; SOC minimo nov-feb {100*r.min_soc_winter:.0f}%"]
    s += [f"   ! {n}" for n in r.notes]
    return "\n".join(s)


def main():
    ap = argparse.ArgumentParser(description="Verifica solare invernale di un sito")
    ap.add_argument("name"); ap.add_argument("lat", type=float); ap.add_argument("lon", type=float)
    for f, v in asdict(SolarSystem()).items():
        ap.add_argument(f"--{f.replace('_', '-')}", type=float, default=v)
    a = ap.parse_args()
    sysp = SolarSystem(**{f: getattr(a, f) for f in asdict(SolarSystem())})
    print(report(simulate(a.name, a.lat, a.lon, sysp)))


if __name__ == "__main__":
    main()


VARIANTS = {
    "A P1-Pro, batteria=aria": dict(),
    "B P1-Pro in box isolato al sole": dict(k_sun=25.0, tau_h=8.0),
    "C autocostruito LTO (carica >=-20°C)": dict(charge_min_c=-20.0, cold_cap_frac=0.85,
                                                 battery_wh=40.0, usable_frac=0.9),
    "D box isolato + carico 0.6 Wh/g": dict(k_sun=25.0, tau_h=8.0, load_wh_day=0.6),
}


def compare(sites: list[tuple], base: dict | None = None) -> str:
    """sites: (name, lat, lon, overrides) -> table of outage hours/year and worst blackout."""
    out = [f"{'sito':34s} {'variante':38s} {'ore off/anno':>12s} {'giorni off/anno':>15s} "
           f"{'blackout max h':>14s} {'PV dic Wh/g':>11s}"]
    details = []
    for name, lat, lon, ov in sites:
        series = site_series(lat, lon, SolarSystem(**{**(base or {}), **ov}))
        for vname, v in VARIANTS.items():
            sysp = SolarSystem(**{**(base or {}), **ov, **v})
            r = simulate(name, lat, lon, sysp, series=series)
            out.append(f"{name[:34]:34s} {vname:38s} {sum(r.downtime_h_by_month):12.0f} "
                       f"{sum(r.downtime_days_by_month):15.1f} {r.worst_outage_h:14.0f} "
                       f"{r.pv_wh_day_by_month[11]:11.1f}")
            if vname.startswith("A"):
                details.append(report(r))
    return "\n".join(out) + "\n" + "\n".join(details)
