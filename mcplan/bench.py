"""Repeatable measurements of the search on fixed cases (config/bench.toml).

    python -m mcplan.bench                                  # every case, one at a time
    python -m mcplan.bench --radius 15,30 --save out/a.json
    python -m mcplan.bench --compare out/a.json             # what changed since then

Each case runs in a process of its own, with the parameters of a web calculation and the data already in
cache/. It measures the search alone: no queue, solar simulation or HTML. Pairs and chains do not depend
on the load of the machine, times do: use ``--parallel`` only when times do not matter. The map and the
bot's data change every day, so results are comparable only when their fingerprints are the same.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import tomllib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CASES = ROOT / "config" / "bench.toml"
SAMPLE_S = 0.25
# what must stay equal when a change is not meant to touch the results
RESULT_KEYS = ("error", "chain", "cost", "new", "weak", "margin_db", "walk_q", "selected", "pareto", "redundant")


def load_cases(path: Path = CASES) -> dict[str, dict]:
    """{name: JobParams fields}, without the notes."""
    raw = tomllib.loads(path.read_text())
    return {name: {k: v for k, v in case.items() if k != "note"} for name, case in raw.items()}


def fingerprints() -> dict:
    """Versions of the engine and of the data the results depend on."""
    from . import ENGINE_VERSION, nodes, osm_local, search
    nodes.repeater_index()                      # refresh the map now, not in the first case
    pairs = sorted("-".join(sorted(p)) for p in search.observed_pairs())
    meta = osm_local.meta()
    return {"engine": ENGINE_VERSION,
            "map": hashlib.sha256(nodes.CACHE.read_bytes()).hexdigest()[:12],
            "observed": f"{len(pairs)}-{hashlib.sha256(' '.join(pairs).encode()).hexdigest()[:8]}",
            "osm": str(meta["date"]) if meta else ""}


def summary(best, links, new_sites: int, alt) -> dict:
    """The measures of a search result, as plain JSON values."""
    out = {"pairs": len(links) // 2, "sites": new_sites, "selected": len(best),
           "pareto": len(alt.pareto) if alt else 0, "redundant": bool(alt and alt.redundant), "chain": []}
    if best:
        score, chain = best[0][0], best[0][2]
        out.update(chain=[n.name for n in chain], cost=score.cost, new=score.new, weak=score.weak_predicted,
                   margin_db=round(float(-score.neg_worst), 1), walk_q=score.walk_q)
    return out


def _child(spec: dict, out: Path) -> None:
    start = time.perf_counter()
    from .search import run
    from .webapp import JobParams, make_cfg
    cfg = make_cfg(JobParams(**spec["params"]))
    if spec["extra_new"] is not None:
        cfg["search"]["extra_new"] = spec["extra_new"]
    try:
        best, links, context, alt = run(cfg, workers=spec["workers"])
        res = summary(best, links, len(context[3]), alt)
    except Exception as e:                      # a case that fails is a result too
        res = {"error": f"{type(e).__name__}: {e}"}
    res["seconds"] = round(time.perf_counter() - start, 1)
    out.write_text(json.dumps(res, ensure_ascii=False))


def _group_pss(pgid: int) -> int:
    """Memory (bytes) of a process group: shared pages are split between the processes that map them."""
    total = 0
    for p in Path("/proc").iterdir():
        if not p.name.isdigit():
            continue
        try:
            if os.getpgid(int(p.name)) != pgid:
                continue
            for line in (p / "smaps_rollup").read_text().splitlines():
                if line.startswith("Pss:"):
                    total += int(line.split()[1]) * 1024
        except (OSError, ValueError):           # it ended meanwhile
            continue
    return total


def run_case(name: str, spec: dict, timeout: float) -> dict:
    """Run a case in its own process group and add its peak memory."""
    with tempfile.TemporaryDirectory() as d:
        out, log = Path(d) / "result.json", Path(d) / "log.txt"
        with log.open("w") as f:
            proc = subprocess.Popen([sys.executable, "-u", "-m", "mcplan.bench", "--child", json.dumps(spec),
                                     str(out)], cwd=ROOT, stdout=f, stderr=subprocess.STDOUT,
                                    start_new_session=True)
        end, peak = time.monotonic() + timeout, 0
        try:
            while proc.poll() is None and time.monotonic() < end:
                peak = max(peak, _group_pss(proc.pid))
                time.sleep(SAMPLE_S)
            late = proc.poll() is None
        finally:
            if proc.poll() is None:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait()
        lines = [x for x in log.read_text(errors="replace").splitlines() if x.strip()]
        if out.exists():
            res = json.loads(out.read_text())
        else:
            why = f"oltre {timeout:.0f} s" if late else f"codice {proc.returncode}"
            res = {"error": f"interrotto ({why}); ultima riga: {lines[-1] if lines else '-'}"}
    return {"case": name, "radius_km": spec["params"].get("radius_km"), "extra_new": spec["extra_new"],
            "workers": spec["workers"], "peak_mb": round(peak / 2 ** 20), **res}


def compare(old: dict, new: dict) -> list[str]:
    """Differences between two saved runs, case by case."""
    lines = [f"ATTENZIONE: {k} diverso ({old['data'].get(k)} → {v}): i risultati possono cambiare anche per questo"
             for k, v in new["data"].items() if k != "engine" and old["data"].get(k) != v]

    def key(r):
        return r["case"], r["radius_km"], r["extra_new"]

    before = {key(r): r for r in old["results"]}
    for r in new["results"]:
        o, label = before.get(key(r)), f"{r['case']} {r['radius_km'] or 'std'}"
        if o is None:
            lines.append(f"{label}: caso nuovo")
            continue
        diff = [f"{k} {o.get(k)} → {r.get(k)}" for k in RESULT_KEYS if o.get(k) != r.get(k)]
        if o.get("pairs") and r.get("pairs") is not None and o["pairs"] != r["pairs"]:
            diff.append(f"coppie {o['pairs']} → {r['pairs']} ({100 * (r['pairs'] / o['pairs'] - 1):+.0f}%)")
        lines.append(f"{label}: " + ("; ".join(diff) or "uguale"))
    return lines


def table(results: list[dict]) -> str:
    rows = ["| Caso | Raggio | Coppie | Siti | Tempo | Memoria | Nodi nuovi | Costo | Margine | Pareto | Catena |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|"]
    for r in results:
        chain = r.get("error") or " → ".join(r["chain"]) or "nessuna"
        cells = [r["case"], r["radius_km"] or "std", r.get("pairs", "-"), r.get("sites", "-"),
                 f"{r['seconds']} s" if "seconds" in r else "-", f"{r['peak_mb']} MB", r.get("new", "-"),
                 r.get("cost", "-"), f"{r['margin_db']} dB" if "margin_db" in r else "-", r.get("pareto", "-"),
                 chain.replace("|", "/")]
        rows.append("| " + " | ".join(map(str, cells)) + " |")
    return "\n".join(rows)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m mcplan.bench", description=__doc__.split("\n")[0])
    ap.add_argument("cases", nargs="?", type=Path, default=CASES)
    ap.add_argument("--only", help="case names, comma separated")
    ap.add_argument("--radius", help="corridor radii in km, comma separated (default: the web app's)")
    ap.add_argument("--extra-new", type=int)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--parallel", type=int, default=1, help="cases at the same time: times lose meaning")
    ap.add_argument("--timeout", type=float, default=900)
    ap.add_argument("--save", type=Path)
    ap.add_argument("--compare", type=Path)
    a = ap.parse_args(argv)
    cases = load_cases(a.cases)
    names = a.only.split(",") if a.only else list(cases)
    if unknown := [n for n in names if n not in cases]:
        ap.error(f"casi sconosciuti: {', '.join(unknown)}")
    old = json.loads(a.compare.read_text()) if a.compare else None
    specs = [(n, {"params": {**cases[n], **({"radius_km": float(r)} if r else {})}, "extra_new": a.extra_new,
                  "workers": a.workers})
             for n in names for r in (a.radius.split(",") if a.radius else [None])]
    data = fingerprints()
    with ThreadPoolExecutor(a.parallel) as ex:
        results = list(ex.map(lambda s: run_case(*s, a.timeout), specs))
    new = {"date": time.strftime("%Y-%m-%d %H:%M"), "parallel": a.parallel, "data": data, "results": results}
    print(" · ".join(f"{k} {v}" for k, v in data.items()), f"· {a.workers} processi radio, {a.parallel} casi insieme\n")
    print(table(results))
    if a.save:
        a.save.parent.mkdir(parents=True, exist_ok=True)
        a.save.write_text(json.dumps(new, ensure_ascii=False, indent=1) + "\n")
    if old:
        print("\nConfronto con", a.compare)
        print("\n".join(compare(old, new)))
    return 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["--child"]:
        _child(json.loads(sys.argv[2]), Path(sys.argv[3]))
    else:
        sys.exit(main())
