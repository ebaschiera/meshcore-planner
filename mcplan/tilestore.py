"""Where the prepared candidate sites are and which tiles have them.

Only the standard library here: the web app reads this at every visit, and the geographic libraries that
candidates.py needs take seconds to load on a server just started (15 s on Cloud Run, 2026-12-14)."""
from __future__ import annotations

import os
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TILE = 0.25                 # degrees: the fixed tiles of the OpenStreetMap data and of the sites
CACHE_VERSION = 3           # bump whenever road eligibility or path-cost semantics change (access.py)
SITES_VERSION = 5           # bump when what a cached tile holds, or how it is computed, changes
SITES_MAX_AGE_DAYS = 35     # more than a month: prepare.py rebuilds them monthly
SITES_FOLDER = f"v{SITES_VERSION}_a{CACHE_VERSION}"     # in cache/sites/
TILE_SECONDS = 30           # typical time to prepare a tile from scratch (Overpass, WorldCover), 2026-12-10


def ready_tiles(root: Path | None = None) -> dict[str, list[str]]:
    """Tiles a calculation finds ready, as "lat_lon" of the south-west corner, for each trail difficulty
    (max_sac). One listing of the folder instead of a question per tile: in the cloud it is a bucket."""
    out: dict[str, list[str]] = {}
    oldest = time.time() - SITES_MAX_AGE_DAYS * 86400
    try:
        with os.scandir((root or ROOT) / "cache" / "sites" / SITES_FOLDER) as files:
            for f in files:
                lat, lon, sac = (f.name.removesuffix(".json").split("_", 2) + ["", ""])[:3]
                if f.name.endswith(".json") and sac and f.stat().st_mtime > oldest:
                    out.setdefault(sac, []).append(f"{lat}_{lon}")
    except FileNotFoundError:
        pass                # nothing prepared yet
    return {sac: sorted(tiles) for sac, tiles in out.items()}
