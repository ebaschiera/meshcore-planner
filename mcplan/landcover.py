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
import rasterio.errors
from rasterio.windows import from_bounds
from scipy.ndimage import uniform_filter

from .files import Unavailable, replacing

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "cache" / "landcover"
URL = ("/vsicurl/https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021/map/"
       "ESA_WorldCover_10m_2021_v200_{tile}_Map.tif")
TREE = 10
BUILT = 50
OPEN = (20, 30, 40, 60, 100)     # shrub, grass, crop, bare/sparse, moss: open ground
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
               GDAL_HTTP_MAX_RETRY="3", GDAL_HTTP_RETRY_DELAY="2",
               # a stalled connection is dropped, a slow one is not
               GDAL_HTTP_CONNECTTIMEOUT="15", GDAL_HTTP_LOW_SPEED_TIME="30", GDAL_HTTP_LOW_SPEED_LIMIT="1000")
    try:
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
    except rasterio.errors.RasterioError as e:
        raise Unavailable(f"Copertura del suolo WorldCover non scaricabile ({e})") from e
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



def _share(mask: np.ndarray, size: tuple, valid: np.ndarray) -> np.ndarray:
    """Share of mask in a size window around every cell, over the cells of the window that exist."""
    return uniform_filter(mask.astype(float), size=size, mode="constant") / np.maximum(
        uniform_filter(valid, size=size, mode="constant"), 1e-9)


def _px(r_m: float) -> tuple[int, int]:
    """Half-window in rows and columns for a radius (same shape as around())."""
    return max(1, int(r_m / 10)), max(1, int(r_m / (10 * 0.69)))     # 1/12000° of lon ~ 7 m at 46°N


def open_cells(bbox, lat: float, lon: float, r_m: float, need_m: float = 30.0, step_m: float = 20.0,
               far_m: float = 100.0, far_built: float = 0.2) -> tuple[np.ndarray, np.ndarray]:
    """Points within r_m of (lat, lon), on a step_m grid, on open ground: within need_m at least half
    grass, crop, shrub, bare soil or moss and at most a fifth built-up, and within far_m at most
    far_built built-up. Points first, by distance. -> (lats, lons), empty when there is none."""
    arr, w, n, res = _window(tuple(bbox))
    nr, nc = _px(need_m)
    fr, fc = _px(far_m)
    kr = int(math.ceil((r_m + max(need_m, far_m)) / 10)) + 1
    kc = int(math.ceil((r_m + max(need_m, far_m)) / (10 * 0.69))) + 1
    r, c = int((n - lat) / res), int((lon - w) / res)
    r0, c0 = max(r - kr, 0), max(c - kc, 0)
    win = np.asarray(arr[r0:min(r + kr + 1, arr.shape[0]), c0:min(c + kc + 1, arr.shape[1])])
    if win.size == 0:
        return np.empty(0), np.empty(0)
    valid = np.ones(win.shape)                 # the edge of the window counts only what is inside it
    near = (2 * nr + 1, 2 * nc + 1)
    open_ = _share(np.isin(win, OPEN), near, valid)
    built = _share(win == BUILT, near, valid)
    built_far = _share(win == BUILT, (2 * fr + 1, 2 * fc + 1), valid)
    lats = n - (np.arange(win.shape[0]) + r0 + 0.5) * res
    lons = w + (np.arange(win.shape[1]) + c0 + 0.5) * res
    LON, LAT = np.meshgrid(lons, lats)
    dist = np.hypot((LAT - lat) * 110_574, (LON - lon) * 111_320 * math.cos(math.radians(lat)))
    grid = np.zeros(win.shape, bool)
    grid[::max(1, int(round(step_m / 10))), ::max(1, int(round(step_m / (10 * 0.69))))] = True
    ok = grid & (dist <= r_m) & (open_ >= 0.5) & (built <= 0.2) & (built_far <= far_built)
    order = np.argsort(dist[ok], kind="stable")
    return LAT[ok][order], LON[ok][order]


def built_share(bbox, lat: float, lon: float, r_m: float) -> float:
    """Share of built-up land in the window of r_m around the point."""
    arr, w, n, res = _window(tuple(bbox))
    rr, rc = _px(r_m)
    r, c = int((n - lat) / res), int((lon - w) / res)
    win = np.asarray(arr[max(r - rr, 0):r + rr + 1, max(c - rc, 0):c + rc + 1])
    return float((win == BUILT).mean()) if win.size else 0.0
