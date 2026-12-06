"""Nearby transmitters that can desensitise a LoRa receiver (blocking / intermodulation).

Broadcast and cellular sites radiate hundreds of watts to kilowatts a few tens of MHz away from
869 MHz (LTE 800 downlink 791-821 MHz, GSM/LTE 900 downlink 925-960 MHz, DVB-T up to 694 MHz, FM).
Typical LoRa boards have no preselector, so at tens of metres those carriers can cost tens of dB of
sensitivity: the node still hears strong neighbours and loses the weak long links it was placed for.

Transmitter sites come from OSM masts/towers, classified by their ``communication:*`` tags, plus
manual entries from the scenario (``[rf].known``) that override OSM. The risk is a distance rule,
not a field-strength computation: power, antenna pattern and frequencies are unknown.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Iterable, Mapping

HIGH_SERVICES = ("television", "radio", "mobile_phone", "gsm", "umts", "lte", "nr", "5g", "dab",
                 "dvb", "tetra", "paging")
LOW_SERVICES = ("microwave",)
CLASSES = ("high", "unknown", "low")
DEFAULT_RADIUS_M = {"high": 300.0, "unknown": 150.0}
DEFAULT_FILTERED_RADIUS_M = 50.0      # with an 869 MHz bandpass filter in front of the receiver
KNOWN_MATCH_M = 50.0                  # a manual entry this close replaces the OSM classification
LABEL = {"high": "alta potenza", "unknown": "uso sconosciuto", "low": "solo ponti radio"}


@dataclass
class Transmitter:
    lat: float
    lon: float
    cls: str            # high / unknown / low
    label: str          # what it is, for the report
    source: str         # osm / manual


def is_transmitter(tags: Mapping) -> bool:
    mm = tags.get("man_made")
    if mm in ("mast", "communications_tower"):
        return True
    return mm == "tower" and tags.get("tower:type") in ("communication", "radio", "transmission",
                                                        "broadcast")


def services(tags: Mapping) -> set[str]:
    """Declared services: ``communication:mobile_phone_1=yes`` -> ``mobile_phone``."""
    return {re.sub(r"_\d+$", "", k.split(":", 1)[1]) for k, v in tags.items()
            if k.startswith("communication:") and str(v).lower() not in ("no", "none")}


def classify(tags: Mapping) -> str:
    """high: broadcast or cellular; low: point-to-point microwave only; unknown otherwise."""
    services_ = services(tags)
    if tags.get("tower:type") == "broadcast" or services_ & set(HIGH_SERVICES):
        return "high"
    if services_ and services_ <= set(LOW_SERVICES):
        return "low"
    return "unknown"


def _label(tags: Mapping, cls: str) -> str:
    found = sorted(services(tags))
    name = tags.get("name") or tags.get("operator") or "traliccio"
    return f"{name} ({', '.join(found) if found else LABEL[cls]})"


def _m(a_lat, a_lon, b_lat, b_lon) -> float:
    p1, p2 = math.radians(a_lat), math.radians(b_lat)
    dl = math.radians(b_lon - a_lon)
    return 6_371_000 * 2 * math.asin(math.sqrt(math.sin((p2 - p1) / 2) ** 2
                                               + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2))


def transmitters(features: Iterable[Mapping], known: Iterable[Mapping] = ()) -> list[Transmitter]:
    """Transmitter sites from OSM elements, with manual scenario entries taking precedence."""
    out = []
    for e in features:
        t = e.get("tags", {})
        if not is_transmitter(t):
            continue
        lat = e.get("lat") or e.get("center", {}).get("lat")
        lon = e.get("lon") or e.get("center", {}).get("lon")
        if lat is None:
            continue
        cls = classify(t)
        out.append(Transmitter(lat, lon, cls, _label(t, cls), "osm"))
    for k in known:
        cls = k.get("class", "high")
        if cls not in CLASSES:
            raise ValueError(f"rf.known: classe '{cls}' non valida ({', '.join(CLASSES)})")
        out = [x for x in out if _m(x.lat, x.lon, k["lat"], k["lon"]) > KNOWN_MATCH_M]
        out.append(Transmitter(float(k["lat"]), float(k["lon"]), cls,
                               k.get("note") or LABEL[cls], "manual"))
    return out


def nearest(lat: float, lon: float, txs: Iterable[Transmitter]) -> dict[str, tuple[float, str]]:
    """Distance (m) and label of the nearest transmitter of each risky class."""
    best: dict[str, tuple[float, str]] = {}
    for x in txs:
        if x.cls == "low":
            continue
        d = _m(lat, lon, x.lat, x.lon)
        if x.cls not in best or d < best[x.cls][0]:
            best[x.cls] = (round(d), x.label)
    return best


def radii(rf_cfg: Mapping | None, filtered: bool) -> dict[str, float]:
    rf_cfg = rf_cfg or {}
    if filtered:
        r = float(rf_cfg.get("filtered_radius_m", DEFAULT_FILTERED_RADIUS_M))
        return {"high": r, "unknown": r}
    return {"high": float(rf_cfg.get("high_radius_m", DEFAULT_RADIUS_M["high"])),
            "unknown": float(rf_cfg.get("unknown_radius_m", DEFAULT_RADIUS_M["unknown"]))}


def risk(near: Mapping[str, tuple[float, str]], rf_cfg: Mapping | None, filtered: bool) -> dict | None:
    """The closest transmitter inside its class radius, or None when the site is clear."""
    r = radii(rf_cfg, filtered)
    hits = [(d, cls, label) for cls, (d, label) in near.items() if d <= r[cls]]
    if not hits:
        return None
    d, cls, label = min(hits)
    return {"m": d, "class": cls, "label": label, "radius_m": r[cls], "filtered": filtered}
