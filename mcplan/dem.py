"""Copernicus GLO-30 DSM: download tile on demand, cache locally, bilinear sampling."""
from __future__ import annotations

import math
import os
import urllib.error
import urllib.request
from functools import lru_cache
from pathlib import Path

import numpy as np
import rasterio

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
        CACHE.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".part")
        try:
            urllib.request.urlretrieve(URL.format(n=name), tmp)
        except urllib.error.HTTPError as e:
            tmp.unlink(missing_ok=True)
            if e.code != 404:
                raise
            missing.touch()
            return None
        tmp.rename(p)
    return p


@lru_cache(maxsize=12)
def _tile(lat_i: int, lon_i: int):
    """Return (array, west, north, dx, dy) with pixel-centre georeferencing, or None for open sea."""
    tif = _tile_path(lat_i, lon_i)
    if tif is None:
        return None
    npy = tif.with_suffix(".npy")
    with rasterio.open(tif) as ds:
        t = ds.transform
        if not npy.exists():
            tmp = npy.with_suffix(".part.npy")
            np.save(tmp, ds.read(1).astype(np.float32))
            tmp.rename(npy)
    arr = np.load(npy, mmap_mode="r")   # shared page cache across worker processes
    # pixel (0,0) centre
    west = t.c + t.a / 2
    north = t.f + t.e / 2
    return arr, west, north, t.a, -t.e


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
