"""Point-to-point link engine: terrain profile, Fresnel clearance, path loss (ITM + Bullington), link budget.

Heights (h_agl) are metres above the Copernicus DSM surface, which already includes
buildings/canopy partially: a roof antenna is ~2-4 m above DSM, not "above ground".
"""
from __future__ import annotations

import math
from functools import lru_cache
from dataclasses import dataclass, field, asdict

import numpy as np

from . import dem
from .antennas import EU_869_MAX_ERP_DBM, compliant_tx_dbm, erp_dbm

C = 299_792_458.0


@dataclass
class Radio:
    """MeshCore EU preset by default (verified on MiranoBot 2026-11-23)."""
    freq_mhz: float = 869.618
    bw_hz: float = 62_500
    sf: int = 8
    noise_figure_db: float = 6.0
    # Empirical system loss (dB) applied to every link: unknown TX power/antenna/cable of
    # existing nodes, local RF noise above thermal, polarisation/fading. Calibrated 2026-11-23
    # on Mirano neighbours: LOS links measured 5..22 dB below prediction.
    system_loss_db: float = 15.0
    max_erp_dbm: float = EU_869_MAX_ERP_DBM
    enforce_erp: bool = True
    reliable_margin_db: float = 10.0   # margin >= this -> "reliable"
    marginal_margin_db: float = 0.0    # margin >= this -> "marginal"
    # demod SNR floor for SX1262 per SF (datasheet): SF7 -7.5 ... SF12 -20
    def snr_floor_db(self) -> float:
        return {7: -7.5, 8: -10.0, 9: -12.5, 10: -15.0, 11: -17.5, 12: -20.0}[self.sf]

    def noise_dbm(self) -> float:
        return -174 + 10 * math.log10(self.bw_hz) + self.noise_figure_db

    def sensitivity_dbm(self) -> float:
        return self.noise_dbm() + self.snr_floor_db()


@dataclass
class Station:
    name: str
    lat: float
    lon: float
    h_agl: float = 3.0          # m above DSM
    tx_dbm: float = 22.0
    ant_dbi: float = 3.0
    loss_db: float = 1.0        # cable + connectors
    clutter_r_m: float | None = None   # per-station override of analyze(clutter_r_m)
    ant_beamwidth_deg: float | None = None  # vertical full HPBW; None = scalar gain only
    ant_tilt_deg: float = 0.0            # positive = electrical/mechanical downtilt
    position_uncertainty_m: float = 0.0
    micrositing_radius_m: float = 0.0
    extra: dict = field(default_factory=dict)


@dataclass
class LinkResult:
    a: str
    b: str
    dist_km: float
    z_a: float                  # DSM at A (m)
    z_b: float
    min_fresnel_ratio: float    # min clearance / F1 radius (<0 = obstructed)
    obstacle_km: float          # where the min clearance is (from A)
    los_class: str              # clear / partial / obstructed
    fspl_db: float
    bull_db: float              # Bullington total basic loss
    itm_db: float | None        # ITM median basic loss
    itm_mode: str | None
    elev_angle_a_deg: float = 0.0
    elev_angle_b_deg: float = 0.0
    gain_a_eff_dbi: float = 0.0
    gain_b_eff_dbi: float = 0.0
    erp_a_dbm: float = 0.0
    erp_b_dbm: float = 0.0
    prx_ab_dbm: dict = field(default_factory=dict)   # model -> Prx at B from A
    prx_ba_dbm: dict = field(default_factory=dict)
    snr_ab_db: dict = field(default_factory=dict)
    snr_ba_db: dict = field(default_factory=dict)
    margin_db: dict = field(default_factory=dict)    # worst direction, vs demod floor

    def as_dict(self):
        return asdict(self)


def fspl_db(d_m: float, f_mhz: float) -> float:
    return 32.45 + 20 * math.log10(f_mhz) + 20 * math.log10(max(d_m, 1) / 1000)


def vertical_pattern_loss(angle_deg: float, beamwidth_deg: float | None,
                          max_loss_db: float = 25.0) -> float:
    """Simple symmetric vertical pattern: -3 dB at half the full HPBW.

    This is an explicit approximation for antennas without sampled pattern data. None disables it.
    """
    if beamwidth_deg is None or beamwidth_deg <= 0:
        return 0.0
    return min(12.0 * (float(angle_deg) / float(beamwidth_deg)) ** 2, max_loss_db)


def _knife_J(v: float) -> float:
    if v <= -0.78:
        return 0.0
    return 6.9 + 20 * math.log10(math.sqrt((v - 0.1) ** 2 + 1) + v - 0.1)


def bullington_db(d_m, z, hts, hrs, f_mhz, k=4 / 3) -> float:
    """ITU-R P.526 Bullington method on the actual profile (diffraction loss only, dB).

    d_m: distances (m) from Tx, z: terrain (m amsl), hts/hrs: antenna heights amsl (m).
    Includes the P.526 empirical correction term (10 + 0.02 d).
    """
    d = d_m[-1] / 1000.0                    # km
    di = d_m[1:-1] / 1000.0
    hi = z[1:-1]
    lam = C / (f_mhz * 1e6)
    ce = 1 / (k * dem.R_EARTH / 1000.0)     # 1/km
    hb = hi + 500 * ce * di * (d - di)      # heights incl. earth bulge
    stim = np.max((hb - hts) / di)
    str_ = (hrs - hts) / d
    if stim < str_:
        v = np.max((hb - (hts * (d - di) + hrs * di) / d)
                   * np.sqrt(0.002 * d / (lam * di * (d - di))))
        luc = _knife_J(float(v))
    else:
        srim = np.max((hb - hrs) / (d - di))
        dbp = (hrs - hts + srim * d) / (stim + srim)
        vb = ((hts + stim * dbp - (hts * (d - dbp) + hrs * dbp) / d)
              * math.sqrt(0.002 * d / (lam * dbp * (d - dbp))))
        luc = _knife_J(float(vb))
    return luc + (1 - math.exp(-luc / 6)) * (10 + 0.02 * d)


def itm_db(d_m, z, h1, h2, f_mhz, eps=15.0, sgm=0.005, en0=301.0, klim=5, pol=1):
    """Median basic transmission loss with itmlogic (point-to-point). Returns (loss_db, mode)."""
    from itmlogic.preparatory_subroutines.qlrps import qlrps
    from itmlogic.preparatory_subroutines.qlrpfl import qlrpfl
    from itmlogic.statistics.avar import avar

    n = len(z) - 1
    dx = d_m[-1] / n
    pfl = [n, dx] + [float(v) for v in z]
    lo, hi = int(0.1 * n), int(0.9 * n)
    zsys = float(np.mean(z[lo:hi + 1]))
    prop = {"hg": [h1, h2], "klimx": klim, "mdvarx": 12, "lvar": 5, "kwx": 0, "pfl": pfl}
    prop["wn"], prop["gme"], prop["ens"], prop["zgnd"] = qlrps(f_mhz, zsys, en0, pol, eps, sgm)
    prop = qlrpfl(prop)
    att, prop = avar(0.0, 0.0, 0.0, prop)
    dist = prop["dist"]
    mode = "LOS" if dist - prop["dlsa"] < 0 else ("diffraction" if dist - prop["dx"] < 0 else "troposcatter")
    if dist - prop.get("dla", 0) < 0:
        mode = "LOS"
    return fspl_db(dist, f_mhz) + att, mode


@lru_cache(maxsize=20000)
def local_max(lat: float, lon: float, r_m: float) -> float:
    """Max DSM within r_m of the point (antenna assumed mounted above local roofs/trees)."""
    if r_m <= 0:
        return float(dem.elevation(lat, lon)[0])
    n = max(int(r_m / 15), 1)
    off = np.linspace(-r_m, r_m, 2 * n + 1)
    dy, dx = np.meshgrid(off, off)
    m = dy ** 2 + dx ** 2 <= r_m ** 2
    lats = lat + dy[m] / 111_320.0
    lons = lon + dx[m] / (111_320.0 * math.cos(math.radians(lat)))
    return float(np.nanmax(dem.elevation(lats, lons)))


def analyze(a: Station, b: Station, radio: Radio | None = None, k: float = 4 / 3,
            step_m: float = 30.0, with_itm: bool = True, clutter_r_m: float = 60.0,
            stride: int = 1) -> LinkResult:
    """clutter_r_m: radius around each endpoint where the antenna is assumed to clear local
    obstacles (roofs, trees) and where declared positions are uncertain. 0 = raw DSM.

    stride > 1: quick check on every stride-th sample of the same profile (dem.profile). Bullington
    loss never decreases when a terrain point is added, so the "bull" margin is then an upper bound
    of the full one (up to rounding): below the threshold here, below it with every sample too."""
    radio = radio or Radio()
    d_m, z, _, _ = dem.profile(a.lat, a.lon, b.lat, b.lon, step_m, stride)
    dist = float(d_m[-1])
    ra = a.clutter_r_m if a.clutter_r_m is not None else clutter_r_m
    rb = b.clutter_r_m if b.clutter_r_m is not None else clutter_r_m
    if ra > 0 or rb > 0:
        z = z.copy()
        za, zb = local_max(a.lat, a.lon, ra), local_max(b.lat, b.lon, rb)
        near_a, near_b = d_m <= ra, d_m >= dist - rb
        z[near_a] = np.minimum(z[near_a], za)
        z[near_b] = np.minimum(z[near_b], zb)
        z[0], z[-1] = za, zb
    hts, hrs = z[0] + a.h_agl, z[-1] + b.h_agl
    lam = C / (radio.freq_mhz * 1e6)

    # Fresnel clearance with effective earth radius
    d1 = d_m[1:-1]
    d2 = dist - d1
    bulge = d1 * d2 / (2 * k * dem.R_EARTH)
    los = hts + (hrs - hts) * d1 / dist
    f1 = np.sqrt(lam * d1 * d2 / dist)
    ratio = (los - (z[1:-1] + bulge)) / f1
    if ra > 0 or rb > 0:  # ignore the endpoint zones for the clearance figure
        ratio = np.where((d1 <= ra) | (d2 <= rb), np.inf, ratio)
    i = int(np.argmin(ratio))
    rmin = float(ratio[i])
    cls = "clear" if rmin >= 0.6 else ("partial" if rmin >= 0 else "obstructed")

    fs = fspl_db(dist, radio.freq_mhz)
    bull = fs + bullington_db(d_m, z, hts, hrs, radio.freq_mhz, k)
    itm, mode = (None, None)
    if with_itm:
        try:
            itm, mode = itm_db(d_m, z, a.h_agl, b.h_agl, radio.freq_mhz)
        except Exception as e:  # itmlogic edge cases
            itm, mode = None, f"error: {e}"

    res = LinkResult(a.name, b.name, dist / 1000, float(z[0]), float(z[-1]), rmin,
                     float(d1[i] / 1000), cls, fs, bull, itm, mode)
    # Apparent launch angles relative to each local horizontal on the effective Earth.
    drop = dist * dist / (2 * k * dem.R_EARTH)
    ang_a = math.degrees(math.atan2(hrs - hts - drop, dist))
    ang_b = math.degrees(math.atan2(hts - hrs - drop, dist))
    ga = a.ant_dbi - vertical_pattern_loss(ang_a + a.ant_tilt_deg, a.ant_beamwidth_deg)
    gb = b.ant_dbi - vertical_pattern_loss(ang_b + b.ant_tilt_deg, b.ant_beamwidth_deg)
    txa = compliant_tx_dbm(a.tx_dbm, a.ant_dbi, a.loss_db, radio.max_erp_dbm) if radio.enforce_erp else a.tx_dbm
    txb = compliant_tx_dbm(b.tx_dbm, b.ant_dbi, b.loss_db, radio.max_erp_dbm) if radio.enforce_erp else b.tx_dbm
    res.elev_angle_a_deg, res.elev_angle_b_deg = ang_a, ang_b
    res.gain_a_eff_dbi, res.gain_b_eff_dbi = ga, gb
    res.erp_a_dbm = erp_dbm(txa, a.ant_dbi, a.loss_db)
    res.erp_b_dbm = erp_dbm(txb, b.ant_dbi, b.loss_db)
    losses = {"bull": bull, "fspl": fs}
    if itm is not None:
        losses["itm"] = itm
    floor = radio.snr_floor_db()
    for m, L in losses.items():
        pab = txa + ga - a.loss_db + gb - b.loss_db - L - radio.system_loss_db
        pba = txb + gb - b.loss_db + ga - a.loss_db - L - radio.system_loss_db
        res.prx_ab_dbm[m], res.prx_ba_dbm[m] = pab, pba
        res.snr_ab_db[m] = pab - radio.noise_dbm()
        res.snr_ba_db[m] = pba - radio.noise_dbm()
        res.margin_db[m] = min(res.snr_ab_db[m], res.snr_ba_db[m]) - floor
    return res


def verdict(margin_db: float, radio: Radio | None = None) -> str:
    radio = radio or Radio()
    if margin_db >= radio.reliable_margin_db:
        return "reliable"
    if margin_db >= radio.marginal_margin_db:
        return "marginal"
    return "no"


if __name__ == "__main__":
    import argparse, json
    p = argparse.ArgumentParser(description="Analizza un link punto-punto")
    p.add_argument("lat1", type=float); p.add_argument("lon1", type=float)
    p.add_argument("lat2", type=float); p.add_argument("lon2", type=float)
    p.add_argument("--h1", type=float, default=3.0); p.add_argument("--h2", type=float, default=3.0)
    p.add_argument("--json", action="store_true")
    args = p.parse_args()
    r = analyze(Station("A", args.lat1, args.lon1, args.h1), Station("B", args.lat2, args.lon2, args.h2))
    if args.json:
        print(json.dumps(r.as_dict(), indent=2, default=float))
    else:
        print(f"{r.dist_km:.1f} km  DSM A {r.z_a:.0f} m  B {r.z_b:.0f} m")
        print(f"Fresnel min {r.min_fresnel_ratio:.2f} a {r.obstacle_km:.2f} km da A -> {r.los_class}")
        print(f"perdita: FSPL {r.fspl_db:.1f}  Bullington {r.bull_db:.1f}  ITM {r.itm_db and round(r.itm_db,1)} ({r.itm_mode}) dB")
        for m in ("bull", "itm"):
            if m in r.margin_db:
                print(f"margine {m:4s} {r.margin_db[m]:6.1f} dB -> {verdict(r.margin_db[m])}")
