import urllib.error

import numpy as np

from mcplan import dem


def test_unpublished_sea_tile_is_sea_level(tmp_path, monkeypatch):
    calls = []

    def fake_retrieve(url, tmp):
        calls.append(url)
        raise urllib.error.HTTPError(url, 404, "Not Found", None, None)

    monkeypatch.setattr(dem, "CACHE", tmp_path)
    monkeypatch.setattr(dem.urllib.request, "urlretrieve", fake_retrieve)
    dem._tile.cache_clear()
    try:
        z = dem.elevation([43.5, 43.6], [14.2, 14.9])
        assert np.array_equal(z, [0.0, 0.0])
        dem._tile.cache_clear()
        dem.elevation(43.5, 14.2)          # marker file: no second download attempt
        assert len(calls) == 1
    finally:
        dem._tile.cache_clear()


def test_other_http_errors_still_raise(tmp_path, monkeypatch):
    def fake_retrieve(url, tmp):
        raise urllib.error.HTTPError(url, 503, "Unavailable", None, None)

    monkeypatch.setattr(dem, "CACHE", tmp_path)
    monkeypatch.setattr(dem.urllib.request, "urlretrieve", fake_retrieve)
    dem._tile.cache_clear()
    try:
        try:
            dem.elevation(43.5, 14.2)
        except urllib.error.HTTPError as e:
            assert e.code == 503
        else:
            raise AssertionError("expected HTTPError")
        assert not list(tmp_path.glob("*.missing"))
    finally:
        dem._tile.cache_clear()


def test_georeferencing_is_kept_beside_the_array(tmp_path, monkeypatch):
    import rasterio
    from rasterio.transform import from_origin

    monkeypatch.setattr(dem, "CACHE", tmp_path)
    tif = tmp_path / f"{dem._tile_name(46, 12)}.tif"
    data = np.arange(16, dtype=np.float32).reshape(4, 4)
    with rasterio.open(tif, "w", driver="GTiff", width=4, height=4, count=1, dtype="float32",
                       transform=from_origin(12.0, 47.0, 0.25, 0.25)) as ds:
        ds.write(data, 1)
    dem._tile.cache_clear()
    try:
        first = dem._tile(46, 12)
        assert first[1:] == (12.125, 46.875, 0.25, 0.25)
        assert tif.with_suffix(".geo.json").exists()

        def no_tiff(*a, **k):
            raise AssertionError("the GeoTIFF should not be opened again")

        monkeypatch.setattr(dem.rasterio, "open", no_tiff)
        dem._tile.cache_clear()
        again = dem._tile(46, 12)
        assert again[1:] == first[1:] and np.array_equal(again[0], data)
    finally:
        dem._tile.cache_clear()
