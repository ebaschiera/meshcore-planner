import json
import os
import time

import pytest

from mcplan import candidates, dem, files, osm, osm_local, prepare, tilestore


def _store(tmp_path, monkeypatch, area):
    store = tmp_path / "osm_local"
    (store / "ways").mkdir(parents=True)
    (store / "meta.json").write_text(json.dumps(
        {"format": osm_local.FORMAT, "tile": osm_local.TILE, "date": "2026-12-12", "regions": {}, "area": area}))
    monkeypatch.setattr(osm_local, "STORE", store)
    monkeypatch.setattr(osm, "ROOT", tmp_path)
    return store


def test_only_tiles_with_their_whole_network_in_the_store(monkeypatch, tmp_path):
    # 4 x 4 tiles: the outer ring would need Overpass for its neighbours
    store = _store(tmp_path, monkeypatch, "POLYGON ((12 46, 13 46, 13 47, 12 47, 12 46))")
    for s in (46.0, 46.25, 46.5, 46.75):
        for w in (12.0, 12.25, 12.5, 12.75):
            (store / "ways" / f"{s:.2f}_{w:.2f}.json.gz").touch()
    assert [t[:2] for t in prepare.covered_tiles()] == [(46.25, 12.25), (46.25, 12.5), (46.5, 12.25), (46.5, 12.5)]
    (store / "ways" / "46.25_12.25.json.gz").unlink()       # open sea
    assert len(prepare.covered_tiles()) == 3


def test_no_store_nothing_to_prepare():
    assert prepare.covered_tiles() == [] and prepare.run(log=lambda m: None) == 0


def test_tiles_older_than_the_store_are_due(monkeypatch, tmp_path):
    store = _store(tmp_path, monkeypatch, "POLYGON ((12 46, 13 46, 13 47, 12 47, 12 46))")
    tile = (46.25, 12.25, 46.5, 12.5)
    assert prepare.due(tile)
    monkeypatch.setattr(candidates, "_build_tile", lambda *a: {"sites": [], "tx": []})
    candidates.tile_sites(tile)
    assert not prepare.due(tile)
    later = time.time() + 60
    os.utime(store / "meta.json", (later, later))
    assert prepare.due(tile)


def test_rebuild_replaces_a_fresh_tile_and_coarse_ones_last_a_day(monkeypatch, tmp_path):
    monkeypatch.setattr(osm, "ROOT", tmp_path)
    tile = (46.25, 12.25, 46.5, 12.5)
    answers = iter([{"sites": [], "tx": []}, {"sites": [], "tx": [], "coarse": True}])
    monkeypatch.setattr(candidates, "_build_tile", lambda *a: next(answers))
    candidates.tile_sites(tile)
    assert "coarse" not in candidates.tile_sites(tile)
    assert candidates.tile_sites(tile, rebuild=True)["coarse"]
    age = time.time() - candidates._cache_path(tile, "mountain_hiking").stat().st_mtime
    assert round(age / 86400) == candidates.SITES_MAX_AGE_DAYS - 1


def test_replacing_keeps_the_old_file_on_failure(tmp_path):
    p = tmp_path / "x.json"
    p.write_text("old")
    with pytest.raises(ValueError):
        with files.replacing(p) as tmp:
            tmp.write_text("half")
            raise ValueError
    assert p.read_text() == "old" and list(tmp_path.iterdir()) == [p]


def test_fine_terrain_gap_is_remembered_in_a_new_cache(monkeypatch, tmp_path):
    import urllib.error

    def missing(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 404, "Not Found", None, None)

    monkeypatch.setattr(dem, "FINE_CACHE", tmp_path / "dem_fine")
    monkeypatch.setattr(dem, "FINE_MIN_ZOOM", 12)
    monkeypatch.setattr(dem.urllib.request, "urlopen", missing)
    dem._fine_tile.cache_clear()
    with pytest.raises(urllib.error.HTTPError):     # nothing at the coarsest zoom either
        dem._fine_tile(13, 4, 4)
    assert [p.name for p in (tmp_path / "dem_fine").iterdir()] == ["13_4_4.missing"]
    dem._fine_tile.cache_clear()


def test_ready_tiles_are_the_ones_a_calculation_finds(monkeypatch, tmp_path):
    monkeypatch.setattr(osm, "ROOT", tmp_path)
    assert tilestore.ready_tiles(tmp_path) == {}                   # no folder yet
    monkeypatch.setattr(candidates, "_build_tile", lambda *a: {"sites": [], "tx": []})
    tiles = [(46.25, 12.25, 46.5, 12.5), (41.0, -8.5, 41.25, -8.25)]
    for t in tiles:
        candidates.tile_sites(t)
    candidates.tile_sites(tiles[0], "hiking")
    folder = candidates._cache_path(tiles[0], "hiking").parent
    (folder / "46.50_12.25_hiking.json.1a2b3c4d.part").touch()      # being written
    assert tilestore.ready_tiles(tmp_path) == {"mountain_hiking": ["41.00_-8.50", "46.25_12.25"], "hiking": ["46.25_12.25"]}
    old = time.time() - (candidates.SITES_MAX_AGE_DAYS + 1) * 86400
    os.utime(candidates._cache_path(tiles[0], "hiking"), (old, old))
    assert "hiking" not in tilestore.ready_tiles(tmp_path)         # expired: prepared again when asked
