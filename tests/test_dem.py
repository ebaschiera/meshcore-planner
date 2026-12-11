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
