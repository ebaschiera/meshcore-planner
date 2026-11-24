"""Validate field-test CSV files used for mountain link calibration."""
from __future__ import annotations

import argparse
import csv
import json
import math
from datetime import datetime
from pathlib import Path


FIELDS = (
    "test_id", "measured_at_utc", "direction", "outcome",
    "tx_name", "tx_lat", "tx_lon", "tx_ground_m", "tx_height_agl_m", "tx_dbm",
    "tx_hardware", "tx_firmware", "tx_antenna", "tx_gain_dbi", "tx_loss_db",
    "tx_azimuth_deg", "tx_tilt_deg", "tx_polarization",
    "rx_name", "rx_lat", "rx_lon", "rx_ground_m", "rx_height_agl_m",
    "rx_hardware", "rx_firmware", "rx_antenna", "rx_gain_dbi", "rx_loss_db",
    "rx_azimuth_deg", "rx_tilt_deg", "rx_polarization",
    "frequency_mhz", "bandwidth_khz", "spreading_factor", "coding_rate",
    "packets_sent", "packets_received", "rssi_median_dbm", "snr_median_db",
    "temperature_c", "weather", "receiver_check", "raw_log", "notes",
)
OUTCOMES = {"positive", "negative", "invalid"}
POLARIZATIONS = {"vertical", "horizontal", "other"}
RECEIVER_CHECKS = {"passed", "failed", "not_done"}


def _number(row: dict, field: str, line: int, errors: list[str], *, required: bool = True) -> float | None:
    value = (row.get(field) or "").strip()
    if not value and not required:
        return None
    try:
        number = float(value)
    except ValueError:
        errors.append(f"line {line}: {field} must be a number")
        return None
    if not math.isfinite(number):
        errors.append(f"line {line}: {field} must be finite")
        return None
    return number


def validate_row(row: dict, line: int) -> list[str]:
    errors = []
    for field in ("test_id", "direction", "tx_name", "tx_hardware", "tx_firmware", "tx_antenna",
                  "rx_name", "rx_hardware", "rx_firmware", "rx_antenna", "weather"):
        if not (row.get(field) or "").strip():
            errors.append(f"line {line}: {field} is required")

    stamp = (row.get("measured_at_utc") or "").strip()
    try:
        measured = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        if measured.utcoffset() is None or measured.utcoffset().total_seconds() != 0:
            raise ValueError
    except ValueError:
        errors.append(f"line {line}: measured_at_utc must be an ISO-8601 UTC timestamp")

    outcome = (row.get("outcome") or "").strip().lower()
    if outcome not in OUTCOMES:
        errors.append(f"line {line}: outcome must be positive, negative, or invalid")
    receiver_check = (row.get("receiver_check") or "").strip().lower()
    if receiver_check not in RECEIVER_CHECKS:
        errors.append(f"line {line}: receiver_check must be passed, failed, or not_done")
    if outcome in {"positive", "negative"} and receiver_check != "passed":
        errors.append(f"line {line}: a valid measurement needs receiver_check=passed")
    if outcome in {"positive", "negative"} and not (row.get("raw_log") or "").strip():
        errors.append(f"line {line}: a valid measurement needs a raw_log")
    for side in ("tx", "rx"):
        lat = _number(row, f"{side}_lat", line, errors)
        lon = _number(row, f"{side}_lon", line, errors)
        height = _number(row, f"{side}_height_agl_m", line, errors)
        loss = _number(row, f"{side}_loss_db", line, errors)
        azimuth = _number(row, f"{side}_azimuth_deg", line, errors)
        tilt = _number(row, f"{side}_tilt_deg", line, errors)
        _number(row, f"{side}_ground_m", line, errors)
        _number(row, f"{side}_gain_dbi", line, errors)
        if lat is not None and not -90 <= lat <= 90:
            errors.append(f"line {line}: {side}_lat is outside [-90, 90]")
        if lon is not None and not -180 <= lon <= 180:
            errors.append(f"line {line}: {side}_lon is outside [-180, 180]")
        if height is not None and height <= 0:
            errors.append(f"line {line}: {side}_height_agl_m must be positive")
        if loss is not None and loss < 0:
            errors.append(f"line {line}: {side}_loss_db cannot be negative")
        if azimuth is not None and not 0 <= azimuth <= 360:
            errors.append(f"line {line}: {side}_azimuth_deg is outside [0, 360]")
        if tilt is not None and not -90 <= tilt <= 90:
            errors.append(f"line {line}: {side}_tilt_deg is outside [-90, 90]")
        if (row.get(f"{side}_polarization") or "").strip().lower() not in POLARIZATIONS:
            errors.append(f"line {line}: {side}_polarization must be vertical, horizontal, or other")

    tx_dbm = _number(row, "tx_dbm", line, errors)
    frequency = _number(row, "frequency_mhz", line, errors)
    bandwidth = _number(row, "bandwidth_khz", line, errors)
    sf = _number(row, "spreading_factor", line, errors)
    sent = _number(row, "packets_sent", line, errors)
    received = _number(row, "packets_received", line, errors)
    _number(row, "temperature_c", line, errors, required=False)
    if tx_dbm is not None and not -20 <= tx_dbm <= 30:
        errors.append(f"line {line}: tx_dbm is outside [-20, 30]")
    if frequency is not None and not 100 <= frequency <= 1000:
        errors.append(f"line {line}: frequency_mhz is outside [100, 1000]")
    if bandwidth is not None and bandwidth <= 0:
        errors.append(f"line {line}: bandwidth_khz must be positive")
    if sf is not None and (not sf.is_integer() or not 5 <= sf <= 12):
        errors.append(f"line {line}: spreading_factor must be an integer in [5, 12]")
    coding_rate = (row.get("coding_rate") or "").strip()
    if coding_rate not in {"4/5", "4/6", "4/7", "4/8"}:
        errors.append(f"line {line}: coding_rate must be one of 4/5, 4/6, 4/7, 4/8")
    if sent is not None and (not sent.is_integer() or sent < 1):
        errors.append(f"line {line}: packets_sent must be a positive integer")
    elif sent is not None and outcome in {"positive", "negative"} and sent < 30:
        errors.append(f"line {line}: a valid measurement needs at least 30 sent packets")
    if received is not None and (not received.is_integer() or received < 0):
        errors.append(f"line {line}: packets_received must be a non-negative integer")
    if sent is not None and received is not None and received > sent:
        errors.append(f"line {line}: packets_received cannot exceed packets_sent")

    rssi = _number(row, "rssi_median_dbm", line, errors, required=outcome == "positive")
    snr = _number(row, "snr_median_db", line, errors, required=outcome == "positive")
    if outcome == "positive" and received is not None and received < 1:
        errors.append(f"line {line}: a positive measurement needs received packets")
    if outcome == "negative":
        if received is not None and received != 0:
            errors.append(f"line {line}: a negative measurement must have zero received packets")
        if rssi is not None or snr is not None:
            errors.append(f"line {line}: negative measurement RSSI/SNR must be blank")
    return errors


def load(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        missing = [field for field in FIELDS if field not in (reader.fieldnames or [])]
        extra = [field for field in (reader.fieldnames or []) if field not in FIELDS]
        if missing or extra:
            parts = []
            if missing:
                parts.append("missing columns: " + ", ".join(missing))
            if extra:
                parts.append("unknown columns: " + ", ".join(extra))
            raise ValueError("; ".join(parts))
        rows = list(reader)
    errors = [error for line, row in enumerate(rows, 2) for error in validate_row(row, line)]
    if errors:
        raise ValueError("\n".join(errors))
    return rows


def summary(rows: list[dict]) -> dict:
    counts = {outcome: sum(row["outcome"].strip().lower() == outcome for row in rows)
              for outcome in sorted(OUTCOMES)}
    return {"rows": len(rows), "tests": len({row["test_id"] for row in rows}), "outcomes": counts}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        result = summary(load(args.csv))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False) if args.json else
          f"OK: {result['rows']} righe, {result['tests']} test, esiti {result['outcomes']}")


if __name__ == "__main__":
    main()

