"""Extract a solo field test from the meshcore-bot DB (FIELD_TEST_PROTOCOL.md section 7).

Given the test node name and the test window, report which numbered messages and adverts reached the
bot, through which first hop, and whether the fixed repeater heard the test node directly. Optionally
write a draft CSV in the field-measurement format.

The bot stores SNR/RSSI of the last hop into its own radio only: the SNR of the tested link comes from
the trace screenshots taken on the summit and must be filled in by hand. Paths are listed origin side
first: the first hash is the repeater that heard the test node, the last one is next to the bot.
Hashes shorter than 2 bytes or matching more than one mapped repeater are never resolved.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sqlite3
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from . import nodes as nodes_mod
from .measurements import FIELDS
from .observed import BOT_DB

# observed_paths stores naive local timestamps (the bot container runs with TZ=Europe/Rome)
BOT_TZ = ZoneInfo(os.environ.get("MCPLAN_BOT_TZ", "Europe/Rome"))
MIN_HASH_HEX = 4


def parse_utc(value: str) -> datetime:
    dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    if dt.utcoffset() is None:
        raise ValueError(f"orario senza fuso orario: {value} (esempio: 2026-12-14T09:30Z)")
    return dt.astimezone(timezone.utc)


def resolve(reps: list[dict], hop: str) -> dict | None:
    """The single mapped repeater matching a path hash, or None (short or ambiguous hash)."""
    if len(hop) < MIN_HASH_HEX:
        return None
    found = nodes_mod.by_prefix(reps, hop)
    return found[0] if len(found) == 1 else None


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _bot_local(dt: datetime) -> str:
    return dt.astimezone(BOT_TZ).replace(tzinfo=None).isoformat()


def _number(text: str | None) -> int | None:
    m = re.search(r"\d+", text or "")
    return int(m.group()) if m else None


def _split(path_hex: str | None, bytes_per_hop: int | None) -> list[str]:
    step = 2 * (bytes_per_hop or 1)
    return [path_hex[i:i + step] for i in range(0, len(path_hex or ""), step)]


def _is(node: dict | None, other: dict | None) -> bool:
    return node is not None and other is not None and node["public_key"] == other["public_key"]


def _hop_fields(reps: list[dict], path: list[str], fixed: dict | None) -> dict:
    first = resolve(reps, path[0]) if path else None
    return {"path": path,
            "first_hop": first["adv_name"] if first else None,
            "direct_fixed": len(path) == 1 and _is(first, fixed),
            "bot_direct": not path}


def extract(db: Path, reps: list[dict], name: str, start: datetime, end: datetime,
            fixed_prefix: str | None = None) -> dict:
    fixed = None
    if fixed_prefix:
        fixed = resolve(reps, fixed_prefix)
        if fixed is None:
            raise ValueError(f"il prefisso {fixed_prefix} non identifica un solo ripetitore mappato")
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    t0, t1 = start.timestamp(), end.timestamp()

    messages = []
    for r in con.execute("select timestamp, channel, content, path, snr, rssi from message_stats "
                         "where sender_id = ? and timestamp between ? and ? order by timestamp",
                         (name, t0, t1)):
        path = [h for h in (r["path"] or "").split(",") if h]
        messages.append({"utc": _iso(datetime.fromtimestamp(r["timestamp"], timezone.utc)),
                         "num": _number(r["content"]), "content": r["content"], "channel": r["channel"],
                         "last_hop_snr": r["snr"], "last_hop_rssi": r["rssi"],
                         **_hop_fields(reps, path, fixed)})

    keys = [r[0] for r in con.execute(
        "select distinct public_key from complete_contact_tracking where name = ?", (name,))]
    adverts = []
    if keys:
        marks = ",".join("?" * len(keys))
        for r in con.execute(
                "select public_key, path_hex, bytes_per_hop, first_seen, last_seen, observation_count "
                f"from observed_paths where packet_type = 'advert' and public_key in ({marks}) "
                "and last_seen >= ? and first_seen <= ? order by first_seen",
                (*keys, _bot_local(start), _bot_local(end))):
            path = _split(r["path_hex"], r["bytes_per_hop"])
            adverts.append({"first_seen_local": r["first_seen"], "count": r["observation_count"],
                            **_hop_fields(reps, path, fixed)})

    relayed = None
    if fixed is not None:
        relayed = 0
        for (data,) in con.execute("select data from packet_stream where type = 'packet' "
                                   "and timestamp between ? and ?", (t0, t1)):
            path = json.loads(data).get("path") or []
            relayed += bool(path) and _is(resolve(reps, path[-1]), fixed)
    con.close()
    return {"name": name, "start": _iso(start), "end": _iso(end), "keys": keys,
            "fixed": fixed, "messages": messages, "adverts": adverts, "fixed_relayed": relayed}


def _first_hops(items: list[dict]) -> str:
    c = Counter(i["first_hop"] or "non risolto" for i in items if i["path"])
    return ", ".join(f"{k} {v}" for k, v in c.most_common()) or "nessuno"


def report(res: dict, expected: int = 30) -> str:
    msgs, fixed = res["messages"], res["fixed"]
    got = {m["num"] for m in msgs if m["num"] is not None}
    missing = [n for n in range(1, expected + 1) if n not in got]
    out = [f"Prova {res['name']}, {res['start']} – {res['end']} (UTC)",
           f"Messaggi arrivati al bot: {len(msgs)} di {expected}"
           + (f" (mancano: {', '.join(map(str, missing))})" if missing else "")]
    if fixed:
        out.append(f"  diretti al ripetitore fisso {fixed['adv_name']} (percorso = solo lui): "
                   f"{sum(m['direct_fixed'] for m in msgs)}")
    out += [f"  sentiti direttamente dal bot: {sum(m['bot_direct'] for m in msgs)}",
            f"  primo salto: {_first_hops(msgs)}"]
    if not res["keys"]:
        out.append(f"Advert: nessun contatto chiamato {res['name']} nel DB del bot")
    else:
        out.append(f"Advert: {len(res['adverts'])} percorsi; primo salto: {_first_hops(res['adverts'])}")
    if fixed:
        out.append(f"Ripetitore fisso attivo nella finestra: {res['fixed_relayed']} pacchetti inoltrati "
                   "sentiti dal bot")
    out += ["",
            "SNR/RSSI salvati dal bot sono dell'ultimo salto verso il bot, non della tratta in prova:",
            "prendere l'SNR dagli screenshot dei trace. 'Non risolto' = hash di 1 byte o ambiguo."]
    if missing and fixed:
        out.append("I messaggi mancanti o arrivati per altre vie non sono negativi: il ripetitore fisso "
                   "scarta i duplicati del flood.")
    return "\n".join(out)


def draft_rows(res: dict, expected: int = 30, raw_log: str = "") -> list[dict]:
    """Draft CSV rows (test node -> fixed and back); hand-filled fields are left blank."""
    fixed = res["fixed"]
    if fixed is None:
        raise ValueError("per la bozza CSV serve --fixed")
    direct = sum(m["direct_fixed"] for m in res["messages"])
    first = res["messages"][0]["utc"] if res["messages"] else res["start"]
    test_id = f"{res['name']}-{res['start'][:10]}"
    fixed_side = {"name": fixed["adv_name"], "lat": fixed.get("adv_lat", ""), "lon": fixed.get("adv_lon", "")}
    rows = []
    for tx, rx in (("test", "fixed"), ("fixed", "test")):
        row = dict.fromkeys(FIELDS, "")
        for side, who in (("tx", tx), ("rx", rx)):
            if who == "fixed":
                row.update({f"{side}_name": fixed_side["name"], f"{side}_lat": fixed_side["lat"],
                            f"{side}_lon": fixed_side["lon"]})
            else:
                row[f"{side}_name"] = res["name"]
        row.update(test_id=test_id, measured_at_utc=first, direction=f"{row['tx_name']}->{row['rx_name']}",
                   raw_log=raw_log)
        if tx == "test":
            alive = (res["fixed_relayed"] or 0) > 0
            row.update(packets_sent=expected, packets_received=direct,
                       outcome="positive" if direct else "invalid",
                       receiver_check="passed" if alive else "not_done",
                       notes=f"dal bot: {direct} messaggi con percorso = solo {fixed_side['name']}; "
                             f"{res['fixed_relayed']} pacchetti inoltrati dal ripetitore nella finestra; "
                             "SNR/RSSI dai trace")
        else:
            row.update(notes="direzione misurabile solo dai trace: compilare a mano")
        rows.append(row)
    return rows


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--name", required=True, help="nome del nodo di prova, es. TEST-VS")
    p.add_argument("--start", required=True, help="inizio prova in UTC, es. 2026-12-14T09:30Z")
    p.add_argument("--end", required=True, help="fine prova in UTC")
    p.add_argument("--fixed", help="prefisso della chiave del ripetitore fisso, es. 0221f1")
    p.add_argument("--expected", type=int, default=30, help="messaggi numerati inviati (default 30)")
    p.add_argument("--db", type=Path, default=BOT_DB)
    p.add_argument("--csv", type=Path, help="scrive una bozza CSV e accanto il log grezzo (.json)")
    a = p.parse_args()
    try:
        start, end = parse_utc(a.start), parse_utc(a.end)
        res = extract(a.db, nodes_mod.repeaters(), a.name, start, end, a.fixed)
        print(report(res, a.expected))
        if a.csv:
            raw = a.csv.with_suffix(".json")
            raw.write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
            with a.csv.open("w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=FIELDS)
                w.writeheader()
                w.writerows(draft_rows(res, a.expected, raw.name))
            print(f"\nBozza CSV: {a.csv} (log grezzo {raw.name}). Completare i campi vuoti, poi "
                  f"validare con: .venv/bin/python -m mcplan.measurements {a.csv}")
    except (OSError, ValueError, sqlite3.Error) as exc:
        p.error(str(exc))


if __name__ == "__main__":
    main()
