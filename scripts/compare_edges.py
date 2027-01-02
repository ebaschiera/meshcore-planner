"""Compare the links collected from the analyzer (mcplan.edgecollect) with those of the bot.

Read-only on both databases and offline, except the repeater map (at most one download a day): pairs whose terrain is not in
cache are left out of the model check. The engine does not use any of this.

usage: .venv/bin/python scripts/compare_edges.py [--out data/FILE.txt]
"""
import argparse
import multiprocessing as mp
import sqlite3
import statistics
import sys
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

from mcplan import dem, edgecollect, nodes, observed, search  # noqa: E402
from mcplan.negatives import _analyze  # noqa: E402

BOX = (35.0, 6.0, 48.5, 19.5)       # where hashes are resolved: Italy and its surroundings
BOT_BOX = (43.5, 10.5, 47.2, 14.2)  # where the engine resolves the bot's hashes
MAX_KM = 150.0
L = []


def pr(s=""):
    print(s, flush=True)
    L.append(s)


def pct(a, b):
    return f"{a}/{b} ({100 * a / b:.0f}%)" if b else "0/0"


def inside(n, box):
    return box[0] < n["adv_lat"] < box[2] and box[1] < n["adv_lon"] < box[3]


def area(n):
    la, lo = n["adv_lat"], n["adv_lon"]
    if la >= 43.8:
        return "Nord-Est" if lo >= 10.5 else "Nord-Ovest"
    return "Centro" if la >= 41.2 and lo >= 9.8 else "Sud e isole"


def resolver(reps):
    index, memo = nodes.PrefixIndex(reps), {}

    def one(h):
        if h not in memo:
            hits = index(h)
            memo[h] = (hits[0] if len(hits) == 1 else None, len(hits))
        return memo[h]
    return one


def analyzer_edges(con, one, moved):
    """Undirected resolved pairs (also beyond MAX_KM) and what was discarded."""
    out, skip = {}, Counter()
    days = defaultdict(list)
    for f, t, d, n in con.execute("SELECT from_hash, to_hash, day, n FROM edges"):
        days[(f, t)].append((d, n))
    obs = defaultdict(set)
    for f, t, o in con.execute("SELECT from_hash, to_hash, observer FROM edge_observers"):
        obs[(f, t)].add(o)
    for (f, t), rows in days.items():
        (a, na), (b, nb) = one(f), one(t)
        if a is None or b is None:
            skip["hash non sulla mappa" if 0 in (na, nb) else "hash ambiguo"] += 1
            continue
        ka, kb = a["public_key"], b["public_key"]
        if ka == kb:
            skip["stesso repeater"] += 1
            continue
        # only the day is stored: the whole day of a move is discarded
        cut = max((at.date().isoformat() for k, at in moved.items()
                   if ka.lower().startswith(k) or kb.lower().startswith(k)), default="")
        rows = [r for r in rows if r[0] > cut]
        if not rows:
            skip["repeater spostato"] += 1
            continue
        e = out.setdefault(tuple(sorted((ka, kb))), {
            "a": a, "b": b, "km": observed._km(a, b), "n": 0, "days": set(), "obs": set(), "dirs": set()})
        e["n"] += sum(r[1] for r in rows)
        e["days"] |= {r[0] for r in rows}
        e["obs"] |= obs[(f, t)]
        e["dirs"].add(ka)
    return out, skip


def bot_edges(one, moved):
    con = sqlite3.connect(f"file:{observed.BOT_DB}?mode=ro", uri=True)
    out = {}
    for f, t, n, last in con.execute("SELECT from_prefix, to_prefix, observation_count, last_seen "
                                     "FROM mesh_connections"):
        if min(len(f), len(t)) < 4:
            continue
        a, b = one(f.lower())[0], one(t.lower())[0]
        if a is None or b is None or a["public_key"] == b["public_key"]:
            continue
        if any(observed.before_move(x["public_key"], last, moved) for x in (a, b)):
            continue
        km = observed._km(a, b)
        if km > MAX_KM or not (inside(a, BOT_BOX) and inside(b, BOT_BOX)):
            continue
        e = out.setdefault(tuple(sorted((a["public_key"], b["public_key"]))),
                           {"a": a, "b": b, "km": km, "n": 0, "last": None})
        e["n"] += n
        seen = observed.bot_time(last)
        if seen and (e["last"] is None or seen > e["last"]):
            e["last"] = seen
    return out


def terrain_cached(e):
    a, b = e["a"], e["b"]
    t = np.linspace(0, 1, 200)
    cells = {(int(np.floor(x)), int(np.floor(y))) for x, y in zip(
        a["adv_lat"] + t * (b["adv_lat"] - a["adv_lat"]), a["adv_lon"] + t * (b["adv_lon"] - a["adv_lon"]))}
    return all((dem.CACHE / f"{dem._tile_name(*c)}{s}").exists() for c in cells for s in (".tif",)) or all(
        any((dem.CACHE / f"{dem._tile_name(*c)}{s}").exists() for s in (".tif", ".missing")) for c in cells)


def margins(edges):
    todo = [e for e in edges if e["km"] >= 0.05 and terrain_cached(e)]
    jobs = [(*((n["adv_name"], n["adv_lat"], n["adv_lon"]) for n in (e["a"], e["b"])), 3.0, 60.0, 4 / 3)
            for e in todo]
    with ProcessPoolExecutor(6, mp_context=mp.get_context("spawn")) as ex:
        for e, (r, _) in zip(todo, ex.map(_analyze, jobs, chunksize=32)):
            if r:
                e["margin"] = r[0]


def components(pairs):
    parent = {}

    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    for a, b in pairs:
        parent[find(a)] = find(b)
    groups = defaultdict(set)
    for x in list(parent):
        groups[find(x)].add(x)
    return sorted(groups.values(), key=len, reverse=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path)
    args = ap.parse_args()
    reps = nodes.repeaters(BOX)
    info = {n["public_key"]: n for n in reps}
    one, moved = resolver(reps), observed.moved_repeaters()
    con = sqlite3.connect(f"file:{edgecollect.DB}?mode=ro", uri=True)
    first, last = con.execute("SELECT min(t), max(t) FROM polls WHERE ok = 1").fetchone()
    all_days = sorted(r[0] for r in con.execute("SELECT DISTINCT day FROM edges"))
    an, skip = analyzer_edges(con, one, moved)
    near = {k: e for k, e in an.items() if e["km"] <= MAX_KM}
    far = {k: e for k, e in an.items() if e["km"] > MAX_KM}
    pr(f"Archi dell'analyzer dal {first} al {last}; {len(reps)} repeater nel riquadro {BOX}")
    pr(f"Coppie di hash scartate: {dict(skip)}")
    pr(f"Archi senza direzione fra repeater univoci: {len(near)} entro {MAX_KM:.0f} km, {len(far)} oltre")

    # random collisions fall at any distance: the share beyond 150 km measures them
    deg = Counter(k for p in far for k in p)
    keys, w = list(deg), np.array(list(deg.values()), float)
    rng = np.random.default_rng(1)
    s = rng.choice(len(keys), (20000, 2), p=w / w.sum())
    p_near = statistics.mean(observed._km(info[keys[i]], info[keys[j]]) <= MAX_KM for i, j in s if i != j)
    margins(near.values())
    strata = [
        ("tutti", lambda e: True),
        ("1 osservazione", lambda e: e["n"] == 1),
        ("2-9 osservazioni", lambda e: 2 <= e["n"] < 10),
        (">=10 osservazioni", lambda e: e["n"] >= 10),
        ("1 giorno", lambda e: len(e["days"]) == 1),
        ("2 giorni", lambda e: len(e["days"]) == 2),
        ("3-6 giorni", lambda e: 3 <= len(e["days"]) < 7),
        (">=7 giorni", lambda e: len(e["days"]) >= 7),
        ("1 osservatore", lambda e: len(e["obs"]) == 1),
        (">=2 osservatori", lambda e: len(e["obs"]) >= 2),
        ("2 direzioni", lambda e: len(e["dirs"]) == 2),
        ("ROBUSTI >=3 g e >=2 oss.", lambda e: robust(e)),
        ("robusti in 2 direzioni", lambda e: robust(e) and len(e["dirs"]) == 2),
    ]
    pr(f"\nAffidabilità. Collisioni casuali entro {MAX_KM:.0f} km stimate dagli archi oltre "
       f"(una coppia casuale cade entro nel {100 * p_near:.0f}% dei casi)")
    pr(f"{'gruppo':26s}{'entro':>7s}{'oltre':>7s}{'casuali':>9s}{'km med.':>9s}{'con DEM':>9s}{'<0 dB':>7s}{'>=10 dB':>9s}")
    for name, f in strata:
        g, h = [e for e in near.values() if f(e)], [e for e in far.values() if f(e)]
        m = [e["margin"] for e in g if "margin" in e]
        rnd = len(h) * p_near / (1 - p_near)
        pr(f"{name:26s}{len(g):7d}{len(h):7d}{100 * rnd / max(1, len(g)):8.0f}%"
           f"{statistics.median(e['km'] for e in g) if g else 0:9.0f}{len(m):9d}"
           f"{100 * sum(x < 0 for x in m) / max(1, len(m)):6.0f}%{100 * sum(x >= 10 for x in m) / max(1, len(m)):8.0f}%")

    solid = {k: e for k, e in near.items() if robust(e)}
    cum, seen = [], set()
    full = all_days[1:-1]
    for d in all_days:
        seen |= {k for k, e in solid.items() if d in e["days"]}
        cum.append(f"{d[5:]}:{len(seen)}")
    pr("\nArchi robusti già visti almeno una volta entro il giorno: " + " ".join(cum))
    half = len(full) // 2
    w1, w2 = set(full[:half]), set(full[half:2 * half])
    r1 = {k for k, e in near.items() if len(e["days"] & w1) >= 3 and len(e["obs"]) >= 2}
    r2 = {k for k, e in near.items() if len(e["days"] & w2) >= 3 and len(e["obs"]) >= 2}
    pr(f"Stabilità: robusti nei primi {half} giorni interi {len(r1)}, nei successivi {half} {len(r2)}, "
       f"in entrambi {pct(len(r1 & r2), len(r1))} dei primi")

    bot = bot_edges(one, moved)
    t0 = datetime.fromisoformat(first.replace("Z", "+00:00"))
    live = {k: e for k, e in bot.items() if e["last"] and e["last"] >= t0}
    pr(f"\nConfronto con il bot nel suo riquadro {BOT_BOX}, entro {MAX_KM:.0f} km")
    pr(f"Archi del bot: {len(bot)} in tutto, {len(live)} visti l'ultima volta durante la raccolta")
    for lab, f in (("tutti", lambda e: True), (">=3 oss. (soglia del motore)", lambda e: e["n"] >= 3),
                   (">=10 oss.", lambda e: e["n"] >= 10)):
        g = [k for k, e in live.items() if f(e)]
        pr(f"  {lab}: ritrovati dall'analyzer {pct(sum(k in near for k in g), len(g))}, "
           f"robusti {pct(sum(k in solid for k in g), len(g))}")
    box = {k: e for k, e in solid.items() if inside(e["a"], BOT_BOX) and inside(e["b"], BOT_BOX)}
    bot3 = {k for k, e in bot.items() if e["n"] >= 3}
    pr(f"Archi robusti dell'analyzer nel riquadro: {len(box)}; già visti dal bot {pct(sum(k in bot for k in box), len(box))}, "
       f"almeno 3 volte {pct(len(bot3 & set(box)), len(box))}")
    fresh = [e["margin"] for k, e in box.items() if k not in bot and "margin" in e]
    pr(f"  di quelli mai visti dal bot, previsti sotto 0 dB: {pct(sum(m < 0 for m in fresh), len(fresh))}")
    missing = sorted((e for k, e in live.items() if k not in near and e["n"] >= 10), key=lambda e: -e["n"])
    pr(f"Archi del bot con >=10 osservazioni mai visti dall'analyzer: {len(missing)}")
    for e in missing[:10]:
        pr(f"  {e['a']['adv_name'][:26]} -- {e['b']['adv_name'][:26]} {e['km']:.0f} km, {e['n']} oss.")

    pr("\nArchi robusti per zona (entrambi i capi nella stessa zona)")
    for z in ("Nord-Est", "Nord-Ovest", "Centro", "Sud e isole"):
        g = {k: e for k, e in solid.items() if area(e["a"]) == area(e["b"]) == z}
        pr(f"  {z:12s} {len(g):5d} archi, {len({x for k in g for x in k}):4d} repeater, "
           f"{sum(k in bot3 for k in g):4d} già usati dal motore")
    pr(f"  fra zone     {sum(area(e['a']) != area(e['b']) for e in solid.values()):5d} archi")

    now, act = datetime.now(timezone.utc), search.bot_activity([])
    verified = {k for k in info if (lambda i: search.well_observed(i["bot_paths"], i["bot_days"], i["bot_recent"]))(
        search.bot_info(act.get(k[:8]), now, search.BOT_RECENT_DAYS))}
    for lab, g in (("robusti", solid), ("robusti in 2 direzioni", {k: e for k, e in solid.items() if len(e["dirs"]) == 2})):
        comp = components(g)
        pr(f"\nRete degli archi {lab}: {len(g)} archi, {sum(map(len, comp))} repeater, {len(comp)} componenti; "
           f"le maggiori {[len(c) for c in comp[:6]]}")
        for c in comp[:4]:
            if len(c) >= 5:
                pr(f"  {len(c)} repeater: {dict(Counter(area(info[k]) for k in c).most_common())}, "
                   f"verificati dal bot {len(c & verified)}")
        reached = set().union(*(c for c in comp if c & verified)) if comp else set()
        pr(f"  collegati ai {len(verified)} verificati dal bot: {len(reached)} repeater")
        pts = [info[k] for k in verified]
        bands = Counter()
        for k in reached - verified:
            d = min(observed._km(info[k], p) for p in pts)
            bands["oltre 100 km" if d > 100 else "entro 100 km"] += 1
        pr(f"  di cui non verificati dal bot: {dict(bands)}")
    if args.out:
        args.out.write_text("\n".join(L) + "\n")


def robust(e):
    return len(e["days"]) >= 3 and len(e["obs"]) >= 2


if __name__ == "__main__":
    main()
