from datetime import datetime, timedelta, timezone

import numpy as np

from mcplan.access import _car_ok, tobler_kmh
from mcplan.observed import BOT_TZ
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

    def fake_links(pairs, workers=4, full=False, reject_below=None):
        out = {}
        for a, b in pairs:
            m = 20.0 if frozenset((a.key, b.key)) in good else -5.0
            out[(a.key, b.key)] = out[(b.key, a.key)] = search.Link(m, 0.0, 1.0)
        return out

    monkeypatch.setattr(search, "compute_links", fake_links)
    monkeypatch.setattr(search, "observed_pairs", lambda *_: {frozenset(("near", "chain"))})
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

    def fake_links(pairs, workers=4, full=False, reject_below=None):
        return {(a.key, b.key): search.Link(5.0, 0.0, 1.0)
                for a, b in pairs} | {(b.key, a.key): search.Link(5.0, 0.0, 1.0)
                                      for a, b in pairs}

    monkeypatch.setattr(search, "compute_links", fake_links)
    monkeypatch.setattr(search, "observed_pairs", lambda *_: set())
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

    # weak = below the strong threshold, or with no recorded margin
    predicted.info["reach"]["margin"] = 35.0
    assert search.weak_predicted_hops(predicted, nodes, strong_db=30) == 0
    assert search.weak_predicted_hops(predicted2, nodes, strong_db=30) == 1
    predicted2.info["reach"]["margin"] = 12.0
    assert search.weak_predicted_hops(predicted2, nodes, strong_db=30) == 1
    assert search.weak_predicted_hops(predicted2, nodes, strong_db=40) == 2


def test_weak_predicted_anchor_costs_a_new_node():
    from types import SimpleNamespace
    from mcplan import search

    def node(key, role, reach=None):
        site = SimpleNamespace(walk_min=30) if role == "new" else None
        return search.Node(key, key, 46, 12, role, None, site=site, info={"reach": reach})

    seed = node("seed", "backbone", {"how": "proven"})
    presumed = node("presumed", "backbone", {"how": "predicted", "via": "seed", "margin": 14.0})
    n1, n2, target = node("n1", "new"), node("n2", "new"), node("target", "target")
    by_key = {n.key: n for n in (seed, presumed)}
    L = {k: search.Link(20.0, 0.0, 1.0)
         for k in (("presumed", "n1"), ("n1", "target"), ("seed", "n2"), ("n2", "n1"))}
    one_presumed = [presumed, n1, target]
    two_verified = [seed, n2, n1, target]

    s1, _ = search.chain_score(one_presumed, L, by_key)
    s2, _ = search.chain_score(two_verified, L, by_key)
    assert (s1.cost, s1.weak_predicted, s1.new) == (2, 1, 1)
    assert (s2.cost, s2.weak_predicted, s2.new) == (2, 0, 2)
    assert s2 < s1                     # same cost: the verified anchor wins

    presumed.info["reach"]["margin"] = 32.0      # strong predicted hop: no extra node
    s1, _ = search.chain_score(one_presumed, L, by_key)
    assert (s1.cost, s1.weak_predicted, s1.predicted) == (1, 0, 1)
    assert s1 < s2

    presumed.info["reach"]["margin"] = 14.0      # cost 0: back to counting new nodes only
    s1, _ = search.chain_score(one_presumed, L, by_key, predicted_cost=0)
    s2, _ = search.chain_score(two_verified, L, by_key, predicted_cost=0)
    assert s1 < s2
    s1, _ = search.chain_score(one_presumed, L, by_key, predicted_strong_db=10)
    assert s1.weak_predicted == 0


def _two_point_cfg(**source):
    hw = {"h_agl": 3, "tx_dbm": 22, "ant_dbi": 2, "loss_db": 0.5}
    return {
        "source": {"name": "Partenza", "lat": 46, "lon": 12, "h_agl": 5, "hardware": "local", **source},
        "target": {"name": "Arrivo", "lat": 46, "lon": 12.2, "h_agl": 3, "hardware": "local"},
        "hardware": {"local": hw, "existing": hw, "p1pro": hw},
        "gap": {"bbox": [45.9, 11.9, 46.1, 12.3]},
        "constraints": {"max_link_km": 60, "max_new_nodes": 2, "max_sac": "hiking",
                        "max_walk_min": 120, "max_offtrail_m": 150},
    }


def _fake_network(monkeypatch, repeaters, margins, observed=(), sites=None):
    """search.run without network: map repeaters, link margins by key pair (default 5 dB), bot pairs."""
    from types import SimpleNamespace
    from mcplan import dem, search

    calls = {"sites": 0}

    def build(*a, **kw):
        calls["sites"] += 1
        return sites or []

    monkeypatch.setattr(search.nodes_mod, "repeaters", lambda *a, **kw: [dict(r) for r in repeaters])
    monkeypatch.setattr(search, "bot_activity", lambda *_: {})
    monkeypatch.setattr(search, "observed_pairs", lambda *_: {frozenset(p) for p in observed})
    monkeypatch.setattr(search.cand_mod, "build", build)
    monkeypatch.setattr(dem, "elevation", lambda *a: [])

    def fake_links(pairs, workers=4, full=False, reject_below=None):
        out = {}
        for a, b in pairs:
            margin = margins.get(frozenset((a.key, b.key)), 5)
            out[(a.key, b.key)] = out[(b.key, a.key)] = search.Link(margin, search._km(a, b), 1.0)
        return out

    monkeypatch.setattr(search, "compute_links", fake_links)
    return calls


def _rep(key, name, lon, lat=46.0, freshness="active"):
    return {"public_key": key + "00000000", "adv_name": name, "adv_lat": lat, "adv_lon": lon,
            "freshness": freshness, "last_heard": "2026-12-07T10:00:00Z"}


def test_explicit_source_reaches_the_target_through_the_existing_network(monkeypatch):
    from mcplan import search

    reps = [_rep("aaaaaaaa", "Relay", 12.1)]
    calls = _fake_network(monkeypatch, reps, {frozenset(("source", "aaaaaaaa")): 15,
                                              frozenset(("aaaaaaaa", "target")): 15})
    best, _, (_, backbone, _, new, _, coverage), _ = search.run(_two_point_cfg(), log=lambda _: None)
    score, _, chain, alts = best[0]
    assert alts == []
    assert [n.key for n in chain] == ["aaaaaaaa", "target"]
    assert chain[0].role == "backbone" and chain[0].info["reach"]["via"] == "source"
    assert chain[0].info["reach"]["endpoint"] is True          # the departure's own link
    assert backbone[0].station.h_agl == 5
    assert score.cost == 0 and score.predicted == 0
    # already connected with no weak hop: no new-site search at all
    assert coverage["covered"] and coverage["solid"] and not coverage["searched"]
    assert calls["sites"] == 0 and new == []

    cfg = _two_point_cfg(sector_deg=[180, 360])                # the relay is east of the departure
    best, _, (_, backbone, reusable, _, _, coverage), _ = search.run(cfg, log=lambda _: None)
    assert best == [] and not coverage["covered"] and calls["sites"] == 1
    assert [n.key for n in backbone] == ["source"]
    # not reached from the departure, but it reaches the arrival: part of the arrival's network
    assert reusable == [] and [(n.key, n.role) for n in coverage["bnet"]] == [("aaaaaaaa", "bnet")]
    assert coverage["gap"] == {"a": "Partenza", "b": "Relay", "km": coverage["gap"]["km"]}


def _site(sid, lat, lon):
    from types import SimpleNamespace
    return SimpleNamespace(id=sid, lat=lat, lon=lon, kind="peak", walk_min=30, offtrail_m=0, approach={}, tree_frac=0,
                           rf_near={}, protected=[], infra_m=5000, label=lambda: sid)


def test_chain_bridges_the_two_networks(monkeypatch):
    from mcplan import search

    # departure -> A1 (observed side) ... gap ... B2 -> B1 -> arrival (companion at the end)
    reps = [_rep("a1a1a1a1", "A1", 12.05), _rep("b2b2b2b2", "B2", 12.35), _rep("b1b1b1b1", "B1", 12.42)]
    margins = {frozenset(("source", "a1a1a1a1")): 25, frozenset(("b1b1b1b1", "target")): 20,
               frozenset(("a1a1a1a1", "n1")): 18, frozenset(("n1", "b2b2b2b2")): 16}
    calls = _fake_network(monkeypatch, reps, margins, observed=[("b2b2b2b2", "b1b1b1b1")],
                          sites=[_site("n1", 46.0, 12.2)])
    cfg = _two_point_cfg()
    cfg["target"].update(lon=12.48, hardware="companion")
    cfg["gap"] = {"bbox": [45.9, 11.9, 46.1, 12.6], "auto": {"pad_km": 10}}
    best, _, (target, backbone, reusable, new, _, coverage), _ = search.run(cfg, log=lambda _: None)
    assert not coverage["covered"] and calls["sites"] == 1
    assert {n.key for n in coverage["bnet"]} == {"b1b1b1b1", "b2b2b2b2"}
    assert coverage["gap"]["a"] == "A1" and coverage["gap"]["b"] == "B2"
    # the area for new sites is the corridor between the closest repeaters, widened by 10 km
    s, w, n, e = cfg["gap"]["bbox"]
    assert s < 46.0 < n and w <= 12.05 - 0.12 and e >= 12.35 + 0.12 and e < 12.6
    score, hops, chain, _ = best[0]
    assert [x.key for x in chain] == ["a1a1a1a1", "n1", "b2b2b2b2", "b1b1b1b1", "target"]
    assert [x.role for x in chain] == ["backbone", "new", "bnet", "bnet", "target"]
    # B2-B1 seen by the bot (5 dB predicted): counts as the 10 dB floor, not a weak hop
    assert score.new == 1 and score.weak_predicted == 0 and -score.neg_worst == 10


def test_weak_hop_in_the_arrival_network_counts_as_a_node():
    from types import SimpleNamespace
    from mcplan import search

    def node(key, role, **info):
        site = SimpleNamespace(walk_min=30) if role == "new" else None
        return search.Node(key, key, 46, 12, role, None, site=site, info=info)

    hook = node("hook", "backbone", reach={"how": "proven"})
    target = node("target", "target", reach_b={"how": "proven"})
    exit_ = node("exit", "bnet", reach_b={"how": "predicted", "via": "target", "margin": 14.0, "endpoint": True})
    far = node("far", "bnet", reach_b={"how": "predicted", "via": "exit", "margin": 14.0})
    n1 = node("n1", "new")
    by_key = {n.key: n for n in (hook, target, exit_, far)}
    L = {k: search.Link(20.0, 0.0, 1.0)
         for k in (("hook", "n1"), ("n1", "far"), ("far", "exit"), ("exit", "target"), ("n1", "exit"))}
    s_far, _ = search.chain_score([hook, n1, far, exit_, target], L, by_key)
    s_near, _ = search.chain_score([hook, n1, exit_, target], L, by_key)
    # the companion's own link is not a network hop; far -> exit is a weak predicted one
    assert (s_near.cost, s_near.predicted) == (1, 0)
    assert (s_far.cost, s_far.weak_predicted, s_far.predicted) == (2, 1, 1)


def test_ribbon_follows_the_segment_and_covers_its_tiles():
    from types import SimpleNamespace
    from mcplan import search

    a, b = SimpleNamespace(lat=46.0, lon=12.0), SimpleNamespace(lat=46.2, lon=12.3)
    tiles, keep, (s, w, n, e) = search.ribbon(a, b, 10)
    assert s <= 46.0 - 0.089 and n >= 46.2 + 0.089 and w <= 12.0 - 0.12 and e >= 12.3 + 0.12
    assert keep(46.1, 12.15) and keep(46.0, 11.9) and not keep(46.0, 12.3) and not keep(46.25, 12.0)
    # a long diagonal: the band, not the box around it (which would be ~4 times larger here)
    far = SimpleNamespace(lat=48.5, lon=15.5)
    tiles, keep, (s, w, n, e) = search.ribbon(a, far, 30)
    box_tiles = (n - s) * (e - w) / 0.25 ** 2
    assert len(tiles) < box_tiles / 2.5
    assert keep(47.25, 13.75) and not keep(48.4, 12.1)
    # every point of the band lies in a listed tile
    import random
    rnd = random.Random(1)
    inside = 0
    for _ in range(3000):
        la, lo = s + rnd.random() * (n - s), w + rnd.random() * (e - w)
        if keep(la, lo):
            inside += 1
            assert any(t[0] <= la < t[2] and t[1] <= lo < t[3] for t in tiles)
    assert inside > 300


def test_sites_are_cached_per_tile_and_filtered_per_scenario(monkeypatch, tmp_path):
    from mcplan import candidates as cand, osm

    monkeypatch.setattr(osm, "ROOT", tmp_path)
    built = []

    def fake_build_tile(tile, max_sac, log):
        built.append(tile)
        lat, lon = tile[0] + 0.1, tile[1] + 0.1
        site = {"id": f"n{tile[0]}_{tile[1]}", "name": "Cima", "kind": "peak", "lat": lat, "lon": lon,
                "ele": 2000.0, "walk_min": 60.0, "climb_m": 400.0, "offtrail_m": 0.0,
                "winter_lift_km": float("inf"), "protected": [], "tags": {}, "landcover": 30,
                "tree_frac": 0.0, "infra_m": float("inf"), "summit_cross": False}
        dem = dict(site, id=f"d{tile[0]}_{tile[1]}", kind="dem_point", lat=lat + 0.05)
        tx = [{"lat": lat, "lon": lon + 0.002, "tags": {"man_made": "mast", "communication:mobile_phone": "yes"}}]
        return {"sites": [site, dem], "tx": tx}

    monkeypatch.setattr(cand, "_build_tile", fake_build_tile)
    bbox = (46.0, 12.0, 46.5, 12.25)
    log = []
    sites = cand.build(bbox, with_dem_points=False, log=log.append)
    assert len(built) == 2 and [x.kind for x in sites] == ["peak", "peak"]
    assert any("primo calcolo in questa zona: 2 riquadri da preparare" in m for m in log)
    assert all(x.rf_near["high"][0] < 200 for x in sites)          # the OSM mast next to it
    assert sites[0].winter_lift_km == float("inf")                # infinities survive the JSON cache
    # the second call reads the cache; DEM points and a known transmitter are per-scenario choices
    known = [{"lat": 46.1, "lon": 12.1, "class": "unknown", "note": "visto sul posto"}]
    log.clear()
    sites = cand.build(bbox, with_dem_points=True, known_tx=known, log=log.append)
    assert not any("primo calcolo" in m for m in log)
    assert len(built) == 2 and sorted(x.kind for x in sites) == ["dem_point", "dem_point", "peak", "peak"]
    first = next(x for x in sites if x.id == "n46.0_12.0")
    assert first.rf_near["unknown"] == (0, "visto sul posto")
    only = cand.build(None, tiles=[(46.0, 12.0, 46.25, 12.25)], keep=lambda la, lo: la < 46.12)
    assert [x.id for x in only] == ["n46.0_12.0"]
    assert len(built) == 2

    # a tile that cannot be fetched stops the calculation, saying what is already cached
    import pytest

    def refuse(tile, max_sac, log):
        raise RuntimeError("Dati OpenStreetMap non disponibili")

    monkeypatch.setattr(cand, "_build_tile", refuse)
    with pytest.raises(RuntimeError, match="già pronti: 2 su 3"):
        cand.build((46.0, 12.0, 46.75, 12.25))


def test_dem_points_do_not_move_with_the_area(monkeypatch):
    from mcplan import candidates as cand, dem

    def terrain(lat, lon):
        lat, lon = np.asarray(lat, float), np.asarray(lon, float)
        return 1500 + 300 * np.sin(lat * 260) * np.cos(lon * 190) + 80 * np.sin(lat * 900 + lon * 700)

    monkeypatch.setattr(dem, "elevation", terrain)
    a = cand.dem_points((46.00, 12.00, 46.20, 12.25))
    b = cand.dem_points((46.07, 12.09, 46.25, 12.31))
    inner = lambda x: 46.09 < x.lat < 46.18 and 12.12 < x.lon < 12.23      # noqa: E731
    pa, pb = {x.id for x in a if inner(x)}, {x.id for x in b if inner(x)}
    assert len(pa) > 5 and pa == pb


def test_access_box_cuts_ways_at_the_edge(monkeypatch):
    from mcplan import access, dem, osm

    # a road (car) at lon 12.00 and a path east to 12.04; a second path continues to 12.30, outside
    nodes = [(1, 46.1, 12.00), (2, 46.1, 12.01), (3, 46.1, 12.02), (4, 46.1, 12.04), (5, 46.1, 12.30)]
    elements = ([{"type": "node", "id": i, "lat": la, "lon": lo} for i, la, lo in nodes]
                + [{"type": "way", "id": 10, "nodes": [1, 2]}, {"type": "way", "id": 11, "nodes": [2, 3, 4]},
                   {"type": "way", "id": 12, "nodes": [4, 5]},
                   {"type": "way", "id": 10, "tags": {"highway": "residential"}},
                   {"type": "way", "id": 11, "tags": {"highway": "path"}},
                   {"type": "way", "id": 12, "tags": {"highway": "path", "sac_scale": "alpine_hiking"}}])
    # the same ways in two neighbouring tiles (a way crossing a tile edge is in both): kept once
    monkeypatch.setattr(osm, "_ways_tile", lambda tile, log=None: {"elements": elements if tile[0] == 46.0
                                                                   and tile[1] in (12.0, 12.25) else []})
    monkeypatch.setattr(dem, "elevation", lambda lat, lon: np.zeros(np.atleast_1d(lat).shape))
    access._TILES.clear()
    m = access.build_box((46.05, 11.95, 46.15, 12.1), "mountain_hiking")
    assert len(m.lat) == 4                                 # node 5 is outside the box
    near, far = m.query(46.1, 12.02), m.query(46.1, 12.04)
    # walking starts at node 2, the end of the road: 0.03 deg of longitude on the flat
    km = 0.03 * 111.32 * np.cos(np.radians(access.LAT0))
    assert near[0] < far[0] and abs(far[0] - km / access.tobler_kmh(np.array([0.0]))[0] * 60) < 0.1
    m = access.build_box((46.05, 11.95, 46.15, 12.5), "hiking")
    assert len(m.lat) == 4                                 # way 12 too hard: node 5 unreachable
    access._TILES.clear()


def _approach_model(monkeypatch, tags, terrain, max_sac="mountain_hiking"):
    """A road, a path with ``tags[0]`` going east from it and a second one, ``tags[1]``, further on."""
    from mcplan import access, dem, osm

    nodes = [(1, 46.1, 12.000), (2, 46.1, 12.002), (3, 46.1, 12.010), (4, 46.1, 12.011)]
    elements = ([{"type": "node", "id": i, "lat": la, "lon": lo} for i, la, lo in nodes]
                + [{"type": "way", "id": 10, "nodes": [1, 2]}, {"type": "way", "id": 11, "nodes": [2, 3]},
                   {"type": "way", "id": 12, "nodes": [3, 4]},
                   {"type": "way", "id": 10, "tags": {"highway": "residential"}},
                   {"type": "way", "id": 11, "tags": {"highway": "path", **tags[0]}},
                   {"type": "way", "id": 12, "tags": {"highway": "path", **tags[1]}}])
    monkeypatch.setattr(osm, "_ways_tile", lambda tile, log=None: {
        "elements": elements if tile[:2] == (46.0, 12.0) else []})
    for source in ("elevation", "fine_elevation"):
        monkeypatch.setattr(dem, source, lambda lat, lon: terrain(
            np.atleast_1d(np.asarray(lat, float)), np.atleast_1d(np.asarray(lon, float))))
    access._TILES.clear()
    m = access.build_box((46.05, 11.95, 46.15, 12.1), max_sac)
    access._TILES.clear()
    return m


def test_a_harder_trail_left_out_is_reported(monkeypatch):
    from mcplan import access

    flat = lambda lat, lon: np.zeros(lat.shape)      # noqa: E731
    t2, t3 = {"sac_scale": "mountain_hiking"}, {"sac_scale": "demanding_mountain_hiking"}
    # limit T2: the model would leave the trail and walk the last 77 m, where the trail is T3
    m = _approach_model(monkeypatch, (t2, t3), flat)
    ap = m.approach(46.1, 12.011)
    assert (ap["difficulty"], ap["harder"], ap["unknown_m"]) == (1, 2, 0)
    hard = access.hard_access(ap)
    assert not hard["climb"] and "T3" in hard["why"][0]
    assert access.hard_access(m.approach(46.1, 12.010)) is None       # end of the T2 trail
    # limit T3: the same trail is walked, and still reported
    ap = _approach_model(monkeypatch, (t2, t3), flat, "demanding_mountain_hiking").approach(46.1, 12.011)
    assert (ap["difficulty"], ap["harder"]) == (2, None) and access.hard_access(ap)
    # a ferrata mapped as a path is not walked whatever the limit; scale 0 is a T3 trail at least
    ap = _approach_model(monkeypatch, (t2, {"via_ferrata_scale": "4+"}), flat,
                         "demanding_mountain_hiking").approach(46.1, 12.011)
    assert (ap["difficulty"], ap["harder"]) == (1, access.FERRATA) and access.hard_access(ap)["climb"]
    ap = _approach_model(monkeypatch, (t2, {"via_ferrata_scale": "0"}), flat).approach(46.1, 12.011)
    assert (ap["difficulty"], ap["harder"]) == (access.T3, None)
    # nothing tagged: no warning, but the report can say that the difficulty is not known
    ap = _approach_model(monkeypatch, ({}, {}), flat).approach(46.1, 12.011)
    assert ap["difficulty"] is None and ap["unknown_m"] > 600 and access.hard_access(ap) is None


def test_a_wall_at_the_end_of_the_trail_is_reported(monkeypatch):
    from mcplan import access

    site = (46.1, 12.0112)               # ~90 m east of the end of the trail
    m_lon = 111_320 * np.cos(np.radians(46.1))

    def terrain(shape):
        return lambda lat, lon: 1500 + shape((np.asarray(lon) - site[1]) * m_lon,
                                             (np.asarray(lat) - site[0]) * 110_574)

    tower = terrain(lambda x, y: np.clip((60 - np.hypot(x, y)) / 30, 0, 1) * 120)    # walls all around
    meadow = terrain(lambda x, y: x * 0.3)
    # a rock rib between trail and site, 100 m wide: one walks around it
    rib = terrain(lambda x, y: np.clip((15 - np.abs(x + 45)) / 10, 0, 1) * (np.abs(y) < 50) * 80)

    def check(shape):
        ap = _approach_model(monkeypatch, ({}, {"foot": "no"}), shape).approach(*site)
        return ap["tail_deg"], access.hard_access(ap)

    deg, hard = check(tower)
    assert deg > access.CLIMB_DEG and hard["climb"] and "fuori sentiero" in hard["why"][0]
    for shape in (meadow, rib):
        deg, hard = check(shape)
        assert deg < 25 and hard is None
    # a T3 trail up the same tower: the judgement does not depend on the limit set
    site = (46.1, 12.011)
    t3 = {"sac_scale": "demanding_mountain_hiking"}
    ap = _approach_model(monkeypatch, ({}, t3), tower, "demanding_mountain_hiking").approach(*site)
    assert ap["tail_deg"] is None and ap["trail_deg"] > access.CLIMB_DEG and access.hard_access(ap)["climb"]
    ap = _approach_model(monkeypatch, ({}, t3), meadow, "demanding_mountain_hiking").approach(*site)
    assert ap["trail_deg"] < 25 and not access.hard_access(ap)["climb"]
    assert access.hard_access({}) is None                    # a site without these data


def test_fine_terrain_tiles_fall_back_to_the_coarser_zoom(monkeypatch, tmp_path):
    import io
    import urllib.error
    from PIL import Image
    from mcplan import dem

    monkeypatch.setattr(dem, "FINE_CACHE", tmp_path)
    dem._fine_tile.cache_clear()
    asked = []

    def fake(req, timeout):              # 1500 m everywhere, nothing published at the finest zoom
        asked.append(int(req.full_url.split("/")[3]))
        if asked[-1] == dem.FINE_ZOOM:
            raise urllib.error.HTTPError(req.full_url, 404, "", {}, None)
        buf = io.BytesIO()
        Image.new("RGB", (512, 512), ((32768 + 1500) // 256, (32768 + 1500) % 256, 0)).save(buf, "WEBP", lossless=True)
        buf.seek(0)
        return buf

    monkeypatch.setattr(dem.urllib.request, "urlopen", fake)
    assert np.allclose(dem.fine_elevation([46.4, 46.401], [12.06, 12.061]), 1500)
    assert dem.FINE_ZOOM - 1 in asked
    n = len(asked)
    dem._fine_tile.cache_clear()
    dem.fine_elevation(46.4, 12.06)      # all on disk, the missing ones too
    assert len(asked) == n
    dem._fine_tile.cache_clear()


def test_sites_that_need_climbing_lose_at_equal_new_nodes():
    from types import SimpleNamespace
    from mcplan import search

    def score(margin, hard):
        site = SimpleNamespace(walk_min=40, rf_risk=None, not_discreet=[], hard=hard)
        a = search.Node("a", "a", 46, 12, "backbone", None, info={"reach": {"how": "proven"}})
        ch = [a, search.Node("n", "n", 46, 12, "new", None, site=site),
              search.Node("t", "t", 46, 12, "target", None)]
        links = {(x.key, y.key): search.Link(margin, 1.0, 1.0) for x, y in zip(ch, ch[1:])}
        return search.chain_score(ch, links, {"a": a})[0]

    climb, steep = {"climb": True, "why": ["x"]}, {"climb": False, "why": ["x"]}
    assert score(12, None) < score(30, climb)            # walkable beats stronger
    assert score(30, steep) < score(12, None)            # a demanding trail is only reported
    assert score(30, climb) < score(5, None)             # but the link has to work first


def test_departure_network_has_no_hop_limit_and_trusts_bot_links(monkeypatch):
    from mcplan import search

    # departure -> r1 (predicted) -> r2 -> r3 -> r4 (seen by the bot, model says no) -> arrival
    reps = [_rep(k * 8, k.upper(), 12.0 + i * 0.04) for i, k in enumerate("bcde", 1)]
    margins = {frozenset(("source", "bbbbbbbb")): 20, frozenset(("eeeeeeee", "target")): 18}
    observed = [("bbbbbbbb", "cccccccc"), ("cccccccc", "dddddddd"), ("dddddddd", "eeeeeeee")]
    calls = _fake_network(monkeypatch, reps, margins, observed)
    cfg = _two_point_cfg()
    cfg["target"]["lon"] = 12.25
    best, _, (_, backbone, _, _, _, coverage), _ = search.run(cfg, log=lambda _: None)
    assert coverage["covered"] and not coverage["searched"] and calls["sites"] == 0
    score, _, chain, _ = best[0]
    assert [n.key for n in chain] == ["eeeeeeee", "target"]
    assert chain[0].info["reach"]["depth"] == 4 and score.weak_predicted == 0


def test_weak_predicted_network_hop_still_searches_new_sites(monkeypatch):
    from mcplan import search

    reps = [_rep("bbbbbbbb", "B", 12.05), _rep("cccccccc", "C", 12.12)]
    margins = {frozenset(("source", "bbbbbbbb")): 20, frozenset(("bbbbbbbb", "cccccccc")): 14,
               frozenset(("cccccccc", "target")): 18}
    calls = _fake_network(monkeypatch, reps, margins)
    best, _, (*_, coverage), _ = search.run(_two_point_cfg(), log=lambda _: None)
    assert coverage["covered"] and not coverage["solid"] and coverage["searched"]
    assert calls["sites"] == 1
    assert best[0][0].weak_predicted == 1


def test_repeater_endpoints_come_from_the_map(monkeypatch):
    from mcplan import search

    reps = [_rep("abcd1234", "Monte A", 12.0), _rep("bbbbbbbb", "Mid", 12.1),
            _rep("cdef5678", "Rifugio B", 12.2)]
    # every link predicted at 5 dB: only the bot's adjacency connects the two mapped endpoints
    calls = _fake_network(monkeypatch, reps, {},
                          observed=[("abcd1234", "bbbbbbbb"), ("bbbbbbbb", "cdef5678")])
    cfg = _two_point_cfg()
    cfg["source"] = {"repeater": "abcd12"}
    cfg["target"] = {"repeater": "CDEF5678", "name": "Arrivo"}
    best, _, (target, backbone, *_ , coverage), _ = search.run(cfg, log=lambda _: None)
    assert backbone[0].key == "source" and backbone[0].name == "Monte A"
    assert backbone[0].info["proven_src"] == ["utente"]
    assert target.name == "Arrivo" and (target.lat, target.lon) == (46.0, 12.2)
    assert target.info["endpoint"] == "repeater"
    assert [n.key for n in backbone] == ["source", "bbbbbbbb"]      # endpoints are not relays
    assert coverage["solid"] and calls["sites"] == 0
    score, hops, chain, _ = best[0]
    assert [n.key for n in chain] == ["bbbbbbbb", "target"]
    assert hops[0].margin_db["bull"] == 5 and -score.neg_worst == 10   # observed: counts as the floor

    cfg["source"] = {"repeater": "ffff"}
    import pytest
    with pytest.raises(ValueError, match="non trovato"):
        search.run(cfg, log=lambda _: None)


def test_point_without_hardware_is_a_low_companion():
    from mcplan import search

    cfg = {"target": {"name": "B", "lat": 46.0, "lon": 12.0}, "hardware": {}}
    t = search._endpoint(cfg, "target")
    assert t.info["endpoint"] == "companion"
    assert t.station.h_agl == 1.5 and t.station.clutter_r_m == 0.0


def test_chain_score_breaks_shared_bottleneck_ties_on_remaining_hops():
    from types import SimpleNamespace
    from mcplan import search

    def node(key, role, walk=40):
        site = SimpleNamespace(walk_min=walk) if role == "new" else None
        return search.Node(key, key, 46, 12, role, None, site=site, info={"reach": {"how": "proven"}})

    far, near = node("far", "backbone"), node("near", "backbone")
    col, mast, thule = node("col", "new"), node("mast", "new"), node("thule", "target")
    margins = {("far", "col"): 21.9, ("near", "col"): 29.2, ("col", "mast"): 18.0,
               ("mast", "thule"): 40.0}
    L = {k: search.Link(m, 0.0, 1.0) for k, m in margins.items()}
    by_key = {n.key: n for n in (far, near)}
    s_far, _ = search.chain_score([far, col, mast, thule], L, by_key)
    s_near, hops = search.chain_score([near, col, mast, thule], L, by_key)
    worst = s_far._fields.index("neg_worst")
    assert s_far[:worst] == s_near[:worst]  # same bottleneck: tie up to the worst margin
    assert s_near < s_far
    assert len(hops) == 3

    # the bot's evidence on the anchor comes before the remaining margins
    far.info.update(bot_paths=60, bot_days=12, bot_recent=True)
    near.info.update(bot_paths=4, bot_days=4, bot_recent=True)
    s_far, _ = search.chain_score([far, col, mast, thule], L, by_key)
    s_near, _ = search.chain_score([near, col, mast, thule], L, by_key)
    assert s_far < s_near
    near.info.update(bot_paths=30, bot_days=8)   # both well observed: the stronger hop wins again
    s_near, _ = search.chain_score([near, col, mast, thule], L, by_key)
    assert s_near < s_far
    far.info.update(bot_recent=False)             # far went silent: its old evidence no longer counts
    near.info.update(bot_paths=30, bot_days=8)
    far.info.update(bot_paths=60, bot_days=12)
    near.info.update(bot_recent=False)
    s_far, _ = search.chain_score([far, col, mast, thule], L, by_key)
    s_near, _ = search.chain_score([near, col, mast, thule], L, by_key)
    assert s_near < s_far                         # both silent: back to the remaining margins


def test_bot_verifies_only_regularly_observed_repeaters(monkeypatch):
    """A repeater seen once as a hop (an island bridged by a rare long link) is not a seed."""
    from mcplan import search

    hw = {"h_agl": 3, "tx_dbm": 22, "ant_dbi": 2, "loss_db": 0.5}
    cfg = {
        "target": {"name": "Arrivo", "lat": 46, "lon": 12.2, "h_agl": 3, "hardware": "local"},
        "hardware": {"local": hw, "existing": hw},
        "backbone": {"bbox": [45.5, 11.5, 46.9, 12.6], "freshness": ["active"], "proven": ["Lista"]},
        "gap": {"bbox": [45.9, 11.9, 46.1, 12.3]},
        "constraints": {"max_link_km": 60, "max_new_nodes": 2, "max_sac": "hiking",
                        "max_walk_min": 120, "max_offtrail_m": 150},
    }
    reps = [{"public_key": f"{k}0000000000", "adv_name": name, "adv_lat": 46.5, "adv_lon": 12,
             "freshness": "active"} for k, name in (("aa", "Lista 1"), ("bb", "Regolare"),
                                                    ("cc", "Visto una volta"), ("dd", "Mai visto"))]
    monkeypatch.setattr(search.nodes_mod, "repeaters", lambda *a, **kw: reps)
    monkeypatch.setattr(search.cand_mod, "build", lambda *a, **kw: [])
    recent = datetime.now(timezone.utc).astimezone(BOT_TZ).replace(tzinfo=None) - timedelta(days=1)
    monkeypatch.setattr(search, "bot_activity", lambda *_: {"bb000000": (5, 3, recent.isoformat()),
                                                         "cc000000": (1, 1, recent.isoformat())})
    _, backbone, _, _ = search.load_nodes(cfg)
    src = {n.name: n.info["proven_src"] for n in backbone}
    assert src == {"Lista 1": ["lista"], "Regolare": ["bot"], "Visto una volta": [], "Mai visto": []}
    assert {n.name: n.info["bot_paths"] for n in backbone}["Visto una volta"] == 1


def test_bot_evidence_expires_after_seven_silent_days(monkeypatch):
    """A repeater the bot heard regularly but not in the last 7 days is no longer verified."""
    from mcplan import search

    hw = {"h_agl": 3, "tx_dbm": 22, "ant_dbi": 2, "loss_db": 0.5}
    cfg = {
        "target": {"name": "Arrivo", "lat": 46, "lon": 12.2, "h_agl": 3, "hardware": "local"},
        "hardware": {"local": hw, "existing": hw},
        "backbone": {"bbox": [45.5, 11.5, 46.9, 12.6], "freshness": ["active"], "proven": []},
        "gap": {"bbox": [45.9, 11.9, 46.1, 12.3]},
        "constraints": {"max_link_km": 60, "max_new_nodes": 2, "max_sac": "hiking",
                        "max_walk_min": 120, "max_offtrail_m": 150},
    }
    now = datetime.now(timezone.utc)
    map_heard = (now - timedelta(days=4)).isoformat()
    reps = [{"public_key": f"{k}0000000000", "adv_name": name, "adv_lat": 46.5, "adv_lon": 12,
             "freshness": "active", "last_heard": map_heard}
            for k, name in (("aa", "Attivo"), ("bb", "Silenzioso"))]
    local = lambda days: (now - timedelta(days=days)).astimezone(BOT_TZ).replace(tzinfo=None).isoformat()
    monkeypatch.setattr(search.nodes_mod, "repeaters", lambda *a, **kw: [dict(r) for r in reps])
    monkeypatch.setattr(search.cand_mod, "build", lambda *a, **kw: [])
    monkeypatch.setattr(search, "bot_activity", lambda *_: {"aa000000": (19, 7, local(1)),
                                                         "bb000000": (19, 7, local(8))})
    _, backbone, _, _ = search.load_nodes(cfg)
    info = {n.name: n.info for n in backbone}
    assert info["Attivo"]["proven_src"] == ["bot"] and "bot_silent_since" not in info["Attivo"]
    assert info["Silenzioso"]["proven_src"] == []
    assert info["Silenzioso"]["bot_silent_since"] == local(8)[:10]
    assert search.anchor_evidence(backbone[1]) == 1
    # freshness uses the most recent of map and bot
    assert info["Attivo"].get("heard_by") == "bot"
    assert info["Silenzioso"]["last_heard"] == map_heard and "heard_by" not in info["Silenzioso"]

    cfg["backbone"]["bot_recent_days"] = 10
    _, backbone, _, _ = search.load_nodes(cfg)
    assert {n.name: n.info["proven_src"] for n in backbone}["Silenzioso"] == ["bot"]


def test_bot_refresh_upgrades_stale_map_freshness():
    from mcplan import search

    now = datetime(2026, 12, 7, 12, tzinfo=timezone.utc)
    stale = {"public_key": "aa", "last_heard": "2026-10-01T00:00:00Z", "freshness": "dormant"}
    fresh = search.bot_refresh(stale, (9, 4, "2026-12-06T10:00:00"), {}, now)
    assert fresh["freshness"] == "active" and fresh["heard_by"] == "bot"
    assert fresh["last_heard"] == "2026-12-06T09:00:00Z"          # bot local time is Europe/Rome
    newer_map = dict(stale, last_heard="2026-12-07T00:00:00Z", freshness="active")
    assert search.bot_refresh(newer_map, (9, 4, "2026-12-06T10:00:00"), {}, now) is newer_map
    assert search.bot_refresh(stale, None, {}, now) is stale


def test_anchor_evidence_classes():
    from mcplan import search

    def node(**info):
        return search.Node("k", "k", 46, 12, "backbone", None, info=info)

    assert search.anchor_evidence(node(bot_paths=5, bot_days=3, bot_recent=True)) == 0
    assert search.anchor_evidence(node(bot_paths=5, bot_days=3, bot_recent=False)) == 1
    assert search.anchor_evidence(node(bot_paths=5, bot_days=3)) == 1
    assert search.anchor_evidence(node(bot_paths=40, bot_days=2, bot_recent=True)) == 1
    assert search.anchor_evidence(node(bot_paths=1, bot_days=1)) == 1
    assert search.anchor_evidence(node()) == 2
    assert search.anchor_evidence(search.Node("s", "s", 46, 12, "source", None)) == 2


def test_chain_score_penalises_new_sites_near_transmitters():
    from types import SimpleNamespace
    from mcplan import search

    def node(key, role, risk=None):
        site = SimpleNamespace(walk_min=40, rf_risk=risk) if role == "new" else None
        return search.Node(key, key, 46, 12, role, None, site=site, info={"reach": {"how": "proven"}})

    hook, target = node("hook", "backbone"), node("t", "target")
    mast = node("mast", "new", risk={"m": 0, "class": "high"})
    peak = node("peak", "new")
    L = {("hook", "mast"): 30.0, ("mast", "t"): 40.0, ("hook", "peak"): 16.6, ("peak", "t"): 20.0}
    L = {k: search.Link(m, 0.0, 1.0) for k, m in L.items()}
    s_mast, _ = search.chain_score([hook, mast, target], L, {"hook": hook})
    s_peak, _ = search.chain_score([hook, peak, target], L, {"hook": hook})
    assert (s_mast.rf_risk, s_peak.rf_risk) == (1, 0)
    assert s_peak < s_mast                  # weaker but clean chain ranks first
    L[("peak", "t")] = search.Link(5.0, 0.0, 1.0)
    s_peak, _ = search.chain_score([hook, peak, target], L, {"hook": hook})
    assert s_mast < s_peak                  # ... but not if it drops to a worse verdict class


def test_known_transmitters_file(tmp_path):
    from mcplan import search

    f = tmp_path / "tx.toml"
    f.write_text('[[transmitter]]\nlat = 46.4\nlon = 12.0\nclass = "high"\nnote = "foto"\n')
    assert search.known_transmitters(f) == [{"lat": 46.4, "lon": 12.0, "class": "high", "note": "foto"}]
    assert search.known_transmitters(tmp_path / "missing.toml") == []


def test_discreet_issues_and_preference():
    from types import SimpleNamespace
    from mcplan import search

    disc = {"kinds": ["peak", "dem_point"], "exclude_protected": True, "min_infra_m": 300}
    site = lambda **kw: SimpleNamespace(**{"kind": "peak", "protected": [], "infra_m": 1000.0, **kw})
    assert search.discreet_issues(site(), disc) == []
    assert search.discreet_issues(site(kind="alpine_hut", infra_m=0.0), disc) == ["struttura esistente"]
    assert search.discreet_issues(site(infra_m=120.0, protected=["Parco"]), disc) == [
        "area protetta", "a 120 m da rifugi, impianti o tralicci"]

    def node(key, role, issues=()):
        s = SimpleNamespace(walk_min=40, rf_risk=None, not_discreet=list(issues)) if role == "new" else None
        return search.Node(key, key, 46, 12, role, None, site=s, info={"reach": {"how": "proven"}})

    hook, target = node("hook", "backbone"), node("t", "target")
    hut, peak = node("hut", "new", ["struttura esistente"]), node("peak", "new")
    L = {("hook", "hut"): 30.0, ("hut", "t"): 40.0, ("hook", "peak"): 16.6, ("peak", "t"): 20.0}
    L = {k: search.Link(m, 0.0, 1.0) for k, m in L.items()}
    s_hut, _ = search.chain_score([hook, hut, target], L, {"hook": hook})
    s_peak, _ = search.chain_score([hook, peak, target], L, {"hook": hook})
    assert s_peak < s_hut
    s_hut, _ = search.chain_score([hook, hut, target], L, {"hook": hook}, prefer_discreet=False)
    s_peak, _ = search.chain_score([hook, peak, target], L, {"hook": hook}, prefer_discreet=False)
    assert s_hut < s_peak


def _graph(n_relays, seed, p_link=0.25, roles=("new", "new", "dormant"), spread=0.2, maxkm=None):
    """Random relay graph for find_chains: hidden usable links, anchors and target links precomputed.
    Nodes in a ``spread`` x ``spread`` degree square; with ``maxkm`` no link longer than that is usable."""
    import random
    from types import SimpleNamespace
    from mcplan import search

    rnd = random.Random(seed)

    def node(key, role):
        return search.Node(key, key, 46 + rnd.random() * spread, 12 + rnd.random() * spread, role, None)

    anchors = [node(f"a{i}", "backbone") for i in range(3)]
    relays = [node(f"r{i}", rnd.choice(roles)) for i in range(n_relays)]
    target = node("target", "target")
    good = {frozenset((a.key, b.key)) for i, a in enumerate(anchors + relays + [target])
            for b in (anchors + relays + [target])[i + 1:]
            if rnd.random() < p_link and (maxkm is None or search._km(a, b) <= maxkm)}
    asked = []

    def links(pairs):
        out = {}
        for a, b in pairs:
            asked.append(frozenset((a.key, b.key)))
            r = search.Link(20.0 if frozenset((a.key, b.key)) in good else -5.0, 0.0, 1.0)
            out[(a.key, b.key)] = out[(b.key, a.key)] = r
        return out

    L = links([(target, n) for n in anchors + relays] + [(a, n) for a in anchors for n in relays])
    asked.clear()
    return anchors, relays, target, L, links, good, asked


def _brute_force(anchors, relays, target, good, max_new, max_relays):
    import itertools
    out = set()
    for a in anchors:
        if frozenset((a.key, target.key)) in good:
            out.add((a.key, target.key))
    for k in range(1, max_relays + 1):
        for seq in itertools.permutations(relays, k):
            if sum(n.role == "new" for n in seq) > max_new:
                continue
            ch = list(seq) + [target]
            if not all(frozenset((x.key, y.key)) in good for x, y in zip(ch, ch[1:])):
                continue
            for a in anchors:
                if frozenset((a.key, seq[0].key)) in good:
                    out.add(tuple(n.key for n in [a] + ch))
    return out


def test_find_chains_matches_brute_force():
    from mcplan import search

    for seed in range(12):
        for max_new, max_relays in ((2, 2), (2, 3), (3, 3), (3, 4), (1, 4)):
            anchors, relays, target, L, links, good, asked = _graph(9, seed)
            chains = search.find_chains(anchors, relays, target, L, 10.0, max_new=max_new,
                                        max_relays=max_relays, maxkm=60, links=links, log=lambda m: None)
            got = {tuple(n.key for n in ch) for ch in chains}
            assert len(got) == len(chains)          # no duplicates
            assert got == _brute_force(anchors, relays, target, good, max_new, max_relays), \
                (seed, max_new, max_relays)

    # a cheaper but longer path found after a node was expanded must still reach its links
    # (seed 166: a0 -> new -> new -> dormant -> dormant -> target was missed before relabelling)
    anchors, relays, target, L, links, good, _ = _graph(8, 166, p_link=0.15, roles=("new", "dormant"))
    chains = search.find_chains(anchors, relays, target, L, 10.0, max_new=2, max_relays=4, maxkm=60,
                                links=links, log=lambda m: None)
    assert {tuple(n.key for n in ch) for ch in chains} == _brute_force(anchors, relays, target, good, 2, 4)


def test_find_chains_is_lazy_and_respects_the_new_node_budget():
    from mcplan import search

    anchors, relays, target, L, links, good, asked = _graph(40, 3, p_link=0.08)
    search.find_chains(anchors, relays, target, L, 10.0, max_new=2, max_relays=2, maxkm=60,
                       links=links, log=lambda m: None)
    hooked = {n.key for n in relays if any(frozenset((a.key, n.key)) in good for a in anchors)}
    sees = {n.key for n in relays if frozenset((n.key, target.key)) in good}
    # two relays: only hooked x sees-target pairs are computed, as in the old search
    assert all(p & hooked and p & sees for p in asked)
    assert len(set(asked)) == len(asked)

    asked.clear()
    search.find_chains(anchors, relays, target, L, 10.0, max_new=3, max_relays=3, maxkm=60,
                       links=links, log=lambda m: None)
    assert 0 < len(set(asked)) < 40 * 39 // 2   # far fewer than every relay pair


def test_hop_bounds_never_exceed_the_real_need():
    import random
    from collections import deque
    from mcplan import search

    positive = 0
    for seed in range(20):
        rnd = random.Random(seed)
        maxkm = 25.0
        nodes = [search.Node(f"n{i}", "", 46 + rnd.random(), 12 + rnd.random(),
                             rnd.choice(["new", "new", "dormant", "existing"]), None) for i in range(40)]
        ends = [search.Node(f"e{i}", "", 46 + rnd.random(), 12 + rnd.random(), "target", None)
                for i in range(2)]
        lb = search.hop_bounds(ends, nodes, nodes, maxkm)
        positive += sum(b.new > 0 for b in lb.values()) + sum(b.relays > 0 for b in lb.values())
        allx = nodes + ends
        nbr = {x.key: [y for y in allx if y is not x and search._km(x, y) <= maxkm] for x in allx}
        end_keys = {e.key for e in ends}
        for x in nodes:
            # real need over the graph of hops within maxkm: new nodes after x, relays after x
            best_new, todo = {x.key: 0}, deque([x])
            while todo:
                u = todo.popleft()
                for v in nbr[u.key]:
                    c = best_new[u.key] + (v.role == "new" and v.key not in end_keys)
                    if v.key not in best_new or c < best_new[v.key]:
                        best_new[v.key] = c
                        if v.key not in end_keys:
                            todo.append(v)
            hops, seen, todo = {x.key: 0}, {x.key}, deque([x])
            while todo:
                u = todo.popleft()
                for v in nbr[u.key]:
                    if v.key not in seen and u.key not in end_keys:
                        seen.add(v.key)
                        hops[v.key] = hops[u.key] + 1
                        todo.append(v)
            need_new = min((best_new[e] for e in end_keys if e in best_new), default=None)
            need_rel = min((hops[e] - 1 for e in end_keys if e in hops), default=None)
            if need_new is not None:
                assert lb[x.key].new <= need_new and lb[x.key].relays <= need_rel, (seed, x.key)
    assert positive > 100                   # the bounds do prune
    assert search.hop_bounds([], nodes, nodes[:1], 25)[nodes[0].key].new >= search.UNREACHABLE


def test_find_chains_skips_pairs_out_of_geometric_reach():
    from mcplan import search

    asked_with, asked_without = 0, 0
    for seed in range(25):
        for max_new, max_relays in ((2, 3), (3, 4)):
            anchors, relays, target, L, links, good, asked = _graph(10, seed, p_link=0.6, spread=0.8,
                                                                    maxkm=25)
            chains = search.find_chains(anchors, relays, target, dict(L), 10.0, max_new=max_new,
                                        max_relays=max_relays, maxkm=25, links=links, log=lambda m: None)
            assert ({tuple(n.key for n in ch) for ch in chains}
                    == _brute_force(anchors, relays, target, good, max_new, max_relays)), (seed, max_new)
            asked_with += len(asked)
            asked.clear()
            zero = {n.key: search.Bound(0, 0) for n in relays}
            search.find_chains(anchors, relays, target, dict(L), 10.0, max_new=max_new,
                               max_relays=max_relays, maxkm=25, links=links, log=lambda m: None,
                               bounds=(zero, zero))
            asked_without += len(asked)
    assert asked_with < 0.8 * asked_without


def test_quick_link_check_is_an_upper_bound_of_the_margin(monkeypatch):
    import math
    import random
    from mcplan import dem, link

    rnd = random.Random(4)
    bumps = [(46 + rnd.random() * 0.5, 12 + rnd.random() * 0.5, rnd.uniform(50, 900), rnd.uniform(0.002, 0.03))
             for _ in range(60)]

    def terrain(lat, lon):
        lat, lon = np.atleast_1d(np.asarray(lat, float)), np.atleast_1d(np.asarray(lon, float))
        z = 400 + 30 * np.sin(lat * 900) * np.cos(lon * 700)
        for la, lo, h, r in bumps:
            z = z + h * np.exp(-((lat - la) ** 2 + (lon - lo) ** 2) / r ** 2)
        return z

    monkeypatch.setattr(dem, "elevation", terrain)
    link.local_max.cache_clear()
    try:
        d, z, lats, _ = dem.profile(46.1, 12.1, 46.4, 12.4, 30.0)
        dc, zc, latc, _ = dem.profile(46.1, 12.1, 46.4, 12.4, 30.0, stride=7)
        idx = [int(round(x)) for x in dc / d[1]]
        assert idx[0] == 0 and idx[-1] == len(d) - 1 and len(dc) < len(d) / 6
        assert np.allclose(dc, d[idx], rtol=0, atol=1e-6) and np.allclose(zc, z[idx], rtol=0, atol=1e-9)
        below = 0
        for _ in range(300):
            a = link.Station("a", 46 + rnd.random() * 0.5, 12 + rnd.random() * 0.5, rnd.choice([1.5, 3, 10]),
                             clutter_r_m=rnd.choice([None, 0.0]))
            b = link.Station("b", 46 + rnd.random() * 0.5, 12 + rnd.random() * 0.5, 3)
            full = link.analyze(a, b, with_itm=False).margin_db["bull"]
            quick = link.analyze(a, b, with_itm=False, stride=7).margin_db["bull"]
            assert quick >= full - 1e-6
            below += full < 10
        assert 10 < below < 290          # both kinds of link were tried
    finally:
        link.local_max.cache_clear()


def test_quick_check_decides_like_the_full_link(monkeypatch):
    from types import SimpleNamespace
    from mcplan import search

    quick, full = {}, {}

    def fake_analyze(a, b, radio=None, with_itm=False, stride=1):
        m = (quick if stride > 1 else full)[a.name]
        return SimpleNamespace(margin_db={"bull": m}, dist_km=12.0, min_fresnel_ratio=0.5)

    monkeypatch.setattr(search, "analyze", fake_analyze)

    def pair(name, lon_b=12.2):
        a = search.Node("a", name, 46.0, 12.0, "backbone", SimpleNamespace(name=name))
        b = search.Node("b", name, 46.0, lon_b, "new", SimpleNamespace(name=name))
        return a, b

    quick["low"], full["low"] = 6.0, 2.0
    quick["edge"], full["edge"] = 9.97, 9.0
    quick["high"], full["high"] = 20.0, 14.0
    _, _, r = search._analyze_pair((*pair("low"), 10.0))
    assert r.coarse and r.margin == 6.0                 # upper bound, below the threshold
    _, _, r = search._analyze_pair((*pair("edge"), 10.0))
    assert not r.coarse and r.margin == 9.0             # too close to call: full profile
    _, _, r = search._analyze_pair((*pair("high"), 10.0))
    assert not r.coarse and r.margin == 14.0
    _, _, r = search._analyze_pair((*pair("low"), None))
    assert not r.coarse and r.margin == 2.0             # no threshold: always full
    _, _, r = search._analyze_pair((*pair("low", lon_b=12.01), 10.0))
    assert not r.coarse and r.margin == 2.0             # under 2 km: full


def test_adaptive_budget_stops_after_the_cheapest_chain(monkeypatch):
    from mcplan import search

    # departure (12.0) ... arrival (12.45), hops of at most 20 km: two new nodes (p) at 15 dB, or three
    # (q) at 25 dB, a Pareto alternative with more nodes
    margins = {frozenset(k): m for k, m in (
        (("source", "p1"), 15), (("p1", "p2"), 15), (("p2", "target"), 15),
        (("source", "q1"), 25), (("q1", "q2"), 25), (("q2", "q3"), 25), (("q3", "target"), 25))}
    sites = [_site("p1", 46.0, 12.15), _site("p2", 46.0, 12.30),
             _site("q1", 46.0, 12.1), _site("q2", 46.0, 12.2), _site("q3", 46.0, 12.33)]

    def run(extra):
        _fake_network(monkeypatch, [], margins, sites=sites)
        cfg = _two_point_cfg()
        cfg["target"]["lon"] = 12.45
        cfg["gap"]["bbox"] = [45.9, 11.9, 46.1, 12.6]
        cfg["constraints"].update(max_link_km=20, max_new_nodes=3)
        if extra is not None:
            cfg["search"] = {"extra_new": extra}
        log = []
        best, *_ = search.run(cfg, log=log.append)
        return {tuple(n.key for n in ch) for _, _, ch, _ in best}, log

    p = ("source", "p1", "p2", "target")
    q = ("source", "q1", "q2", "q3", "target")
    full, _ = run(None)
    assert p in full and q in full
    tight, log = run(0)
    assert tight == {p}
    assert any("catene con al massimo 1 nodi nuovi" in m for m in log)      # geometric start
    assert any("la catena più economica ha 2 nodi nuovi, ricerca fino a 2" in m for m in log)
    assert run(1)[0] == full


def test_find_chains_uses_relay_links_already_known():
    from mcplan import search

    def node(key, role, lon):
        return search.Node(key, key, 46, lon, role, None)

    # two existing repeaters whose link was computed for the arrival's network (connected_backbone)
    a, n1, e1, e2, t = (node("a", "backbone", 12.0), node("n1", "new", 12.1), node("e1", "existing", 12.2),
                        node("e2", "existing", 12.3), node("t", "target", 12.4))
    good = {frozenset(p) for p in (("a", "n1"), ("n1", "e1"), ("e1", "e2"), ("e2", "t"))}

    def links(pairs):
        out = {}
        for x, y in pairs:
            m = 20.0 if frozenset((x.key, y.key)) in good else -5.0
            out[(x.key, y.key)] = out[(y.key, x.key)] = search.Link(m, 0.0, 1.0)
        return out

    relays = [n1, e1, e2]
    L = links([(t, n) for n in [a] + relays] + [(a, n) for n in relays] + [(e1, e2)])
    found = search.find_chains([a], relays, t, L, 10.0, max_new=1, max_relays=3, maxkm=60, links=links,
                               log=lambda m: None)
    assert [[n.key for n in ch] for ch in found] == [["a", "n1", "e1", "e2", "t"]]


def test_find_chains_reuses_free_relays_beyond_two_hops():
    from types import SimpleNamespace
    from mcplan import search

    def node(key, role, lon):
        return search.Node(key, key, 46, lon, role, None)

    a = node("a", "backbone", 12.0)
    d, n1, n2 = node("d", "dormant", 12.1), node("n1", "new", 12.2), node("n2", "new", 12.3)
    t = node("t", "target", 12.4)
    good = {("a", "d"), ("d", "n1"), ("n1", "n2"), ("n2", "t")}

    def links(pairs):
        out = {}
        for x, y in pairs:
            m = 20.0 if (x.key, y.key) in good or (y.key, x.key) in good else -5.0
            out[(x.key, y.key)] = out[(y.key, x.key)] = search.Link(m, 0.0, 1.0)
        return out

    relays = [d, n1, n2]
    L = links([(t, n) for n in [a] + relays] + [(a, n) for n in relays])
    kw = dict(maxkm=60, links=links, log=lambda m: None)
    found = search.find_chains([a], relays, t, dict(L), 10.0, max_new=2, max_relays=3, **kw)
    assert [[n.key for n in ch] for ch in found] == [["a", "d", "n1", "n2", "t"]]
    assert search.find_chains([a], relays, t, dict(L), 10.0, max_new=2, max_relays=2, **kw) == []
    assert search.find_chains([a], relays, t, dict(L), 10.0, max_new=1, max_relays=3, **kw) == []


def _fake_backbone_links(margins):
    from mcplan import search

    def links(pairs, workers=4, full=False, reject_below=None):
        out = {}
        for a, b in pairs:
            m = margins.get(frozenset((a.key, b.key)), -5.0)
            out[(a.key, b.key)] = out[(b.key, a.key)] = search.Link(m, 0.0, 1.0)
        return out
    return links


def test_connected_backbone_prefers_fewer_weak_predicted_hops(monkeypatch):
    """A longer path of observed or strong links beats one weak model-only hop."""
    from mcplan import search

    def node(key, lat, proven=False):
        return search.Node(key, key, lat, 12.0, "backbone", None, info={"proven": proven})

    seed, mid, far, strong, end = (node("seed", 46.0, True), node("mid", 46.1), node("far", 46.2),
                                   node("strong", 46.05), node("end", 46.25))
    margins = {frozenset(("seed", "far")): 15.0,           # one weak predicted hop
               frozenset(("seed", "strong")): 35.0,        # strong predicted hops
               frozenset(("strong", "end")): 33.0,
               frozenset(("seed", "end")): 20.0}           # one weak hop, shorter path
    monkeypatch.setattr(search, "compute_links", _fake_backbone_links(margins))
    monkeypatch.setattr(search, "observed_pairs",
                        lambda *_: {frozenset(("seed", "mid")), frozenset(("mid", "far"))})
    kept, dropped = search.connected_backbone([seed, mid, far, strong, end], 60, log=lambda m: None)
    by_key = {n.key: n for n in kept}
    assert dropped == []
    assert far.info["reach"]["how"] == "observed" and far.info["reach"]["via"] == "mid"
    assert far.info["reach"]["depth"] == 2
    assert search.weak_predicted_hops(far, by_key) == 0
    assert end.info["reach"]["via"] == "strong" and end.info["reach"]["margin"] == 33.0
    assert search.weak_predicted_hops(end, by_key) == 0
    assert search.predicted_hops_to_proven(end, by_key) == 2

    # with a stricter strong threshold both paths to "end" have weak hops: the shorter one wins
    kept, _ = search.connected_backbone([seed, mid, far, strong, end], 60, log=lambda m: None,
                                        strong_db=34)
    assert end.info["reach"]["via"] == "seed"


def _score(cost, worst, walk_q=0):
    from mcplan.search import ChainScore
    return ChainScore(cost, 0, 0, 0, 0, int(cost), 0, 0, 0, walk_q, -worst, 0, ())


def test_pareto_front_keeps_tradeoffs_only():
    from mcplan.search import pareto_front

    scores = [_score(1, 12, 4), _score(1, 11, 2), _score(2, 20, 4), _score(2, 11, 4),
              _score(2, 20.3, 4), _score(1, 12.2, 4)]
    relays = [frozenset({k}) for k in "abcdef"]
    # #3 is dominated by #0; #4 and #5 tie with #2 and #0 once rounded to whole dB
    assert pareto_front(scores, relays) == [0, 1, 2]
    relays[2] = relays[0]                       # same relays, other anchor: keep the first
    assert pareto_front(scores, relays) == [0, 1]
    # a site near a transmitter is a trade-off of its own: 15 dB without one is not dominated by
    # 20 dB with one
    relays = [frozenset({k}) for k in "abcdef"]
    scores[3] = _score(2, 15, 4)
    assert pareto_front(scores, relays) == [0, 1, 2]
    scores[2] = scores[2]._replace(rf_risk=1)
    scores[4] = scores[4]._replace(non_discreet=1)
    assert pareto_front(scores, relays) == [0, 1, 2, 3]


def test_redundant_pair_prefers_cost_then_distinct_anchors_then_margin():
    from mcplan.search import redundant_pair

    scores = [_score(1, 15), _score(1, 25), _score(1, 24), _score(2, 30)]
    relays = [frozenset({"x"}), frozenset({"y"}), frozenset({"z"}), frozenset({"w"})]
    anchors = ["B", "A", "A", "A"]
    assert redundant_pair(scores, relays, anchors) == (0, 1)     # distinct anchors beat 24 dB
    anchors[0] = "A"
    assert redundant_pair(scores, relays, anchors) == (1, 2)     # all on one anchor: strongest
    relays[:3] = [frozenset({"x"})] * 3
    assert redundant_pair(scores, relays, anchors) == (1, 3)     # needs a costlier chain
    relays[3] = frozenset({"x", "w"})
    assert redundant_pair(scores, relays, anchors) is None


def test_redundant_pair_matches_brute_force():
    import random
    from mcplan.search import redundant_pair

    rng = random.Random(7)
    for _ in range(400):
        n = rng.randint(1, 25)
        scores = [_score(rng.choice([0, 1, 1, 2, 2, 3]), rng.choice(range(10, 31))) for _ in range(n)]
        relays = [frozenset(rng.sample("abcdefgh", rng.randint(0, 3))) for _ in range(n)]
        anchors = [rng.choice("PQR") for _ in range(n)]
        best = None
        for i in range(n):
            for j in range(i + 1, n):
                if relays[i] & relays[j]:
                    continue
                key = (scores[i].cost + scores[j].cost, anchors[i] == anchors[j],
                       -min(-scores[i].neg_worst, -scores[j].neg_worst))
                best = key if best is None or key < best else best
        got = redundant_pair(scores, relays, anchors)
        if best is None:
            assert got is None
            continue
        i, j = got
        assert not relays[i] & relays[j] and i != j
        assert (scores[i].cost + scores[j].cost, anchors[i] == anchors[j],
                -min(-scores[i].neg_worst, -scores[j].neg_worst)) == best


def test_auto_backbone_area_reaches_the_nearest_verified_repeater(monkeypatch):
    from datetime import datetime, timezone
    import math
    import pytest
    from mcplan import search

    now = datetime(2026, 12, 8, 12, tzinfo=timezone.utc)
    recent = "2026-12-08 10:00:00"
    reps = [_rep("aaaaaaaa", "Lontano", 13.5, lat=45.5), _rep("bbbbbbbb", "Vicino", 12.3, lat=46.3),
            _rep("cccccccc", "Mai sentito", 12.05, lat=46.45)]
    monkeypatch.setattr(search.nodes_mod, "repeaters", lambda *a, **kw: [dict(r) for r in reps])
    target = search.Node("target", "B", 46.5, 12.0, "target", None)
    cfg = {"backbone": {"auto": {"pad_deg": 0.3}, "proven": []}, "gap": {"bbox": [46.4, 11.9, 46.6, 12.1]}}
    activity = {"aaaaaaaa": (9, 4, recent), "bbbbbbbb": (6, 3, recent), "cccccccc": (1, 1, recent)}
    s, w, n, e = search.auto_backbone_bbox(cfg, target, activity, now, 7.0)
    # the box joins the arrival and the nearest *verified* repeater (not the unverified one closer)
    assert s == pytest.approx(46.3 - 0.3) and n == pytest.approx(46.5 + 0.3)
    assert w == pytest.approx(12.0 - 0.3 / math.cos(math.radians(46.4)))
    assert 12.3 < e < 13.5
    cfg["backbone"]["proven"] = ["mai"]                 # a hand-checked name verifies it too
    s, *_ = search.auto_backbone_bbox(cfg, target, activity, now, 7.0)
    assert s == pytest.approx(46.45 - 0.3)              # now the nearest one
    far = search.Node("target", "B", 61.5, 8.5, "target", None)
    with pytest.raises(ValueError, match="oltre 150 km"):
        search.auto_backbone_bbox(cfg, far, activity, now, 7.0)
    with pytest.raises(ValueError, match="Nessun repeater verificato"):
        search.auto_backbone_bbox({"backbone": {"auto": {}}, "gap": cfg["gap"]}, target, {}, now, 7.0)


def _analyzer_act(days, hours_ago=2, now=None):
    from datetime import datetime, timedelta, timezone
    now = now or datetime.now(timezone.utc)
    return {"days": days, "last": (now - timedelta(hours=hours_ago)).isoformat()}


def test_analyzer_verifies_only_far_from_the_bot(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from mcplan import search
    from mcplan.observed import BOT_TZ

    now = datetime.now(timezone.utc)
    recent = (now.astimezone(BOT_TZ).replace(tzinfo=None) - timedelta(days=1)).isoformat()
    reps = [_rep("aaaaaaaa", "Bot", 12.0, lat=46.0),
            _rep("bbbbbbbb", "Vicino al bot", 12.5, lat=46.0),           # ~39 km from "Bot"
            _rep("cccccccc", "Lontano", 16.0, lat=40.0),                 # far south
            _rep("dddddddd", "Lontano ma raro", 16.1, lat=40.0)]
    monkeypatch.setattr(search.nodes_mod, "repeaters", lambda *a, **kw: [dict(r) for r in reps])
    activity = {"aaaaaaaa": (9, 4, recent)}
    an = {"bbbbbbbb": _analyzer_act(5, now=now), "cccccccc": _analyzer_act(3, now=now),
          "dddddddd": _analyzer_act(2, now=now)}
    src = search.verification({"backbone": {}}, activity, an, now, 7.0)
    assert {r["adv_name"]: src(r) for r in reps} == {
        "Bot": ["bot"], "Vicino al bot": [], "Lontano": ["analyzer"], "Lontano ma raro": []}
    # the radius is configurable, and a silent analyzer node does not count
    src = search.verification({"backbone": {"analyzer_min_bot_km": 20}}, activity, an, now, 7.0)
    assert src(reps[1]) == ["analyzer"]
    an["cccccccc"] = _analyzer_act(5, hours_ago=24 * 8, now=now)
    assert search.verification({"backbone": {}}, activity, an, now, 7.0)(reps[2]) == []


def test_auto_backbone_area_uses_the_analyzer_where_the_bot_is_absent(monkeypatch):
    from datetime import datetime, timezone
    import pytest
    from mcplan import search

    now = datetime(2026, 12, 8, 12, tzinfo=timezone.utc)
    reps = [_rep("aaaaaaaa", "Bot", 12.0, lat=46.0), _rep("cccccccc", "Sud", 16.0, lat=40.1)]
    monkeypatch.setattr(search.nodes_mod, "repeaters", lambda *a, **kw: [dict(r) for r in reps])
    target = search.Node("target", "B", 40.0, 16.0, "target", None)
    cfg = {"backbone": {"auto": {"pad_deg": 0.3}, "proven": []}, "gap": {"bbox": [39.9, 15.9, 40.1, 16.1]}}
    activity = {"aaaaaaaa": (9, 4, "2026-12-08 10:00:00")}
    with pytest.raises(ValueError, match="oltre 150 km"):       # only the bot: its network is too far
        search.auto_backbone_bbox(cfg, target, activity, now, 7.0)
    an = {"cccccccc": _analyzer_act(4, now=now)}
    s, w, n, e = search.auto_backbone_bbox(cfg, target, activity, now, 7.0, an_activity=an)
    assert n == pytest.approx(40.1 + 0.3)


def test_load_nodes_labels_analyzer_evidence(monkeypatch):
    from datetime import datetime, timezone
    from mcplan import search

    hw = {"h_agl": 3, "tx_dbm": 22, "ant_dbi": 2, "loss_db": 0.5}
    cfg = {"target": {"name": "Arrivo", "lat": 40.0, "lon": 16.2, "h_agl": 3, "hardware": "local"},
           "hardware": {"local": hw, "existing": hw},
           "backbone": {"bbox": [39.5, 15.5, 40.5, 16.5], "freshness": ["active"], "proven": []},
           "gap": {"bbox": [39.9, 16.1, 40.1, 16.3]},
           "constraints": {"max_link_km": 60, "max_new_nodes": 2, "max_sac": "hiking",
                           "max_walk_min": 120, "max_offtrail_m": 150}}
    reps = [_rep("cccccccc", "Sud", 16.0, lat=40.0), _rep("dddddddd", "Raro", 16.1, lat=40.0)]
    monkeypatch.setattr(search.nodes_mod, "repeaters", lambda *a, **kw: [dict(r) for r in reps])
    monkeypatch.setattr(search.cand_mod, "build", lambda *a, **kw: [])
    monkeypatch.setattr(search, "bot_activity", lambda *_: {})
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(search, "analyzer_activity", lambda *_: {
        "cccccccc": _analyzer_act(4, now=now), "dddddddd": _analyzer_act(1, now=now)})
    _, backbone, _, _ = search.load_nodes(cfg)
    by = {n.name: n for n in backbone}
    assert by["Sud"].info["proven_src"] == ["analyzer"] and by["Sud"].info["analyzer_days"] == 4
    assert by["Raro"].info["proven_src"] == [] and search.anchor_evidence(by["Sud"]) == 0
    cfg["backbone"]["proven_from_analyzer"] = False
    _, backbone, _, _ = search.load_nodes(cfg)
    assert not any(n.info["proven"] for n in backbone)


def test_check_memory_stops_near_the_limit(monkeypatch):
    import pytest
    from mcplan import search

    monkeypatch.setattr(search, "memory_state", lambda: (90, 100))
    with pytest.raises(search.MemoryLimit, match="memoria insufficiente"):
        search.check_memory("prova")
    monkeypatch.setattr(search, "memory_state", lambda: (50, 100))
    search.check_memory("prova")
    monkeypatch.setattr(search, "memory_state", lambda: None)
    search.check_memory("prova")


def test_memory_state_from_environment_counts_this_process(monkeypatch):
    from mcplan import search

    monkeypatch.setenv("MCPLAN_MEM_LIMIT_MB", "100000")
    used, limit = search.memory_state()
    assert limit == 100000 * 2 ** 20 and 10 * 2 ** 20 < used < limit


def test_find_chains_stops_cleanly_on_memory(monkeypatch):
    import pytest
    from mcplan import search

    anchors, relays, target, L, links, _, _ = _graph(8, seed=1, p_link=0.6)
    monkeypatch.setattr(search, "memory_state", lambda: (95, 100))
    with pytest.raises(search.MemoryLimit):
        search.find_chains(anchors, relays, target, L, 10.0, max_new=2, max_relays=3, maxkm=1000,
                           links=links, log=lambda m: None)


def test_full_hops_recomputes_shown_hops_and_alternative_anchors(monkeypatch):
    from mcplan import search

    def node(key):
        return search.Node(key, key, 46, 12, "backbone", None)

    a, a2, r, t = node("a"), node("a2"), node("r"), node("t")
    asked = []

    def fake_links(pairs, workers=4, full=False, reject_below=None):
        assert full
        asked.extend(frozenset((x.key, y.key)) for x, y in pairs)
        return {k: ("full",) + k for x, y in pairs for k in ((x.key, y.key), (y.key, x.key))}

    monkeypatch.setattr(search, "compute_links", fake_links)
    compact = search.Link(12.0, 1.0, 1.0)
    out = search.full_hops([("score", [compact, compact], [a, r, t], [(a2, compact)])])
    assert out == [("score", [("full", "a", "r"), ("full", "r", "t")], [a, r, t],
                    [(a2, ("full", "a2", "r"))])]
    assert sorted(map(sorted, asked)) == [["a", "r"], ["a2", "r"], ["r", "t"]]


def _rich_graph(seed, n_relays=9, n_anchors=3, n_exits=2, p_link=0.35):
    """Random instance with every part of the ranking: presumed anchors, dormant and existing relays,
    new sites near transmitters, not discreet or far to walk, exits with a path to the arrival,
    links seen by the bot."""
    import random
    from types import SimpleNamespace
    from mcplan import search

    rnd = random.Random(seed)

    def node(key, role, info=None, site=None):
        return search.Node(key, key, 46 + rnd.random() * 0.3, 12 + rnd.random() * 0.3, role, None,
                           site=site, info=info or {})

    seed_node = node("seed", "backbone", {"reach": {"how": "proven"}})
    anchors = []
    for i in range(n_anchors):
        if rnd.random() < 0.4:
            reach = {"how": "proven"}
        else:
            reach = {"how": "predicted", "via": "seed", "margin": round(rnd.uniform(10, 40), 1)}
        anchors.append(node(f"a{i}", "backbone", {"reach": reach, "bot_paths": rnd.choice([0, 3, 9]),
                                                  "bot_days": 3, "bot_recent": True}))
    relays = []
    for i in range(n_relays):
        role = rnd.choice(["new", "new", "new", "dormant", "existing"])
        site = None
        if role == "new":
            site = SimpleNamespace(walk_min=rnd.choice([10, 20, 40, 70, 100]),
                                   rf_risk={"m": 100, "label": "tx"} if rnd.random() < 0.2 else None,
                                   not_discreet=["struttura"] if rnd.random() < 0.3 else [],
                                   hard={"climb": rnd.random() < 0.6, "why": []} if rnd.random() < 0.4 else None)
        relays.append(node(f"r{i}", role, site=site))
    target = node("target", "target")
    exits = []
    for i in range(n_exits):
        if rnd.random() < 0.5:
            reach = {"how": "observed", "via": "target"}
        else:
            reach = {"how": "predicted", "via": "target", "margin": round(rnd.uniform(10, 40), 1)}
        exits.append(node(f"x{i}", "bnet", {"reach_b": reach}))
    everyone = [seed_node] + anchors + relays + exits + [target]
    margins = {}
    for i, a in enumerate(everyone):
        for b in everyone[i + 1:]:
            if rnd.random() < p_link:
                margins[frozenset((a.key, b.key))] = round(rnd.uniform(10, 40), 1)
            else:
                margins[frozenset((a.key, b.key))] = round(rnd.uniform(-10, 9.9), 1)
    for x in exits:
        r = x.info["reach_b"]
        margins[frozenset((x.key, "target"))] = r.get("margin", round(rnd.uniform(0, 30), 1))
    observed = {k for k in margins if rnd.random() < 0.08}
    observed |= {frozenset((x.key, "target")) for x in exits if x.info["reach_b"]["how"] == "observed"}

    def links(pairs):
        out = {}
        for a, b in pairs:
            out[(a.key, b.key)] = out[(b.key, a.key)] = search.Link(margins[frozenset((a.key, b.key))],
                                                                   1.0, 1.0)
        return out

    L = links([(t, n) for t in [target] + exits for n in anchors + relays]
              + [(a, n) for a in anchors for n in relays] + [(x, target) for x in exits])
    by_key = {n.key: n for n in [seed_node] + anchors + exits + [target]}
    tails = {x.key: [x, target] for x in exits}
    prefer = rnd.random() < 0.8
    every = links([(a, b) for i, a in enumerate(everyone) for b in everyone[i + 1:]])
    ranker = search.Ranker(every, by_key, prefer, 30.0, rnd.choice([1.0, 0.5]), observed, 10.0, tails)
    return anchors, relays, target, exits, L, links, observed, ranker


def _ranked(chains, target, ranker):
    full = [ch if ch[-1] is target else ch + ranker.tails[ch[-1].key][1:] for ch in chains]
    return sorted((ranker.score(ch)[0], [n.key for n in ch]) for ch in full)


def test_label_search_matches_full_listing_on_random_graphs():
    """The label engine finds the best chain of the full listing on every exact ranking key (up to
    the worst margin) and the same Pareto front of alternatives, on random instances."""
    from mcplan import search

    checked = 0
    for seed in range(400):
        anchors, relays, target, exits, L, links, observed, ranker = _rich_graph(seed)
        max_new, max_relays = seed % 3 + 1, seed % 3 + 2
        kw = dict(max_new=max_new, max_relays=max_relays, maxkm=1000, links=links, log=lambda m: None,
                  observed=observed, exits=exits)
        full = _ranked(search.find_chains(anchors, relays, target, dict(L), 10.0, **kw), target, ranker)
        pool = _ranked(search.find_chains(anchors, relays, target, dict(L), 10.0, ranker=ranker, **kw),
                       target, ranker)
        assert bool(full) == bool(pool), seed
        if not full:
            continue
        checked += 1
        assert {tuple(k) for _, k in pool} <= {tuple(k) for _, k in full}, seed
        assert pool[0][0][:11] == full[0][0][:11], (seed, pool[0], full[0])
        fs, ps = [s for s, _ in full], [s for s, _ in pool]
        crit = lambda scores: {search._criteria(scores[i])
                               for i in search.pareto_front(scores, [frozenset()] * len(scores))}
        assert crit(ps) == crit(fs), seed
    assert checked > 300


def _brute_pareto(starts, nbrs, wt):
    """Pareto set of label vectors over every simple path from the starts, per relay."""
    from mcplan import search
    best: dict[str, list] = {}

    def walk(k, v, seen):
        for j, m in nbrs(k):
            if j in seen:
                continue
            w = wt[j]
            nv = (v[0] + w[0], v[1], v[2] + w[1], v[3], v[4] + w[2], v[5] + w[3], max(v[6], w[4]),
                  max(v[7], -m), v[8] + 1, v[9] + w[5])
            best.setdefault(j, []).append(nv)
            walk(j, nv, seen | {j})

    for k, v in starts:
        walk(k, v, {k})
    return {k: {v for v in vs if not any(search._dominates(u, v) and u != v for u in vs)}
            for k, vs in best.items()}


def test_pareto_labels_equal_brute_force_on_random_graphs():
    import math
    import random
    from mcplan import search

    for seed in range(150):
        rnd = random.Random(seed)
        relays = [f"r{i}" for i in range(8)]
        wt = {k: (int(rnd.random() < 0.2), int(rnd.random() < 0.6), int(rnd.random() < 0.2),
                  int(rnd.random() < 0.3), rnd.choice([0, 1, 3, 5]), int(rnd.random() < 0.2)) for k in relays}
        adj = {k: [] for k in relays + ["a0", "a1"]}
        for i, a in enumerate(relays + ["a0", "a1"]):
            for b in relays[i + 1:] if a in relays else relays:
                if rnd.random() < 0.35:
                    m = round(rnd.uniform(10, 40))
                    adj[a].append((b, m))
                    if a in relays:
                        adj[b].append((a, m))
        starts = [("a0", (0, 0, 0, 0, 0, 0, 0, -math.inf, 0, 0)),
                  ("a1", (0, 1, 0, 2, 0, 0, 0, -math.inf, 0, 0))]
        labels, vecs, _, _ = search._pareto_labels(starts, lambda k: adj[k], wt, 1.0, lambda k, v: True)
        got = {k: {vecs[i] for i in ids} for k, ids in labels.items()}
        assert got == _brute_pareto(starts, lambda k: adj[k], wt), seed


def _bot_db(path, tables, days_ago=0):
    """A bot database holding only ``tables``, with one advert path and one adjacent pair."""
    import sqlite3
    from datetime import datetime, timedelta

    last = (datetime.now() - timedelta(days=days_ago)).isoformat(sep=" ", timespec="seconds")

    con = sqlite3.connect(path)
    if "mesh_connections" in tables:
        con.execute("create table mesh_connections (from_prefix text, to_prefix text, "
                    "observation_count int, first_seen text, last_seen text)")
        con.execute("insert into mesh_connections values ('aaaaaaaa', 'bbbbbbbb', 3, '2026-12-01', '2026-12-07')")
    if "observed_paths" in tables:
        con.execute("create table observed_paths (public_key text, path_hex text, bytes_per_hop int, "
                    "observation_count int, first_seen text, last_seen text, packet_type text)")
        con.execute("insert into observed_paths values ('aaaaaaaa00000000', 'bbbbbbbb', 4, 1, "
                    "'2026-12-01 10:00:00', ?, 'advert')", (last,))
    con.commit()
    con.close()


def _use_bot_db(monkeypatch, path):
    """Point the planner's default bot database to ``path``."""
    from mcplan import negatives, observed, search

    reps = [_rep("aaaaaaaa", "Uno", 12.0), _rep("bbbbbbbb", "Due", 12.1)]
    monkeypatch.setattr(search.nodes_mod, "repeaters", lambda *a, **kw: [dict(r) for r in reps])
    monkeypatch.setattr(observed.edges, "__defaults__", (path, *observed.edges.__defaults__[1:]))
    monkeypatch.setattr(negatives.observations, "__defaults__",
                        (path, *negatives.observations.__defaults__[1:]))


def test_complete_bot_data_gives_no_warning(monkeypatch, tmp_path):
    from mcplan import search

    _bot_db(tmp_path / "bot.db", ("mesh_connections", "observed_paths"))
    _use_bot_db(monkeypatch, tmp_path / "bot.db")
    problems = []
    assert set(search.bot_activity(problems)) == {"aaaaaaaa", "bbbbbbbb"}
    assert search.observed_pairs(problems) == {frozenset(("aaaaaaaa", "bbbbbbbb"))}
    assert problems == []


def test_old_bot_data_is_reported(monkeypatch, tmp_path):
    """In the cloud the bot data are a copy: if it stops coming, the verified network fades away."""
    from mcplan import search

    _bot_db(tmp_path / "bot.db", ("mesh_connections", "observed_paths"), days_ago=4)
    _use_bot_db(monkeypatch, tmp_path / "bot.db")
    problems = []
    assert set(search.bot_activity(problems)) == {"aaaaaaaa", "bbbbbbbb"}
    assert [t for t, _ in problems] == [search.BOT_STALE] and "4 giorni fa" in problems[0][1]


def test_missing_bot_data_is_reported(monkeypatch, tmp_path):
    """A missing table used to change the chains with no sign of it."""
    from mcplan import search

    _bot_db(tmp_path / "partial.db", ("mesh_connections",))
    _use_bot_db(monkeypatch, tmp_path / "partial.db")
    problems = []
    assert search.bot_activity(problems) == {} and search.observed_pairs(problems)
    assert [t for t, _ in problems] == [search.BOT_NO_ACTIVITY]
    assert "observed_paths" in problems[0][1]

    _use_bot_db(monkeypatch, tmp_path / "absent.db")
    problems = []
    assert search.bot_activity(problems) == {} and search.observed_pairs(problems) == set()
    assert [t for t, _ in problems] == [search.BOT_NO_ACTIVITY, search.BOT_NO_PAIRS]
    assert search.bot_activity() == {}                         # still optional for other callers


def test_run_puts_bot_warnings_in_the_log_and_in_the_coverage(monkeypatch):
    from mcplan import search

    reps = [_rep("aaaaaaaa", "Relay", 12.1)]
    margins = {frozenset(("source", "aaaaaaaa")): 15, frozenset(("aaaaaaaa", "target")): 15}
    _fake_network(monkeypatch, reps, margins)
    log = []
    _, _, (*_, coverage), _ = search.run(_two_point_cfg(), log=log.append)
    assert coverage["warnings"] == [] and not any("ATTENZIONE" in str(m) for m in log)

    def no_activity(problems=None):
        search._evidence_problem(problems, search.BOT_NO_ACTIVITY, OSError("gone"))
        return {}

    monkeypatch.setattr(search, "bot_activity", no_activity)
    log = []
    _, _, (*_, coverage), _ = search.run(_two_point_cfg(), log=log.append)
    assert coverage["warnings"] == [search.BOT_NO_ACTIVITY]
    assert sum("ATTENZIONE" in str(m) and "gone" in str(m) for m in log) == 1


def test_link_workers_start_once_per_calculation(monkeypatch):
    from types import SimpleNamespace

    import pytest

    from mcplan import search
    pools = []

    class FakePool:
        def __init__(self, workers, mp_context=None):
            self.closed, self.cancelled = False, False
            pools.append(self)

        def map(self, fn, work, chunksize=1):
            return map(fn, work)

        def shutdown(self, wait=True, cancel_futures=False):
            self.closed, self.cancelled = True, cancel_futures

    def fake_pair(args):
        a, b, _ = args
        if a.key == "boom":
            raise RuntimeError("worker failed")
        return a.key, b.key, search.Link(20.0, 1.0, 1.0)

    monkeypatch.setattr(search, "ProcessPoolExecutor", FakePool)
    monkeypatch.setattr(search, "_analyze_pair", fake_pair)
    monkeypatch.setattr(search, "_pool", None)
    n = {k: SimpleNamespace(key=k) for k in ("a", "b", "c", "boom")}
    search.compute_links([(n["a"], n["b"])])
    search.compute_links([(n["a"], n["c"])])
    assert len(pools) == 1 and not pools[0].closed           # the second call reuses the workers
    search.close_link_pool()
    assert pools[0].closed and search._pool is None
    with pytest.raises(RuntimeError):
        search.compute_links([(n["boom"], n["a"])])
    assert len(pools) == 2 and pools[1].cancelled and search._pool is None
    monkeypatch.setattr(search, "_run", lambda *a: search.compute_links([(n["a"], n["b"])]))
    search.run({})
    assert len(pools) == 3 and pools[2].closed               # run closes them when it ends


def test_dem_points_move_to_open_ground_away_from_buildings(monkeypatch):
    from mcplan import candidates as cand, dem, landcover

    # 10 m land cover: grass, with a shed ~110 x 100 m around the DEM point (on a terrace)
    res, w, n = 1 / 12000, 12.0, 46.02
    arr = np.full((240, 240), 30, np.uint8)
    arr[114:126, 112:128] = landcover.BUILT
    monkeypatch.setattr(landcover, "_window", lambda bbox: (arr, w, n, res))
    lat, lon = n - 120.5 * res, w + 120.5 * res

    def terrain(la, lo):                   # ground rising to the north, a roof 8 m above it on the shed
        la, lo = np.asarray(la, float), np.asarray(lo, float)
        r, c = ((n - la) / res).astype(int), ((lo - w) / res).astype(int)
        return 200 + (la - lat) * 20_000 + np.where((r >= 114) & (r < 126) & (c >= 112) & (c < 128), 8, 0)

    monkeypatch.setattr(dem, "elevation", terrain)
    box = (46.0, 12.0, 46.02, 12.02)
    clear = lambda s: (landcover.around(box, s.lat, s.lon, 30.0)[0] == 30            # noqa: E731
                       and landcover.built_share(box, s.lat, s.lon, cand.BUILT_NEAR_M) <= cand.MAX_BUILT_SHARE)
    dist = lambda s: np.hypot((s.lat - lat) * 110_574,                                 # noqa: E731
                              (s.lon - lon) * 111_320 * np.cos(np.radians(lat)))
    roof = cand.Site("dem_roof", "quota 208", "dem_point", lat, lon, 208.0)
    moved = cand._open_ground(roof, box)
    assert moved is not None and moved.kind == "dem_point" and clear(moved)
    assert dist(moved) <= cand.RELOCATE_M and moved.lat > lat                  # uphill, within reach
    assert moved.id == f"dem{moved.lat:.5f}_{moved.lon:.5f}" and moved.name == f"quota {moved.ele:.0f}"

    # on grass but next to the shed: too much built-up within 100 m, it moves away too
    beside = cand.Site("dem_beside", "quota 201", "dem_point", n - 111.5 * res, lon, 201.0)
    assert landcover.around(box, beside.lat, beside.lon, 30.0)[0] == 30
    away = cand._open_ground(beside, box)
    assert away is not beside and clear(away)

    # a point in open country stays where it is; one inside a town with no field near is dropped
    field = cand.Site("dem_field", "quota 199", "dem_point", n - 60.5 * res, lon, 199.0)
    assert cand._open_ground(field, box) is field
    arr[:] = landcover.BUILT
    assert cand._open_ground(roof, box) is None


def test_observed_pairs_can_ask_for_repeated_and_recent_sightings(monkeypatch):
    from mcplan import observed, search

    def edge(a, b, obs, last):
        return {"a": {"public_key": a * 8}, "b": {"public_key": b * 8}, "obs": obs, "last": last, "directions": {(a, b)}}

    # the newest sighting is weeks before today: ages count from it, not from now
    monkeypatch.setattr(observed, "edges", lambda *_: ([
        edge("a", "b", 9, "2026-11-20 10:00:00"), edge("a", "c", 1, "2026-11-19 10:00:00"),
        edge("a", "d", 9, "2026-11-01 10:00:00"), edge("a", "e", 9, "")], {}))

    def seen(*rule):
        return {min(p - {"a" * 8})[0] for p in search.observed_pairs(None, *rule)}

    assert seen() == {"b", "d", "e"}                       # OBSERVED_MIN_COUNT: once is not enough
    assert seen(1) == {"b", "c", "d", "e"}
    assert seen(2) == {"b", "d", "e"}
    assert seen(1, 14) == {"b", "c"}
    assert seen(2, 14) == {"b"}


def test_sightings_tell_what_the_bot_saw_of_every_pair(monkeypatch):
    from types import SimpleNamespace as NS

    from mcplan import observed, search

    monkeypatch.setattr(observed, "edges", lambda *_: ([
        {"a": {"public_key": "a" * 64}, "b": {"public_key": "b" * 64}, "obs": 1, "directions": {("a", "b")},
         "last": "2026-12-01 10:00:00"}], {}))
    source = NS(key="source", info={"public_key": "a" * 64, "endpoint": "repeater"})
    sightings = {}
    assert search.observed_keys([source], sightings=sightings) == set()     # seen once: the model decides
    assert sightings[frozenset(("source", "b" * 8))] == {"n": 1, "dirs": 1, "last": "2026-12-01"}
    assert search.observed_keys([source], min_count=1) == {frozenset(("a" * 8, "b" * 8)), frozenset(("source", "b" * 8))}


def _corridor_run(monkeypatch, sites, links, **auto):
    from mcplan import search

    calls = _fake_network(monkeypatch, [_rep("a1a1a1a1", "A1", 12.05)],
                          {frozenset(("source", "a1a1a1a1")): 25, **{frozenset(k): 20 for k in links}}, sites=sites)
    seen = []
    ribbon = search.ribbon
    monkeypatch.setattr(search, "ribbon", lambda a, b, pad: seen.append(pad) or ribbon(a, b, pad))
    cfg = _two_point_cfg()
    cfg["target"].update(lon=12.48, hardware="companion")
    cfg["gap"] = {"bbox": [45.9, 11.9, 46.1, 12.6], "auto": {"pad_km": 30, **auto}}
    best, *_, (*_, coverage), _ = search.run(cfg, log=lambda _: None)
    return best, seen, calls["sites"], coverage["corridor"]


def test_narrow_corridor_is_kept_when_cheap_and_redundant(monkeypatch):
    sites = [_site("n1", 46.0, 12.2), _site("n2", 46.02, 12.25)]
    links = [("a1a1a1a1", "n1"), ("n1", "target"), ("a1a1a1a1", "n2"), ("n2", "target")]
    best, pads, builds, corridor = _corridor_run(monkeypatch, sites, links, start_km=15)
    assert best[0][0].new == 1 and pads == [15] and builds == 1 and corridor == {"km": 15, "max_km": 30}


def test_corridor_widens_without_a_second_chain_or_any_chain(monkeypatch):
    site = [_site("n1", 46.0, 12.2)]
    best, pads, _, corridor = _corridor_run(monkeypatch, site, [("a1a1a1a1", "n1"), ("n1", "target")], start_km=15)
    assert best and pads == [15, 30] and corridor == {"km": 30, "max_km": 30}
    best, pads, _, _ = _corridor_run(monkeypatch, site, [], start_km=15)
    assert not best and pads == [15, 30]


def test_corridor_is_searched_once_without_a_narrower_start(monkeypatch):
    for auto in ({}, {"start_km": 30}, {"start_km": 45}):
        assert _corridor_run(monkeypatch, [], [], **auto)[1] == [30]


def test_narrow_is_enough_only_up_to_two_nodes():
    from types import SimpleNamespace as NS

    from mcplan import search

    pair, alone = NS(redundant=(0, 1)), NS(redundant=None)
    assert search.narrow_is_enough(NS(cost=2.0), pair)
    assert not search.narrow_is_enough(NS(cost=3.0), pair)
    assert not search.narrow_is_enough(NS(cost=1.0), alone)
    assert not search.narrow_is_enough(None, alone)


def _long_way_run(monkeypatch, **constraints):
    """Three new sites in a row, or two joined by four existing repeaters of no network."""
    from mcplan import search

    olds = ["e1e1e1e1", "e2e2e2e2", "e3e3e3e3", "e4e4e4e4"]
    short, long = ["source", "a", "b", "c", "target"], ["source", "n1", *olds, "n2", "target"]
    links = {frozenset(p): 20 for way in (short, long) for p in zip(way, way[1:])}
    _fake_network(monkeypatch, [_rep(k, k, 12.12 + i * 0.06) for i, k in enumerate(olds)], links,
                  sites=[_site(k, 46.0 + 0.01 * i, 12.1 + 0.05 * i) for i, k in enumerate(("a", "b", "c", "n1", "n2"))])
    cfg = _two_point_cfg()
    cfg["target"].update(lon=12.48, hardware="companion")
    cfg["constraints"] = {**cfg["constraints"], "max_new_nodes": 6, **constraints}
    cfg["search"] = {"extra_new": 1}
    return [[n.key for n in b[2]] for b in search.run(cfg, log=lambda _: None)[0]], short, long


def test_more_existing_repeaters_can_save_a_new_node(monkeypatch):
    chains, short, long = _long_way_run(monkeypatch)
    assert chains[0] == long and short in chains       # 2 new nodes and 6 relays before 3 and 3


def test_an_explicit_relay_limit_is_respected(monkeypatch):
    chains, short, long = _long_way_run(monkeypatch, max_relays=5)
    assert chains[0] == short and long not in chains


def test_a_link_seen_one_way_and_far_below_the_model_is_not_observed(monkeypatch):
    from types import SimpleNamespace
    from mcplan import search

    model = {"b": -26, "c": -9, "d": -30, "e": 12}
    nodes = [search.Node(key=k, name=k, lat=45 + i / 10, lon=12, role="backbone", station=None, info={})
             for i, k in enumerate("abcde")]
    asked = []

    def links(pairs, workers=4, reject_below=None):
        asked.extend(pairs)
        return {(a.key, b.key): SimpleNamespace(margin=model[b.key]) for a, b in pairs}

    monkeypatch.setattr(search, "compute_links", links)
    pair = lambda k: frozenset(("a", k))  # noqa: E731
    obs = {pair(k) for k in "bcdez"}                            # z: not among the nodes, left alone
    seen = {pair(k): {"n": 50, "dirs": 2 if k == "d" else 1, "last": ""} for k in "bcdez"}
    assert search.credible_pairs(obs, seen, nodes) == obs - {pair("b")}
    assert {b.key for _, b in asked} == {"b", "c", "e"}          # seen both ways: it worked, whatever the model says
    assert search.credible_pairs(obs, seen, nodes, min_db=-999) == obs


def test_the_search_does_not_cross_a_link_seen_one_way_that_the_model_excludes(monkeypatch):
    from mcplan import search

    reps = [_rep("e1e1e1e1", "e1e1e1e1", 12.15), _rep("e2e2e2e2", "e2e2e2e2", 12.4)]
    links = {frozenset(("source", "e1e1e1e1")): 20, frozenset(("e1e1e1e1", "e2e2e2e2")): -26,
             frozenset(("e2e2e2e2", "target")): 20}
    _fake_network(monkeypatch, reps, links, sites=[])
    cfg = _two_point_cfg()
    cfg["target"].update(lon=12.48, hardware="companion")
    pair = frozenset(("e1e1e1e1", "e2e2e2e2"))
    for dirs, found in ((2, True), (1, False)):
        def observed(problems=None, min_count=3, max_age_days=None, sightings=None):
            if sightings is not None:
                sightings[pair] = {"n": 7, "dirs": dirs, "last": "2026-12-26"}
            return {pair}
        monkeypatch.setattr(search, "observed_pairs", observed)
        assert bool(search.run(cfg, log=lambda _: None)[0]) is found
