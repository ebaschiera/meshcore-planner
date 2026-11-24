"""Versioned antenna presets and regulatory helpers for the 869.4-869.65 MHz SRD band.

Only manufacturer-published values are labelled as such. Pattern-less presets deliberately do not
invent a beamwidth: the link engine then uses the nominal scalar gain. Custom/modelled patterns are
explicit assumptions and must not be confused with chamber measurements.
"""
from __future__ import annotations

import math

EU_869_MAX_ERP_MW = 500.0
EU_869_MAX_ERP_DBM = 10 * math.log10(EU_869_MAX_ERP_MW)
EU_869_SOURCE = "https://eur-lex.europa.eu/eli/dec_impl/2025/105/oj"

PRESETS = {
    "custom": {
        "label": "Personalizzata",
        "source_type": "user",
        "source": "valori inseriti dall'utente",
    },
    "p1pro_stock": {
        "label": "SenseCAP P1/P1-Pro originale",
        "gain_dbi": 2.0,
        # The manufacturer publishes antenna gain, but not installed cable/connector loss or pattern.
        "loss_db": 0.5,
        "beamwidth_deg": None,
        "tilt_deg": 0.0,
        "source_type": "manufacturer_nominal",
        "source": "https://wiki.seeedstudio.com/meshtastic_solar_node/",
        "note": "2 dBi dichiarati dal produttore; perdita 0,5 dB assunta; diagramma non pubblicato",
    },
}


def resolve(preset: str, gain_dbi: float, loss_db: float, beamwidth_deg: float = 0.0,
            tilt_deg: float = 0.0) -> dict:
    p = PRESETS.get(preset)
    if p is None:
        raise ValueError(f"preset antenna sconosciuto: {preset}")
    if preset == "custom":
        return {"ant_dbi": float(gain_dbi), "loss_db": float(loss_db),
                "ant_beamwidth_deg": float(beamwidth_deg) or None, "ant_tilt_deg": float(tilt_deg),
                "ant_preset": preset, "ant_source_type": "user",
                "ant_source": "valori inseriti dall'utente"}
    return {"ant_dbi": p["gain_dbi"], "loss_db": p["loss_db"],
            "ant_beamwidth_deg": p["beamwidth_deg"], "ant_tilt_deg": p["tilt_deg"],
            "ant_preset": preset, "ant_source_type": p["source_type"],
            "ant_source": p["source"], "ant_note": p.get("note", "")}


def erp_dbm(tx_dbm: float, gain_dbi: float, loss_db: float) -> float:
    """Peak ERP. dBd = dBi - 2.15, therefore ERP = conducted TX - loss + dBi - 2.15."""
    return float(tx_dbm) - float(loss_db) + float(gain_dbi) - 2.15


def compliant_tx_dbm(tx_dbm: float, gain_dbi: float, loss_db: float,
                     max_erp_dbm: float = EU_869_MAX_ERP_DBM) -> float:
    return min(float(tx_dbm), float(max_erp_dbm) - float(gain_dbi) + float(loss_db) + 2.15)
