"""Prepare ahead every tile the local OpenStreetMap store covers, so that a calculation finds its
candidate sites ready wherever it is.

``python -m mcplan.prepare`` builds the tiles that are missing, expired or older than the store; terrain
and land cover are downloaded once and kept. Interrupted, it starts again from where it was. Only tiles
whose whole walking network is in the store are prepared: the others would need Overpass, which is not
for bulk use, and stay for the calculation that asks for them. scripts/update_local_data.sh runs it once
a month after refreshing the store."""
from __future__ import annotations

import argparse
import math
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from multiprocessing import get_context

from . import candidates, dem, osm, osm_local

MAX_SAC = "mountain_hiking"     # the default of the web app and of the scenarios


def _needs(tile) -> list[tuple]:
    """Tiles of the walking network used to build one."""
    return list(osm._tiles(candidates._pad(tile, *candidates.ACCESS_PAD)))


def covered_tiles() -> list[tuple]:
    """Tiles with some roads or trails that can be built without Overpass."""
    m = osm_local.meta()
    if m is None:
        return []
    w, s, e, n = m["area"].bounds
    covered = {t for t in osm._tiles((s, w, n, e)) if osm_local.covers(t)}
    return [t for t in sorted(covered) if (osm_local.STORE / "ways" / osm_local._name(osm_local._key(t))).exists()
            and covered.issuperset(_needs(t))]


def due(tile, max_sac: str = MAX_SAC) -> bool:
    """Whether a tile is missing, expired or built before the current store."""
    path = candidates._cache_path(tile, max_sac)
    return (not candidates._fresh(path)
            or path.stat().st_mtime < (osm_local.STORE / "meta.json").stat().st_mtime)


def _prepare(tile) -> tuple[int, bool]:
    data = candidates.tile_sites(tile, MAX_SAC, rebuild=True)
    return len(data["sites"]), bool(data.get("coarse"))


def _download_terrain(tiles, log) -> None:
    """The 1x1 degree terrain cells, one at a time before the workers start."""
    cells = sorted({(math.floor(la), math.floor(lo)) for s, w, n, e in tiles
                    for la in (s - 0.05, n + 0.05) for lo in (w - 0.05, e + 0.05)})
    log(f"terreno: {len(cells)} celle...")
    for c in cells:
        dem._tile(*c)


def run(workers: int = 3, limit: int | None = None, log=print) -> int:
    """Build what is due; -> number of tiles that failed."""
    tiles = covered_tiles()
    todo = [t for t in tiles if due(t)][:limit]
    log(f"{len(tiles)} riquadri preparabili dall'archivio locale, {len(todo)} da fare")
    if not todo:
        return 0
    _download_terrain(todo, log)
    t0, sites, coarse, failed = time.time(), 0, 0, []
    # no max_tasks_per_child: with it the pool of Python 3.12 hangs once the workers reach the limit
    with ProcessPoolExecutor(workers, mp_context=get_context("spawn")) as pool:
        jobs = {pool.submit(_prepare, t): t for t in todo}
        for k, job in enumerate(as_completed(jobs), 1):
            try:
                n, c = job.result()
                sites, coarse = sites + n, coarse + c
            except Exception as e:      # one tile must not stop the others
                failed.append(jobs[job])
                log(f"riquadro {jobs[job][0]:.2f} {jobs[job][1]:.2f} non riuscito: {type(e).__name__}: {e}")
            if k % 25 == 0 or k == len(todo):
                spent = time.time() - t0
                log(f"{k}/{len(todo)} riquadri, {spent / 60:.0f} min, ne restano circa "
                    f"{spent / k * (len(todo) - k) / 60:.0f}")
    log(f"pronti {len(todo) - len(failed)} riquadri con {sites} siti; non riusciti {len(failed)}")
    if coarse:
        log(f"{coarse} riquadri senza il modello fine del terreno (Mapterhorn non rispondeva): valgono un "
            "giorno, rilanciare il comando per rifarli")
    return len(failed)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Prepara i siti candidati di tutti i riquadri dell'archivio OSM locale")
    ap.add_argument("--workers", type=int, default=3, help="processi, ~1 GB di RAM ciascuno (default: 3)")
    ap.add_argument("--limit", type=int, help="prepara al massimo questo numero di riquadri")
    a = ap.parse_args(argv)
    return 1 if run(a.workers, a.limit) else 0


if __name__ == "__main__":
    sys.exit(main())
