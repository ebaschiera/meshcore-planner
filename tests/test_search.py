import numpy as np

from mcplan.access import _car_ok, tobler_kmh
from mcplan.search import _in_sector


def test_sector_simple_and_wrapping():
    assert _in_sector(270, [180, 360])
    assert not _in_sector(90, [180, 360])
    assert _in_sector(10, [300, 30]) and not _in_sector(200, [300, 30])


def test_tobler_peak_speed_slightly_downhill():
    v = tobler_kmh(np.array([-0.05, 0.0, 0.3]))
    assert abs(v[0] - 6.0) < 1e-9 and v[1] < v[0] and v[2] < 2.5


def test_car_access_rejects_explicit_restrictions():
    assert not _car_ok({"highway": "primary", "access": "private"})
    assert not _car_ok({"highway": "residential", "motor_vehicle": "no"})
    assert not _car_ok({"highway": "service", "access": "agricultural"})
    assert not _car_ok({"highway": "service", "service": "parking_aisle"})


def test_car_access_accepts_public_roads_and_explicit_tracks():
    assert _car_ok({"highway": "primary"})
    assert _car_ok({"highway": "service"})
    assert _car_ok({"highway": "track", "motor_vehicle": "permissive"})
    assert not _car_ok({"highway": "track"})


def test_connected_backbone_drops_islands(monkeypatch):
    from types import SimpleNamespace
    from mcplan import search

    def node(key, lat, lon, proven=False):
        return search.Node(key, key, lat, lon, "backbone", None, info={"proven": proven})

    seed, near, chained, island = (node("seed", 46.0, 12.0, True), node("near", 46.2, 12.0),
                                   node("chain", 46.4, 12.0), node("island", 46.8, 11.9))
    good = {frozenset(("seed", "near"))}            # only seed-near has a predicted link

    def fake_links(pairs, workers=4):
        out = {}
        for a, b in pairs:
            m = 20.0 if frozenset((a.key, b.key)) in good else -5.0
            out[(a.key, b.key)] = out[(b.key, a.key)] = SimpleNamespace(margin_db={"bull": m})
        return out

    monkeypatch.setattr(search, "compute_links", fake_links)
    monkeypatch.setattr(search, "observed_pairs", lambda: {frozenset(("near", "chain"))})
    kept, dropped = search.connected_backbone([seed, near, chained, island], 60, log=lambda m: None)
    assert {n.key for n in kept} == {"seed", "near", "chain"}
    assert [n.key for n in dropped] == ["island"]
    assert near.info["reach"]["how"] == "predicted" and near.info["reach"]["via"] == "seed"
    assert chained.info["reach"] == {"how": "observed", "via": "near", "via_name": "near",
                                     "km": chained.info["reach"]["km"], "depth": 2}
    assert island.info["reach"] is None


def test_connected_backbone_rejects_predicted_link_below_required_margin(monkeypatch):
    from types import SimpleNamespace
    from mcplan import search

    def node(key, lon, proven=False):
        return search.Node(key, key, 46.0, lon, "backbone", None, info={"proven": proven})

    seed, marginal = node("seed", 12.0, True), node("marginal", 12.1)

    def fake_links(pairs, workers=4):
        return {(a.key, b.key): SimpleNamespace(margin_db={"bull": 5.0})
                for a, b in pairs} | {(b.key, a.key): SimpleNamespace(margin_db={"bull": 5.0})
                                      for a, b in pairs}

    monkeypatch.setattr(search, "compute_links", fake_links)
    monkeypatch.setattr(search, "observed_pairs", lambda: set())
    kept, dropped = search.connected_backbone([seed, marginal], 60, log=lambda m: None,
                                              min_margin_db=10)
    assert kept == [seed]
    assert dropped == [marginal]


def test_predicted_hops_to_proven_counts_only_model_edges():
    from mcplan import search

    def node(key, reach):
        return search.Node(key, key, 46, 12, "backbone", None, info={"reach": reach})

    seed = node("seed", {"how": "proven"})
    observed = node("observed", {"how": "observed", "via": "seed"})
    predicted = node("predicted", {"how": "predicted", "via": "observed"})
    predicted2 = node("predicted2", {"how": "predicted", "via": "predicted"})
    nodes = {n.key: n for n in (seed, observed, predicted, predicted2)}
    assert search.predicted_hops_to_proven(observed, nodes) == 0
    assert search.predicted_hops_to_proven(predicted2, nodes) == 2
