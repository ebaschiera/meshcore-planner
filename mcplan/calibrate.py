"""Compare model predictions with measured links (CSV in data/measured_links_*.csv).

Measured SNR is at the RX node (rx_node) receiving tx_name. Remote TX power/antenna are unknown:
defaults below, fitted as a single offset. LoRa SNR saturates around +10..+13 dB, so measured
values above SAT_DB are treated as lower bounds.
"""
from __future__ import annotations

import argparse
import csv
import glob
import statistics as st
from pathlib import Path

import numpy as np

from .link import Radio, Station, analyze, verdict as link_verdict

ROOT = Path(__file__).resolve().parent.parent
SAT_DB = 9.0

# known receivers (rx side of measurements)
RX = {
    "Mirano": Station("Mirano", 45.48926, 12.11748, h_agl=3.0, tx_dbm=18.0, ant_dbi=3.0, loss_db=1.0),
}


def load(paths):
    rows = []
    for p in paths:
        with open(p) as f:
            for r in csv.DictReader(f):
                if not r["tx_lat"]:
                    continue
                rows.append(r)
    return rows


def run(paths, h_remote=3.0, h_rx=None, k=4 / 3, clutter_r_m=60.0, models=("itm", "bull", "fspl")):
    radio = Radio()
    out = []
    for r in load(paths):
        rx = RX[r["rx_node"]]
        if h_rx is not None:
            rx = Station(rx.name, rx.lat, rx.lon, h_rx, rx.tx_dbm, rx.ant_dbi, rx.loss_db)
        tx = Station(r["tx_name"] or r["tx_pubkey_prefix"], float(r["tx_lat"]), float(r["tx_lon"]), h_remote)
        res = analyze(rx, tx, radio, k=k, clutter_r_m=clutter_r_m)
        snr_meas = float(r["snr_db"])
        out.append((r, res, snr_meas))
    return out


def report(out, models=("itm", "bull", "fspl")):
    print(f"{'tx':26s} {'km':>6s} {'zTx':>6s} {'F1min':>6s} {'class':10s} "
          + " ".join(f"{m+'_pred':>9s}" for m in models) + f" {'meas':>6s}")
    for r, res, meas in sorted(out, key=lambda x: x[1].dist_km):
        preds = " ".join(f"{res.snr_ba_db.get(m, float('nan')):9.1f}" for m in models)
        print(f"{res.b[:26]:26s} {res.dist_km:6.1f} {res.z_b:6.0f} {res.min_fresnel_ratio:6.2f} "
              f"{res.los_class:10s} {preds} {meas:6.1f}{'*' if meas >= SAT_DB else ''}")
    print(f"\n(* = SNR misurato >= {SAT_DB} dB: saturazione LoRa, usato solo come limite inferiore)")
    print("\nResidui (misurato - predetto) sui non saturi:")
    for m in models:
        res_ = [meas - res.snr_ba_db[m] for _, res, meas in out if meas < SAT_DB and m in res.snr_ba_db]
        if not res_:
            continue
        med = st.median(res_)
        sd = st.pstdev(res_)
        mae = st.mean(abs(x - med) for x in res_)
        print(f"  {m:5s} n={len(res_):2d}  offset mediano {med:+6.1f} dB  dev.std {sd:5.1f}  "
              f"MAE dopo offset {mae:5.1f}")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", nargs="*", default=sorted(glob.glob(str(ROOT / "data/measured_links_*.csv"))))
    ap.add_argument("--h-remote", type=float, default=3.0)
    ap.add_argument("--h-rx", type=float, default=None)
    ap.add_argument("--k", type=float, default=4 / 3)
    ap.add_argument("--clutter", type=float, default=60.0)
    ap.add_argument("--edges", action="store_true", help="usa gli archi osservati dal bot")
    a = ap.parse_args()
    if a.edges:
        edges_report(a.clutter, a.k, a.h_remote)
    else:
        report(run(a.csv, a.h_remote, a.h_rx, a.k, a.clutter))



def edges_report(clutter_r_m=60.0, k=4 / 3, h=3.0, max_km=150.0):
    """Evaluate the model on link-existence edges observed by the bot (all positives)."""
    from .observed import edges
    radio = Radio()
    es, skipped = edges(max_km=max_km)
    print(f"archi osservati univoci: {len(es)}  (scartati: {skipped})")
    print(f"{'A':22s} {'B':22s} {'km':>6s} {'obs':>4s} {'F1min':>6s} {'class':10s} "
          f"{'mrg_itm':>8s} {'mrg_bull':>8s}")
    rows = []
    for e in sorted(es, key=lambda e: e["km"]):
        a, b = e["a"], e["b"]
        sa = Station(a["adv_name"], a["adv_lat"], a["adv_lon"], h)
        sb = Station(b["adv_name"], b["adv_lat"], b["adv_lon"], h)
        r = analyze(sa, sb, radio, k=k, clutter_r_m=clutter_r_m)
        rows.append((e, r))
        print(f"{a['adv_name'][:22]:22s} {b['adv_name'][:22]:22s} {e['km']:6.1f} {e['obs']:4d} "
              f"{r.min_fresnel_ratio:6.2f} {r.los_class:10s} {r.margin_db.get('itm', float('nan')):8.1f} "
              f"{r.margin_db["bull"]:8.1f} {link_verdict(r.margin_db["bull"])}")
    for m in ("itm", "bull"):
        mg = sorted(r.margin_db[m] for _, r in rows if m in r.margin_db)
        if mg:
            print(f"  {m}: margine predetto sugli archi esistenti  min {mg[0]:.1f}  "
                  f"10° perc {mg[len(mg)//10]:.1f}  mediana {mg[len(mg)//2]:.1f} dB")
    return rows


if __name__ == "__main__":
    main()
