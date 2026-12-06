import pytest

from mcplan import rf


def _el(lat, lon, **tags):
    return {"type": "node", "id": 1, "lat": lat, "lon": lon, "tags": tags}


def test_classify_by_declared_services():
    assert rf.classify({"man_made": "mast", "communication:television": "yes"}) == "high"
    assert rf.classify({"man_made": "mast", "communication:mobile_phone_1": "yes"}) == "high"
    assert rf.classify({"man_made": "tower", "tower:type": "broadcast"}) == "high"
    assert rf.classify({"man_made": "mast", "communication:microwave": "yes"}) == "low"
    assert rf.classify({"man_made": "mast", "communication:microwave": "yes",
                        "communication:lte": "yes"}) == "high"
    assert rf.classify({"man_made": "mast", "communication:television": "no"}) == "unknown"
    assert rf.classify({"man_made": "tower", "tower:type": "communication"}) == "unknown"


def test_only_transmitting_structures_are_kept():
    feats = [_el(46.0, 12.0, man_made="mast"),
             _el(46.0, 12.1, man_made="tower", **{"tower:type": "bell_tower"}),
             _el(46.0, 12.2, natural="peak"),
             {"type": "way", "id": 2, "center": {"lat": 46.1, "lon": 12.0},
              "tags": {"man_made": "communications_tower", "name": "Torre"}}]
    txs = rf.transmitters(feats)
    assert [(t.lat, t.lon, t.cls) for t in txs] == [(46.0, 12.0, "unknown"), (46.1, 12.0, "unknown")]
    assert txs[1].label == "Torre (uso sconosciuto)"


def test_manual_entries_override_nearby_osm_and_add_new_sites():
    feats = [_el(46.42416, 12.04347, man_made="tower", **{"tower:type": "communication"})]
    txs = rf.transmitters(feats, [{"lat": 46.42420, "lon": 12.04350, "note": "foto"},
                                  {"lat": 46.5, "lon": 12.0, "class": "low"}])
    assert [(t.cls, t.source, t.label) for t in txs] == [("high", "manual", "foto"),
                                                        ("low", "manual", "solo ponti radio")]
    with pytest.raises(ValueError, match="non valida"):
        rf.transmitters([], [{"lat": 46, "lon": 12, "class": "boh"}])


def test_nearest_ignores_microwave_links():
    txs = [rf.Transmitter(46.0, 12.0, "low", "ponte", "osm"),
           rf.Transmitter(46.001, 12.0, "high", "TV", "osm"),
           rf.Transmitter(46.003, 12.0, "high", "GSM", "osm"),
           rf.Transmitter(46.0, 12.002, "unknown", "?", "osm")]
    near = rf.nearest(46.0, 12.0, txs)
    assert set(near) == {"high", "unknown"}
    assert near["high"] == (111, "TV")
    assert near["unknown"][0] == 154


def test_risk_uses_class_radius_and_filter():
    near = {"high": (193.0, "Fertazza"), "unknown": (120.0, "?")}
    r = rf.risk(near, {}, filtered=False)
    assert (r["m"], r["class"], r["radius_m"]) == (120.0, "unknown", 150.0)
    assert rf.risk({"high": (193.0, "Fertazza")}, {"high_radius_m": 150}, False) is None
    assert rf.risk(near, {}, filtered=True) is None
    assert rf.risk({"high": (20.0, "x")}, {}, filtered=True)["radius_m"] == 50.0
    assert rf.risk({}, {}, False) is None
