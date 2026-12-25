"""Copernicus GLO-30 DSM: download tile on demand, cache locally, bilinear sampling.

fine_elevation: the best open terrain model of each area (Mapterhorn), for the slope of short stretches
of ground only. Links and walking times stay on GLO-30, which is what the radio model is tuned on."""
from __future__ import annotations

import io
import json
import math
import os
import urllib.error
import urllib.request
from functools import lru_cache
from http.client import HTTPException
from pathlib import Path

import numpy as np
import rasterio
from scipy.ndimage import map_coordinates

from .files import Unavailable, replacing

CACHE = Path(os.environ.get("MCPLAN_CACHE", Path(__file__).resolve().parent.parent / "cache")) / "dem"
URL = "https://copernicus-dem-30m.s3.amazonaws.com/{n}/{n}.tif"


def _tile_name(lat_i: int, lon_i: int) -> str:
    ns = "N" if lat_i >= 0 else "S"
    ew = "E" if lon_i >= 0 else "W"
    return f"Copernicus_DSM_COG_10_{ns}{abs(lat_i):02d}_00_{ew}{abs(lon_i):03d}_00_DEM"


def _tile_path(lat_i: int, lon_i: int) -> Path | None:
    """Local GeoTIFF of the tile, downloaded on first use. None for a tile GLO-30 does not publish:
    1x1 degree cells that are all open sea (e.g. N43 E014 in the Adriatic) answer 404."""
    name = _tile_name(lat_i, lon_i)
    p = CACHE / f"{name}.tif"
    missing = p.with_suffix(".missing")
    if missing.exists():
        return None
    if not p.exists():
        try:
            with urllib.request.urlopen(URL.format(n=name), timeout=60) as r:
                raw = r.read()
            if raw[:4] not in (b"II*\0", b"MM\0*"):
                raise OSError("la risposta non è un GeoTIFF")
        except (OSError, HTTPException) as e:
            if isinstance(e, urllib.error.HTTPError) and e.code == 404:
                CACHE.mkdir(parents=True, exist_ok=True)
                missing.touch()
                return None
            raise Unavailable(f"Modello del terreno Copernicus non scaricabile ({e})") from e
        with replacing(p) as tmp:
            tmp.write_bytes(raw)
    return p


@lru_cache(maxsize=12)
def _tile(lat_i: int, lon_i: int):
    """Return (array, west, north, dx, dy) with pixel-centre georeferencing, or None for open sea."""
    tif = _tile_path(lat_i, lon_i)
    if tif is None:
        return None
    npy = tif.with_suffix(".npy")
    geo = tif.with_suffix(".geo.json")
    if npy.exists() and geo.exists():
        # the GeoTIFF is not opened: in the cloud a file read in part is downloaded whole into the
        # gcsfuse cache, and only these four numbers of it are needed
        west, north, dx, dy = json.loads(geo.read_text())
    else:
        with rasterio.open(tif) as ds:
            t = ds.transform
            if not npy.exists():
                with replacing(npy) as tmp, open(tmp, "wb") as f:
                    np.save(f, ds.read(1).astype(np.float32))
        # pixel (0,0) centre
        west, north, dx, dy = t.c + t.a / 2, t.f + t.e / 2, t.a, -t.e
        with replacing(geo) as tmp:
            tmp.write_text(json.dumps([west, north, dx, dy]))
    arr = np.load(npy, mmap_mode="r")   # shared page cache across worker processes
    return arr, west, north, dx, dy


def elevation(lat, lon) -> np.ndarray:
    """Bilinear DSM elevation (m) for arrays of lat/lon (degrees); 0 m inside unpublished sea tiles."""
    lat = np.atleast_1d(np.asarray(lat, dtype=np.float64))
    lon = np.atleast_1d(np.asarray(lon, dtype=np.float64))
    out = np.full(lat.shape, np.nan, dtype=np.float64)
    keys = np.stack([np.floor(lat).astype(int), np.floor(lon).astype(int)], axis=1)
    for li, lo in {tuple(k) for k in keys}:
        m = (keys[:, 0] == li) & (keys[:, 1] == lo)
        tile = _tile(li, lo)
        if tile is None:
            out[m] = 0.0
            continue
        arr, west, north, dx, dy = tile
        h, w = arr.shape
        col = (lon[m] - west) / dx
        row = (north - lat[m]) / dy
        c0 = np.clip(np.floor(col).astype(int), 0, w - 2)
        r0 = np.clip(np.floor(row).astype(int), 0, h - 2)
        fc = np.clip(col - c0, 0, 1)
        fr = np.clip(row - r0, 0, 1)
        z = (arr[r0, c0] * (1 - fc) * (1 - fr) + arr[r0, c0 + 1] * fc * (1 - fr)
             + arr[r0 + 1, c0] * (1 - fc) * fr + arr[r0 + 1, c0 + 1] * fc * fr)
        out[m] = z
    return out


FINE_URL = "https://tiles.mapterhorn.com/{z}/{x}/{y}.webp"
FINE_CACHE = CACHE.parent / "dem_fine"
FINE_ZOOM = 13       # 512 px tiles: ~6.6 m per pixel in the Alps. Sources there: 1-10 m (TINITALY 10 m)
FINE_MIN_ZOOM = 10   # where nothing finer is published the coarser tile is enlarged


def _terrarium(raw: bytes) -> np.ndarray:
    """Elevation (m) in a Mapterhorn tile. OSError when it is not an image."""
    from PIL import Image

    rgb = np.asarray(Image.open(io.BytesIO(raw)).convert("RGB"), np.float32)
    return rgb[..., 0] * 256 + rgb[..., 1] + rgb[..., 2] / 256 - 32768


@lru_cache(maxsize=32)
def _fine_tile(z: int, x: int, y: int) -> np.ndarray:
    from PIL import Image

    p = FINE_CACHE / f"{z}_{x}_{y}.webp"
    missing = p.with_suffix(".missing")
    if p.exists():
        try:
            return _terrarium(p.read_bytes())
        except OSError:                # a courtesy page saved before answers were checked: ask again
            pass
    if not missing.exists():
        try:
            req = urllib.request.Request(FINE_URL.format(z=z, x=x, y=y), headers={"User-Agent": "python-urllib"})
            with urllib.request.urlopen(req, timeout=30) as r:
                raw = r.read()
            z_m = _terrarium(raw)
            with replacing(p) as tmp:
                tmp.write_bytes(raw)
            return z_m
        except HTTPException as e:     # an answer cut short
            raise Unavailable(f"Mapterhorn: {e!r}") from e
        except urllib.error.HTTPError as e:
            if e.code != 404 or z <= FINE_MIN_ZOOM:
                raise
            FINE_CACHE.mkdir(parents=True, exist_ok=True)
            missing.touch()
    up = _fine_tile(z - 1, x // 2, y // 2)[(y % 2) * 256:(y % 2) * 256 + 256, (x % 2) * 256:(x % 2) * 256 + 256]
    return np.asarray(Image.fromarray(up).resize((512, 512), Image.BILINEAR), np.float32)


def fine_elevation(lat, lon) -> np.ndarray:
    """Bilinear bare-ground elevation (m) from the Mapterhorn tiles, for points close to each other.
    OSError when the tiles cannot be downloaded."""
    lat = np.atleast_1d(np.asarray(lat, dtype=np.float64))
    lon = np.atleast_1d(np.asarray(lon, dtype=np.float64))
    n = 2 ** FINE_ZOOM * 512
    px = (lon + 180) / 360 * n - 0.5
    py = (1 - np.arcsinh(np.tan(np.radians(lat))) / math.pi) / 2 * n - 0.5
    x0, x1 = int(px.min() // 512), int((px.max() + 1) // 512)
    y0, y1 = int(py.min() // 512), int((py.max() + 1) // 512)
    z = np.vstack([np.hstack([_fine_tile(FINE_ZOOM, x, y) for x in range(x0, x1 + 1)])
                   for y in range(y0, y1 + 1)])
    return map_coordinates(z, [py - y0 * 512, px - x0 * 512], order=1, mode="nearest")


R_EARTH = 6371008.8


def haversine_m(lat1, lon1, lat2, lon2) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R_EARTH * math.asin(math.sqrt(a))


def great_circle_points(lat1, lon1, lat2, lon2, n: int, idx=None):
    """n points (inclusive ends) along the great circle; with ``idx`` only those of the n points."""
    p1, l1, p2, l2 = map(math.radians, (lat1, lon1, lat2, lon2))
    d = 2 * math.asin(math.sqrt(math.sin((p2 - p1) / 2) ** 2
                                + math.cos(p1) * math.cos(p2) * math.sin((l2 - l1) / 2) ** 2))
    f = np.linspace(0, 1, n)
    if idx is not None:
        f = f[idx]
    if d == 0:
        return np.full(len(f), lat1), np.full(len(f), lon1)
    a = np.sin((1 - f) * d) / math.sin(d)
    b = np.sin(f * d) / math.sin(d)
    x = a * math.cos(p1) * math.cos(l1) + b * math.cos(p2) * math.cos(l2)
    y = a * math.cos(p1) * math.sin(l1) + b * math.cos(p2) * math.sin(l2)
    z = a * math.sin(p1) + b * math.sin(p2)
    return np.degrees(np.arctan2(z, np.hypot(x, y))), np.degrees(np.arctan2(y, x))


def profile(lat1, lon1, lat2, lon2, step_m: float = 30.0, stride: int = 1):
    """Terrain profile: (distances_m, elevations_m, lats, lons).

    ``stride`` > 1 keeps every stride-th point of the same profile plus the far end: a subset of the
    full profile's samples (same positions, same values), so obstacles can only be missed, never added."""
    dist = haversine_m(lat1, lon1, lat2, lon2)
    n = max(int(dist / step_m) + 1, 3)
    idx = None if stride <= 1 else np.unique(np.r_[np.arange(0, n, stride), n - 1])
    lats, lons = great_circle_points(lat1, lon1, lat2, lon2, n, idx)
    z = elevation(lats, lons)
    d = np.linspace(0, dist, n)
    return (d if idx is None else d[idx]), z, lats, lons
