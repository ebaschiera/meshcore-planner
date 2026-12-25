"""Weak negatives from the meshcore-bot DB: does the model separate seen from unseen links?

Every advert received by the bot carries the list of repeaters that forwarded it. Two consecutive
entries (and the originating repeater followed by the first forwarder) are an RF link that worked.
A pair of *well-observed* repeaters that never appears adjacent is a **weak** negative: flood
deduplication means a repeater only forwards the first copy it hears, so a working link can stay
invisible when another neighbour is always faster. Consequences for the metrics:

* observed pair predicted "no"  -> strong false negative (modulo hash collisions/bad positions);
* unseen pair predicted "reliable" -> only an *upper bound* on the false-positive rate;
* the useful number is discrimination: the observed fraction must grow with predicted margin (AUC).

Hops are resolved only for multi-byte hashes matching exactly one mapped repeater.
"""
from __future__ import annotations

import argparse
import math
import sqlite3
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
import multiprocessing as mp

from . import nodes as nodes_mod
from .observed import BOT_DB, _km, before_move, moved_repeaters

ROOT = Path(__file__).resolve().parent.parent
MARGIN_BINS = (-math.inf, 0.0, 10.0, 20.0, 30.0, math.inf)
MIN_ROWS = 5      # a repeater is "well observed" when it appears in at least this many advert paths
MIN_DAYS = 3      # ... on at least this many distinct days


@dataclass
class NodeActivity:
    node: dict
    rows: int = 0                       # advert paths in which the node appears
    days: set = field(default_factory=set)
    last: str = ""                       # latest observation (bot local time, ISO)


@dataclass
class Observations:
    nodes: dict                          # public_key -> NodeActivity
    edges: dict                          # sorted key pair -> {"obs", "directions", "origin"}
    skipped: dict
    span: tuple[str, str]


def _split(path_hex: str, bytes_per_hop: int) -> list[str]:
    w = 2 * bytes_per_hop
    return [path_hex[i:i + w] for i in range(0, len(path_hex) - w + 1, w)]


def _resolver(reps: list[dict]):
    by_key = {n["public_key"].lower(): n for n in reps}
    cache: dict[str, dict | None] = {}

    def resolve(prefix: str) -> dict | None:
        p = prefix.lower()
        if p not in cache:
            hits = [n for k, n in by_key.items() if k.startswith(p)]
            cache[p] = hits[0] if len(hits) == 1 else None
        return cache[p]

    return resolve, by_key


def observations(reps: list[dict], db: Path = BOT_DB, min_bytes: int = 2) -> Observations:
    """Resolve advert paths into node activity and undirected adjacency counts."""
    resolve, by_key = _resolver(reps)
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    rows = con.execute(
        "select public_key, path_hex, bytes_per_hop, observation_count, first_seen, last_seen "
        "from observed_paths where packet_type='advert' and bytes_per_hop >= ?", (min_bytes,)
    ).fetchall()
    con.close()
    nodes: dict[str, NodeActivity] = {}
    edges: dict[tuple, dict] = {}
    skipped = defaultdict(int)
    moved = moved_repeaters()
    t0, t1 = "9999", "0000"
    for origin_key, path_hex, bph, cnt, fs, ls in rows:
        cnt = cnt or 1
        t0, t1 = min(t0, fs or t0), max(t1, ls or t1)
        seq: list[tuple[dict | None, bool]] = []
        origin = by_key.get((origin_key or "").lower())
        if origin is not None:
            seq.append((origin, True))
        for h in _split(path_hex, bph):
            n = resolve(h)
            if n is None:
                skipped["unresolved_hop"] += 1
            seq.append((n, False))
        # a repeater moved since then is a gap in the path, like a hash that does not resolve
        for i, (n, is_origin) in enumerate(seq):
            if n is not None and before_move(n["public_key"], ls or fs, moved):
                skipped["moved"] += 1
                seq[i] = (None, is_origin)
        dates = [d for d in (fs, ls) if d]
        seen_here = set()
        for n, _ in seq:
            if n is None or n["public_key"] in seen_here:
                continue
            seen_here.add(n["public_key"])
            act = nodes.setdefault(n["public_key"], NodeActivity(n))
            act.rows += 1
            act.days |= {d[:10] for d in dates if not before_move(n["public_key"], d, moved)}
            act.last = max(act.last, ls or fs or "")
        for (a, a_origin), (b, _) in zip(seq, seq[1:]):
            if a is None or b is None or a["public_key"] == b["public_key"]:
                continue
            key = tuple(sorted((a["public_key"], b["public_key"])))
            e = edges.setdefault(key, {"obs": 0, "directions": set(), "origin": False})
            e["obs"] += cnt
            e["directions"].add((a["public_key"], b["public_key"]))
            e["origin"] |= a_origin
    return Observations(nodes, edges, dict(skipped), (t0, t1))


def auc(pos: list[float], neg: list[float]) -> float:
    """Mann-Whitney AUC: probability that a random positive outranks a random negative."""
    if not pos or not neg:
        return float("nan")
    ranked = sorted([(v, 1) for v in pos] + [(v, 0) for v in neg])
    rank_sum, i = 0.0, 0
    while i < len(ranked):
        j = i
        while j < len(ranked) and ranked[j][0] == ranked[i][0]:
            j += 1
        avg = (i + j + 1) / 2          # 1-based average rank of ties
        rank_sum += avg * sum(1 for k in range(i, j) if ranked[k][1])
        i = j
    n1, n0 = len(pos), len(neg)
    return (rank_sum - n1 * (n1 + 1) / 2) / (n1 * n0)


def bin_label(m: float) -> str:
    for lo, hi in zip(MARGIN_BINS, MARGIN_BINS[1:]):
        if lo <= m < hi:
            return (f"< {hi:.0f}" if lo == -math.inf else
                    f">= {lo:.0f}" if hi == math.inf else f"{lo:.0f}..{hi:.0f}")
    return "nan"


def candidate_pairs(obs: Observations, max_km: float, min_rows: int, min_days: int):
    """Pairs of well-observed repeaters within max_km, labelled observed/unseen."""
    good = [a for a in obs.nodes.values() if a.rows >= min_rows and len(a.days) >= min_days]
    good.sort(key=lambda a: a.node["public_key"])
    out = []
    for i, a in enumerate(good):
        for b in good[i + 1:]:
            km = _km(a.node, b.node)
            if km > max_km or km < 0.05:
                continue
            key = tuple(sorted((a.node["public_key"], b.node["public_key"])))
            out.append({"a": a, "b": b, "km": km, "edge": obs.edges.get(key)})
    return good, out


def _analyze(args):
    from .link import Radio, Station, analyze
    (na, la, lo_a), (nb, lb, lo_b), h, clutter, k = args
    try:
        r = analyze(Station(na, la, lo_a, h), Station(nb, lb, lo_b, h), Radio(), k=k,
                    clutter_r_m=clutter, with_itm=False)
    except Exception as e:     # missing DEM tile etc.
        return None, str(e)
    return (r.margin_db["bull"], r.los_class, r.min_fresnel_ratio), None


def evaluate(pairs, h=3.0, clutter=60.0, k=4 / 3, workers=4):
    jobs = [((p["a"].node["adv_name"], p["a"].node["adv_lat"], p["a"].node["adv_lon"]),
             (p["b"].node["adv_name"], p["b"].node["adv_lat"], p["b"].node["adv_lon"]),
             h, clutter, k) for p in pairs]
    with ProcessPoolExecutor(workers, mp_context=mp.get_context("spawn")) as ex:
        res = list(ex.map(_analyze, jobs, chunksize=16))
    kept, errors = [], 0
    for p, (r, err) in zip(pairs, res):
        if r is None:
            errors += 1
            continue
        p["margin"], p["los"], p["fresnel"] = r
        kept.append(p)
    return kept, errors


def summarize(pairs, reliable=10.0, marginal=0.0) -> dict:
    def verdict(m):
        return "reliable" if m >= reliable else "marginal" if m >= marginal else "no"

    table = defaultdict(lambda: [0, 0])          # (group, label) -> [observed, total]
    for p in pairs:
        seen = p["edge"] is not None
        for g, lab in (("verdict", verdict(p["margin"])), ("margin", bin_label(p["margin"])),
                       ("los", p["los"])):
            table[(g, lab)][0] += seen
            table[(g, lab)][1] += 1
    pos = [p["margin"] for p in pairs if p["edge"]]
    neg = [p["margin"] for p in pairs if not p["edge"]]
    n_rel = table[("verdict", "reliable")][1]
    return {
        "table": dict(table),
        "auc": auc(pos, neg),
        "n_pos": len(pos), "n_neg": len(neg),
        "fn_strong": sum(1 for m in pos if verdict(m) == "no"),
        "fp_upper": (n_rel - table[("verdict", "reliable")][0]) / n_rel if n_rel else float("nan"),
    }


CSV_FIELDS = ("a_key", "a_name", "a_lat", "a_lon", "a_rows", "b_key", "b_name", "b_lat", "b_lon",
              "b_rows", "km", "margin_bull_db", "los_class", "fresnel_min", "observed", "obs_count")


def write_csv(pairs, path: Path):
    import csv
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(CSV_FIELDS)
        for p in sorted(pairs, key=lambda p: (p["a"].node["public_key"], p["b"].node["public_key"])):
            a, b, e = p["a"], p["b"], p["edge"]
            w.writerow([a.node["public_key"][:12], a.node.get("adv_name", ""), a.node["adv_lat"],
                        a.node["adv_lon"], a.rows, b.node["public_key"][:12], b.node.get("adv_name", ""),
                        b.node["adv_lat"], b.node["adv_lon"], b.rows, f"{p['km']:.2f}",
                        f"{p['margin']:.1f}", p["los"], f"{p['fresnel']:.2f}", int(e is not None),
                        e["obs"] if e else 0])


def _name(n, w=22):
    return (n.get("adv_name") or n["public_key"][:8])[:w]


def report(obs, good, pairs, errors, s, max_km, min_rows, min_days, h=3.0, clutter=60.0, top=25):
    L = []
    pr = L.append
    pr(f"Dati bot: advert dal {obs.span[0][:16]} al {obs.span[1][:16]} UTC")
    pr(f"Repeater risolti (hash >= 2 byte, univoci): {len(obs.nodes)}; archi osservati: {len(obs.edges)}; "
       f"hop non risolti: {obs.skipped.get('unresolved_hop', 0)}")
    pr(f"Nodi ben osservati (>= {min_rows} percorsi, >= {min_days} giorni): {len(good)}")
    pr(f"Coppie entro {max_km:.0f} km: {len(pairs)} (errori di calcolo: {errors}) "
       f"-> {s['n_pos']} osservate, {s['n_neg']} mai adiacenti")
    pr("")
    pr(f"Frazione osservata per classe prevista (Bullington, antenne {h:g} m, clutter {clutter:g} m):")
    for g, title in (("verdict", "verdetto"), ("margin", "margine dB"), ("los", "classe LOS")):
        pr(f"  {title}:")
        order = {"verdict": ["reliable", "marginal", "no"],
                 "margin": [bin_label(lo if math.isfinite(lo) else hi - 1) for lo, hi in
                            zip(MARGIN_BINS, MARGIN_BINS[1:])],
                 "los": ["clear", "partial", "obstructed"]}[g]
        for lab in order:
            if (g, lab) not in s["table"]:
                continue
            o, n = s["table"][(g, lab)]
            pr(f"    {lab:12s} {o:4d}/{n:<5d} {100 * o / n:5.1f}%")
    pr("")
    pr(f"AUC margine (osservate vs mai adiacenti): {s['auc']:.3f}  (0.5 = nessuna capacità discriminante)")
    pr(f"Falsi negativi forti (osservate ma previste 'no'): {s['fn_strong']}/{s['n_pos']}")
    pr(f"Limite superiore falsi positivi (previste 'reliable' mai viste): {100 * s['fp_upper']:.1f}%")
    pr("")
    pr("Osservate ma previste 'no' (da controllare: posizione/hash/altezza):")
    fn = sorted((p for p in pairs if p["edge"] and p["margin"] < 0), key=lambda p: p["margin"])
    for p in fn:
        pr(f"  {_name(p['a'].node)} -- {_name(p['b'].node)} {p['km']:6.1f} km {p['margin']:7.1f} dB "
           f"{p['los']:10s} obs {p['edge']['obs']}")
    pr("")
    pr(f"Mai adiacenti con margine previsto piu' alto, nodi molto osservati (primi {top}):")
    strong = sorted((p for p in pairs if not p["edge"] and p["margin"] >= 10),
                    key=lambda p: -min(p["a"].rows, p["b"].rows) * min(p["margin"], 40))
    for p in strong[:top]:
        pr(f"  {_name(p['a'].node)} -- {_name(p['b'].node)} {p['km']:6.1f} km {p['margin']:7.1f} dB "
           f"{p['los']:10s} percorsi {p['a'].rows}/{p['b'].rows}")
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser(description="Negativi deboli dal DB del meshcore-bot")
    ap.add_argument("--max-km", type=float, default=60.0)
    ap.add_argument("--min-rows", type=int, default=MIN_ROWS, help="percorsi minimi per nodo")
    ap.add_argument("--min-days", type=int, default=MIN_DAYS, help="giorni distinti minimi per nodo")
    ap.add_argument("--h", type=float, default=3.0)
    ap.add_argument("--clutter", type=float, default=60.0)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--out", type=Path, default=None, help="salva il riepilogo testuale")
    ap.add_argument("--csv", type=Path, default=None, help="salva tutte le coppie valutate")
    a = ap.parse_args()
    reps = nodes_mod.repeaters()
    obs = observations(reps)
    good, pairs = candidate_pairs(obs, a.max_km, a.min_rows, a.min_days)
    pairs, errors = evaluate(pairs, a.h, a.clutter, workers=a.workers)
    s = summarize(pairs)
    text = report(obs, good, pairs, errors, s, a.max_km, a.min_rows, a.min_days, a.h, a.clutter)
    print(text)
    if a.out:
        a.out.write_text(text + "\n")
    if a.csv:
        write_csv(pairs, a.csv)


if __name__ == "__main__":
    main()
