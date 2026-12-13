"""ESA WorldCover 10 m (2021, v200): land cover around candidate sites.

Classes: 10 tree, 20 shrub, 30 grass, 40 crop, 50 built, 60 bare/sparse, 70 snow/ice,
80 water, 90 wetland, 95 mangrove, 100 moss/lichen.
The bbox window is read once over HTTP range requests (COG) and cached as .npy.
"""
from __future__ import annotations

import math
from functools import lru_cache
from pathlib import Path

import numpy as np
import rasterio
from rasterio.windows import from_bounds

from .files import replacing

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "cache" / "landcover"
URL = ("/vsicurl/https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021/map/"
       "ESA_WorldCover_10m_2021_v200_{tile}_Map.tif")
TREE = 10
NAMES = {10: "bosco", 20: "arbusti", 30: "prato", 40: "coltivo", 50: "edificato", 60: "roccia/suolo nudo",
         70: "neve/ghiaccio", 80: "acqua", 90: "zona umida", 100: "muschi/licheni", 0: "n.d."}


def _tile(lat_i: int, lon_i: int) -> str:
    la = math.floor(lat_i / 3) * 3
    lo = math.floor(lon_i / 3) * 3
    return f"{'N' if la >= 0 else 'S'}{abs(la):02d}{'E' if lo >= 0 else 'W'}{abs(lo):03d}"


@lru_cache(maxsize=4)
def _window(bbox: tuple) -> tuple:
    """Mosaic of the bbox at 10 m: (array, west, north, res)."""
    s, w, n, e = bbox
    CACHE.mkdir(parents=True, exist_ok=True)
    p = CACHE / f"wc_{s}_{w}_{n}_{e}.npy"
    res = 1 / 12000
    width = int(round((e - w) / res))
    height = int(round((n - s) / res))
    if p.exists():
        return np.load(p, mmap_mode="r"), w, n, res
    out = np.zeros((height, width), np.uint8)
    tiles = {_tile(la, lo) for la in range(math.floor(s), math.floor(n) + 1)
             for lo in range(math.floor(w), math.floor(e) + 1)}
    env = dict(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif",
               GDAL_HTTP_MAX_RETRY="3", GDAL_HTTP_RETRY_DELAY="2")
    with rasterio.Env(**env):
        for t in sorted(tiles):
            with rasterio.open(URL.format(tile=t)) as ds:
                b = ds.bounds
                iw, ie = max(w, b.left), min(e, b.right)
                is_, in_ = max(s, b.bottom), min(n, b.top)
                if iw >= ie or is_ >= in_:
                    continue
                win = from_bounds(iw, is_, ie, in_, ds.transform)
                arr = ds.read(1, window=win)
                c0 = int(round((iw - w) / res))
                r0 = int(round((n - in_) / res))
                h, wd = arr.shape
                h, wd = min(h, height - r0), min(wd, width - c0)
                out[r0:r0 + h, c0:c0 + wd] = arr[:h, :wd]
    with replacing(p) as tmp, open(tmp, "wb") as f:
        np.save(f, out)
    return out, w, n, res


def around(bbox, lat: float, lon: float, r_m: float = 30.0) -> tuple[int, float]:
    """-> (dominant class, tree-cover fraction) within r_m of the point."""
    arr, w, n, res = _window(tuple(bbox))
    c = (lon - w) / res
    r = (n - lat) / res
    rr = max(1, int(r_m / 10))
    rc = max(1, int(r_m / (10 * 0.69)))  # 1/12000° of lon ~ 7 m at 46°N
    r0, r1 = int(max(r - rr, 0)), int(min(r + rr + 1, arr.shape[0]))
    c0, c1 = int(max(c - rc, 0)), int(min(c + rc + 1, arr.shape[1]))
    win = np.asarray(arr[r0:r1, c0:c1])
    if win.size == 0:
        return 0, 0.0
    vals, cnt = np.unique(win, return_counts=True)
    return int(vals[np.argmax(cnt)]), float((win == TREE).mean())
