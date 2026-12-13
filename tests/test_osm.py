import os
import time
from io import BytesIO

import pytest

from mcplan import osm, osm_local


def test_query_falls_back_on_partial_response_and_caches_success(monkeypatch, tmp_path):
    monkeypatch.setattr(osm, "CACHE", tmp_path)
    calls = []
    messages = []

    def fetch(request, timeout):
        calls.append(request.full_url)
        if len(calls) == 1:
            return BytesIO(b'{"elements":[],"remark":"runtime error"}')
        return BytesIO(b'{"elements":[{"id":1}]}')

    monkeypatch.setattr(osm.urllib.request, "urlopen", fetch)
    for _ in range(2):
        assert osm.query("out;", bbox=(46, 12, 47, 13), log=messages.append) == {"elements": [{"id": 1}]}
    assert calls == [osm.EUROPE_ENDPOINT, osm.ENDPOINTS[0]]
    assert any("runtime error" in message for message in messages)


def test_european_endpoint_first_anywhere_in_europe(monkeypatch, tmp_path):
    monkeypatch.setattr(osm, "CACHE", tmp_path)
    calls = []

    def fetch(request, timeout):
        calls.append(request.full_url)
        return BytesIO(b'{"elements":[{"id":1}]}')

    monkeypatch.setattr(osm.urllib.request, "urlopen", fetch)
    osm.query("out; // linz", bbox=(48.25, 14.25, 48.5, 14.5))
    osm.query("out; // oslo", bbox=(59.9, 10.7, 60.0, 10.8))
    osm.query("out; // svalbard", bbox=(78.0, 15.0, 78.2, 15.4))
    assert calls == [osm.EUROPE_ENDPOINT, osm.EUROPE_ENDPOINT, osm.ENDPOINTS[0]]


def _refuse(request, timeout):
    raise OSError("down")


def test_expired_cache_is_used_when_overpass_is_down(monkeypatch, tmp_path):
    monkeypatch.setattr(osm, "CACHE", tmp_path)
    monkeypatch.setattr(osm, "_refused_at", float("-inf"))
    monkeypatch.setattr(osm, "_stale_at", float("-inf"))
    monkeypatch.setattr(osm.urllib.request, "urlopen", lambda r, timeout: BytesIO(b'{"elements":[{"id":1}]}'))
    for q in ("a", "b"):
        osm.query(q)
    for p in tmp_path.glob("*.json"):
        os.utime(p, (time.time() - 40 * 86400,) * 2)
    calls, messages = [], []
    monkeypatch.setattr(osm.urllib.request, "urlopen", lambda r, timeout: calls.append(r) or _refuse(r, timeout))
    assert not osm.used_stale(time.time())
    assert osm.query("a", log=messages.append) == {"elements": [{"id": 1}]}
    assert "40 giorni" in messages[-1] and osm.used_stale(time.time())
    n = len(calls)
    assert osm.query("b") == {"elements": [{"id": 1}]}
    assert len(calls) == n            # no second round of timeouts
    with pytest.raises(RuntimeError, match="non disponibili"):
        osm.query("never asked")


def test_sites_built_on_expired_data_are_soon_rebuilt(monkeypatch, tmp_path):
    from mcplan import candidates as cand

    monkeypatch.setattr(osm, "ROOT", tmp_path)
    monkeypatch.setattr(cand, "_build_tile", lambda *a: {"sites": [], "tx": []})
    for stale, days in ((False, 0), (True, cand.SITES_MAX_AGE_DAYS - 1)):
        monkeypatch.setattr(osm, "_stale_at", time.time() if stale else float("-inf"))
        tile = (46.0, 12.0 + stale, 46.25, 12.25 + stale)
        cand.tile_sites(tile)
        path = cand._cache_path(tile, "mountain_hiking")
        assert cand._fresh(path)
        assert round((time.time() - path.stat().st_mtime) / 86400) == days


OSM_XML = """<?xml version='1.0' encoding='UTF-8'?>
<osm version="0.6" generator="test">
  <node id="1" version="1" lat="46.1" lon="12.1"/>
  <node id="2" version="1" lat="46.2" lon="12.2"/>
  <node id="3" version="1" lat="46.1" lon="12.6"/>
  <node id="4" version="1" lat="46.15" lon="12.15"><tag k="natural" v="peak"/><tag k="name" v="Cima"/></node>
  <node id="5" version="1" lat="46.15" lon="12.16"><tag k="natural" v="tree"/></node>
  <node id="6" version="1" lat="46.1002" lon="12.1004"/>
  <way id="10" version="1"><nd ref="1"/><nd ref="2"/><tag k="highway" v="path"/><tag k="sac_scale" v="hiking"/></way>
  <way id="11" version="1"><nd ref="1"/><nd ref="3"/><tag k="highway" v="track"/></way>
  <way id="12" version="1"><nd ref="1"/><nd ref="2"/><tag k="highway" v="motorway"/></way>
  <way id="13" version="1"><nd ref="1"/><nd ref="6"/><tag k="tourism" v="alpine_hut"/></way>
  <way id="14" version="1"><nd ref="1"/><nd ref="2"/><nd ref="3"/><nd ref="1"/></way>
  <node id="30" version="1" lat="46.24" lon="12.7"/><node id="31" version="1" lat="46.24" lon="13.05"/>
  <node id="32" version="1" lat="46.55" lon="13.05"/><node id="33" version="1" lat="46.55" lon="12.7"/>
  <way id="15" version="1"><nd ref="30"/><nd ref="31"/><nd ref="32"/></way>
  <way id="16" version="1"><nd ref="32"/><nd ref="33"/><nd ref="30"/><tag k="boundary" v="protected_area"/></way>
  <relation id="20" version="1"><member type="way" ref="14" role="outer"/><member type="way" ref="99" role="outer"/>
    <tag k="boundary" v="protected_area"/><tag k="name" v="Parco"/></relation>
  <relation id="21" version="1"><member type="way" ref="15" role="outer"/><member type="way" ref="16" role="outer"/>
    <tag k="boundary" v="national_park"/></relation>
</osm>"""
POLY = "x\n1\n 11.9 45.9\n 13.1 45.9\n 13.1 46.6\n 11.9 46.6\n 11.9 45.9\nEND\nEND\n"


def test_local_store_answers_like_overpass_and_only_inside_its_area(monkeypatch, tmp_path):
    pytest.importorskip("osmium")
    (tmp_path / "x.osm").write_text(OSM_XML)
    (tmp_path / "x.poly").write_text(POLY)
    osm_local.build([(tmp_path / "x.osm", tmp_path / "x.poly")], log=lambda m: None, workers=1)
    monkeypatch.setattr(osm, "query", lambda *a, **k: {"elements": ["overpass"]})

    tile = (46.0, 12.0, 46.25, 12.25)
    els = osm._ways_tile(tile)["elements"]
    assert {e["id"]: (e["lat"], e["lon"]) for e in els if e["type"] == "node"} == {
        1: (46.1, 12.1), 2: (46.2, 12.2), 3: (46.1, 12.6)}
    assert {e["id"]: (e["nodes"], e["tags"]["highway"]) for e in els if e["type"] == "way"} == {
        10: ([1, 2], "path"), 11: ([1, 3], "track")}
    # a way is also in the tiles it crosses without a node inside
    assert [e["id"] for e in osm._ways_tile((46.0, 12.25, 46.25, 12.5))["elements"] if e["type"] == "way"] == [11]
    assert osm._ways_tile((46.25, 12.0, 46.5, 12.25)) == {"elements": []}

    feats = {(e["type"], e["id"]): e for e in osm.candidate_features((46.05, 12.05, 46.16, 12.2))}
    assert set(feats) == {("node", 4), ("way", 13)}
    assert feats["way", 13]["center"] == {"lat": 46.1001, "lon": 12.1002}
    assert osm.candidate_features((46.11, 12.11, 46.14, 12.2)) == []

    (park,) = osm.protected_areas(tile)
    assert park["tags"]["name"] == "Parco"
    assert [(m["ref"], m["role"], len(m["geometry"])) for m in park["members"]] == [(14, "outer", 4)]
    # also where a tile lies wholly inside an area, away from its boundary
    assert [a["id"] for a in osm.protected_areas((46.25, 12.75, 46.5, 13.0))] == [21]

    outside = (46.5, 12.0, 46.75, 12.25)        # only partly inside the area
    assert osm._ways_tile(outside) == {"elements": ["overpass"]}
    assert osm.candidate_features(outside) == ["overpass"]


def test_poly_holes():
    area = osm_local.parse_poly(POLY[:-4] + "!2\n 12.2 46.1\n 12.4 46.1\n 12.4 46.3\n 12.2 46.3\nEND\nEND\n")
    assert area.area == pytest.approx(1.2 * 0.7 - 0.04)


def _ring(*pts):
    return [{"lat": a, "lon": b} for a, b in pts]


def test_area_of_a_relation_split_over_several_ways():
    sq = lambda a, b: _ring((a, a), (a, b), (b, b), (b, a), (a, a))
    members = [{"type": "way", "role": "outer", "geometry": _ring((0, 0), (0, 10), (10, 10))},
               {"type": "way", "role": "outer", "geometry": _ring((0, 0), (10, 0), (10, 10))},
               {"type": "way", "role": "inner", "geometry": sq(2, 8)},
               {"type": "way", "role": "outer", "geometry": sq(4, 6)},      # an island in the hole
               {"type": "node", "role": "label", "lat": 1, "lon": 1}]
    area = osm_local.area_polygon({"type": "relation", "members": members})
    assert area.area == pytest.approx(100 - 36 + 4)
    # half a ring is not an area, neither as a relation nor as a way
    assert osm_local.area_polygon({"type": "relation", "members": members[:1]}) is None
    assert osm_local.area_polygon({"type": "way", "geometry": members[0]["geometry"]}) is None
    assert osm_local.area_polygon({"type": "way", "geometry": sq(0, 2)}).area == pytest.approx(4)
    assert osm_local.area_polygon({"type": "relation", "tags": {}}) is None


def test_overpass_asks_for_the_geometry_of_protected_relations(monkeypatch):
    asked = []
    monkeypatch.setattr(osm, "query", lambda q, **k: asked.append(q) or {"elements": []})
    osm.protected_areas((46.0, 12.0, 46.25, 12.25))
    assert asked[0].endswith("out geom;") and "is_in(46.125,12.125)" in asked[0]
