"""Observed links that do not agree with the model, for the notices of the report. They never change the
ranking: a link seen by the bot worked, but it may have been given to the wrong repeater, or a
repeater may not be where the map says.

Measured on 2026-12-29 on the links seen at least 3 times (data in PLAN.md): the model puts below 0 dB 13% of
those seen in both directions and 30% of those seen in one."""
from __future__ import annotations

from . import search
from .link import verdict

# a repeater with this many observed links, and this share of them impossible, is likely elsewhere
MIN_LINKS = 5
WRONG_SHARE = 0.7


def _real_key(n) -> str:
    """The key the bot's pairs use: a departure or arrival that is a mapped repeater has another one here."""
    return n.info["public_key"][:8] if search.endpoint_kind(n) == "repeater" else n.key


def path(node, by_key: dict, reach: str) -> list:
    """The nodes from ``node`` to the end of its recorded path."""
    out = []
    while node is not None and node not in out:
        out.append(node)
        node = by_key.get(((node.info or {}).get(reach) or {}).get("via"))
    return out


def check(nodes, observed: set, hw: dict) -> tuple[dict, dict]:
    """({pair of node keys: predicted margin}, {node key: {"bad": impossible links, "of": observed links}})
    for the observed links of ``nodes``; the second only for the repeaters likely misplaced on the map."""
    from .observed import edges
    mine = {_real_key(n): n for n in nodes}
    pairs, known = [], {}

    def node(r):
        k = r["public_key"][:8]
        if k in mine:
            return mine[k]
        if k not in known:
            known[k] = search.Node(key=k, name=r.get("adv_name") or "", lat=r["adv_lat"], lon=r["adv_lon"], role="existing",
                                   station=search._station(k, r["adv_lat"], r["adv_lon"], hw))
        return known[k]

    for e in edges()[0]:
        keys = frozenset(e[x]["public_key"][:8] for x in "ab")
        if e["km"] > 0 and keys in observed and keys & mine.keys():
            pairs.append((node(e["a"]), node(e["b"])))
    margins = {}
    for a, b in pairs:
        margins[frozenset((a.key, b.key))] = round(float(search._analyze_pair((a, b, None))[2].margin), 1)
    wrong = {}
    for n in nodes:
        its = [m for p, m in margins.items() if n.key in p]
        bad = sum(m < 0 for m in its)
        if len(its) >= MIN_LINKS and bad >= WRONG_SHARE * len(its):
            wrong[n.key] = {"bad": bad, "of": len(its)}
    return margins, wrong


def annotate(chains, by_key: dict, observed: set, hw: dict, log=print) -> dict:
    """Add the predicted margin to the observed links in the paths of ``chains`` (lists of nodes) towards the
    network and the arrival, and return the repeaters likely misplaced. Without the data: no notices."""
    shown = {}
    for ch in chains:
        for n in ch:
            for x in [n, *path(n, by_key, "reach"), *path(n, by_key, "reach_b")]:
                if x.role != "new":
                    shown[x.key] = x
    try:
        margins, wrong = check(list(shown.values()), observed, hw)
    except Exception as e:      # the notices are not worth a lost report
        log(f"controllo dei link osservati non riuscito: {type(e).__name__}: {e}")
        return {}
    for n in shown.values():
        for key in ("reach", "reach_b"):
            r = (n.info or {}).get(key) or {}
            m = margins.get(frozenset((n.key, r.get("via"))))
            if r.get("how") == "observed" and m is not None:
                r["model"], r["modelVerdict"] = m, verdict(m)
    return wrong
