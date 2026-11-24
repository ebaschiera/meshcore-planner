import csv

import pytest

from mcplan import measurements


def row(**changes):
    base = {field: "" for field in measurements.FIELDS}
    base.update({
        "test_id": "fertazza-thule-01", "measured_at_utc": "2026-12-10T10:30:00Z",
        "direction": "fertazza_to_thule", "outcome": "positive",
        "tx_name": "Fertazza", "tx_lat": "46.42416", "tx_lon": "12.04347",
        "tx_ground_m": "2093", "tx_height_agl_m": "3", "tx_dbm": "22",
        "tx_hardware": "P1-Pro", "tx_firmware": "1.0", "tx_antenna": "stock",
        "tx_gain_dbi": "2", "tx_loss_db": "0.5", "tx_azimuth_deg": "350",
        "tx_tilt_deg": "0", "tx_polarization": "vertical",
        "rx_name": "Thule", "rx_lat": "46.44574", "rx_lon": "12.06120",
        "rx_ground_m": "1428", "rx_height_agl_m": "3", "rx_hardware": "P1-Pro",
        "rx_firmware": "1.0", "rx_antenna": "stock", "rx_gain_dbi": "2",
        "rx_loss_db": "0.5", "rx_azimuth_deg": "170", "rx_tilt_deg": "0",
        "rx_polarization": "vertical", "frequency_mhz": "869.618",
        "bandwidth_khz": "62.5", "spreading_factor": "8", "coding_rate": "4/8",
        "packets_sent": "30", "packets_received": "28", "rssi_median_dbm": "-101",
        "snr_median_db": "7.5", "temperature_c": "-4", "weather": "sereno",
        "receiver_check": "passed", "raw_log": "logs/fertazza-thule-01.csv", "notes": "",
    })
    base.update(changes)
    return base


def write_csv(path, rows):
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=measurements.FIELDS)
        writer.writeheader()
        writer.writerows(rows)


def test_load_and_summary_valid_measurements(tmp_path):
    path = tmp_path / "measurements.csv"
    write_csv(path, [row(), row(direction="thule_to_fertazza", outcome="negative",
                               packets_received="0", rssi_median_dbm="", snr_median_db="")])
    rows = measurements.load(path)
    assert measurements.summary(rows) == {
        "rows": 2, "tests": 1, "outcomes": {"invalid": 0, "negative": 1, "positive": 1}}


@pytest.mark.parametrize(("changes", "message"), [
    ({"measured_at_utc": "2026-12-10 10:30"}, "UTC timestamp"),
    ({"outcome": "negative", "packets_received": "1", "rssi_median_dbm": "",
      "snr_median_db": ""}, "zero received"),
    ({"outcome": "positive", "packets_received": "0"}, "needs received packets"),
    ({"packets_received": "31"}, "cannot exceed"),
    ({"packets_sent": "20"}, "at least 30"),
    ({"receiver_check": "not_done"}, "receiver_check=passed"),
    ({"tx_lat": "95"}, "outside"),
])
def test_invalid_measurements_are_rejected(tmp_path, changes, message):
    path = tmp_path / "bad.csv"
    write_csv(path, [row(**changes)])
    with pytest.raises(ValueError, match=message):
        measurements.load(path)

