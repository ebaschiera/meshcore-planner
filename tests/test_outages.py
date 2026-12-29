"""Outside services out of order: the old data stay in use and bad answers never enter the cache."""
import io
import json
import os
import time
import urllib.error

import numpy as np
import pytest
from fastapi import HTTPException

from mcplan import candidates, dem, landcover, nodes, report, search, webapp
from mcplan.files import Unavailable

from starlette.requests import Request

REQUEST = Request({"type": "http", "method": "GET", "headers": [], "client": ("127.0.0.1", 1)})

HTML = b"<html>maintenance</html>"
REP = {"public_key": "aa" * 32, "type": 2, "adv_name": "R", "adv_lat": 46.0, "adv_lon": 12.0,
       "updated_date": "2026-12-25T00:00:00Z"}
DOWN = urllib.error.URLError("down")


@pytest.fixture
def net(monkeypatch):
    """The answer of every service (bytes or an exception), and the calls made."""
    state = {"answer": DOWN, "calls": 0}

    def urlopen(req, timeout):
        state["calls"] += 1
        if isinstance(state["answer"], Exception):
            raise state["answer"]
        return io.BytesIO(state["answer"])
    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    return state


@pytest.fixture
def node_map(tmp_path, monkeypatch):
    monkeypatch.setattr(nodes, "CACHE", tmp_path / "nodes.json")
    monkeypatch.setattr(nodes, "_index", None)
    monkeypatch.setattr(nodes, "_failed", (float("-inf"), ""))

    def write(raw, age_h):
        nodes.CACHE.write_bytes(raw)
        os.utime(nodes.CACHE, (time.time() - age_h * 3600,) * 2)
    return write


BAD = [DOWN, HTML, b'{"error": "db"}', b"[]", b'[{"error": "db"}]', b"[1]"]


@pytest.mark.parametrize("answer", BAD)
def test_old_map_is_used_when_the_service_is_down(net, node_map, answer):
    old = json.dumps([REP]).encode()
    node_map(old, 72)
    net["answer"] = answer
    assert len(nodes.repeater_index()) == len(nodes.repeater_index()) == 1
    assert net["calls"] == 1 and nodes.CACHE.read_bytes() == old
    age, reason = nodes.outage()
    assert round(age) == 72 and reason
    assert "3 giorni" in search._map_stale(age) and "30 ore" in search._map_stale(30)


def test_map_is_asked_again_later_and_the_warning_ends(net, node_map, monkeypatch):
    node_map(json.dumps([REP]).encode(), 72)
    nodes.repeater_index()
    net["answer"] = json.dumps([REP, {**REP, "public_key": "bb" * 32}]).encode()
    monkeypatch.setattr(nodes, "_failed", (time.time() - nodes.RETRY_S - 1, "down"))
    assert len(nodes.repeater_index()) == 2 and nodes.outage() is None
    nodes.repeater_index()
    assert net["calls"] == 2


def test_bad_copy_saved_in_the_past_is_replaced(net, node_map):
    node_map(HTML, 1)
    net["answer"] = json.dumps([REP]).encode()
    assert len(nodes.repeater_index()) == 1


def test_without_any_copy_the_error_is_clear(net, node_map):
    with pytest.raises(Unavailable, match="Mappa dei repeater"):
        nodes.repeater_index()
    assert net["calls"] == 1 and nodes.outage() is None
    with pytest.raises(HTTPException) as e:
        webapp.repeaters(45, 11, 46, 12)
    assert e.value.status_code == 503 and "Mappa" in e.value.detail


def test_bad_fine_tile_is_not_kept(net, tmp_path, monkeypatch):
    from PIL import Image
    monkeypatch.setattr(dem, "FINE_CACHE", tmp_path)
    dem._fine_tile.cache_clear()
    net["answer"] = HTML
    with pytest.raises(OSError):
        dem._fine_tile(13, 1, 1)
    assert not list(tmp_path.iterdir())
    (tmp_path / "13_1_1.webp").write_bytes(HTML)          # saved before answers were checked
    buf = io.BytesIO()
    Image.new("RGB", (512, 512), (128, 100, 0)).save(buf, "WEBP", lossless=True)
    net["answer"] = buf.getvalue()
    assert np.all(dem._fine_tile(13, 1, 1) == 100)
    assert (tmp_path / "13_1_1.webp").read_bytes() == buf.getvalue()
    dem._fine_tile.cache_clear()


def test_bad_terrain_tile_is_not_kept(net, tmp_path, monkeypatch):
    monkeypatch.setattr(dem, "CACHE", tmp_path)
    net["answer"] = HTML
    with pytest.raises(Unavailable, match="Copernicus"):
        dem._tile_path(46, 12)
    assert not list(tmp_path.iterdir())


def test_land_cover_down_is_a_clear_error(tmp_path, monkeypatch):
    monkeypatch.setattr(landcover, "CACHE", tmp_path)
    monkeypatch.setattr(landcover, "URL", str(tmp_path / "none_{tile}.tif"))
    landcover._window.cache_clear()
    with pytest.raises(Unavailable, match="WorldCover"):
        landcover._window((46.0, 12.0, 46.1, 12.1))
    assert not list(tmp_path.iterdir())


def test_new_area_without_terrain_says_what_is_ready(monkeypatch, tmp_path):
    monkeypatch.setattr(candidates.osm, "ROOT", tmp_path)

    def fail(*a, **k):
        raise Unavailable("Copernicus giù")
    monkeypatch.setattr(candidates, "tile_sites", fail)
    with pytest.raises(RuntimeError, match="Copernicus giù.*0 su 1"):
        candidates.build(None, tiles=[(46.0, 12.0, 46.25, 12.25)])


def test_map_library_does_not_come_from_a_cdn(tmp_path):
    page = webapp.index(REQUEST, user=webapp.auth.LOCAL)
    assert "cdnjs" not in page
    for ext, kind in (("js", "javascript"), ("css", "css")):
        assert f"/leaflet-1.9.4.{ext}" in page
        r = webapp.leaflet(ext)
        assert r.path.is_file() and kind in r.media_type
    js = (webapp.WEB / "leaflet-1.9.4.js").read_text()
    html = report.render({"title": "x"}, tmp_path / "r.html").read_text()
    assert "cdnjs" not in html and js in html
    old = webapp._own_leaflet(f"<p>a</p>{webapp.CDN_LEAFLET}<p>b</p>")
    assert "cdnjs" not in old and js in old and old.endswith("<p>b</p>")
