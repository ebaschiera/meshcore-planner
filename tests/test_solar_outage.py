"""PVGIS or Open-Meteo out of service: the cache stays clean and the report goes on without the check."""
import io
import json
import urllib.error

import numpy as np
import pytest

from mcplan import report, solar

URL = "https://pvgis.example/api"
GOOD = {"outputs": {"hourly": []}}


@pytest.fixture
def net(tmp_path, monkeypatch):
    """Answers to give in order (bytes or exceptions); the list of the calls made."""
    answers, calls = [], []

    def urlopen(req, timeout):
        calls.append(req.full_url)
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return io.BytesIO(a)
    monkeypatch.setattr(solar, "CACHE", tmp_path)
    monkeypatch.setattr(solar.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(solar.time, "sleep", lambda s: None)
    return answers, calls


@pytest.mark.parametrize("raw", [b"<html>unavailable</html>", b'{"message": "error"}', b"[]", b"\xff\xfe"])
def test_invalid_answer_is_not_cached(net, tmp_path, raw):
    answers, calls = net
    answers.append(raw)
    with pytest.raises(solar.Unavailable) as e:
        solar._get(URL, "x.json", "outputs")
    assert e.value.down and len(calls) == 1 and not list(tmp_path.iterdir())


def test_invalid_cached_file_is_downloaded_again(net, tmp_path):
    answers, calls = net
    (tmp_path / "x.json").write_text("<html>unavailable</html>")
    answers.append(json.dumps(GOOD).encode())
    assert solar._get(URL, "x.json", "outputs") == GOOD
    assert solar._get(URL, "x.json", "outputs") == GOOD       # now from the cache
    assert len(calls) == 1


def test_network_error_is_retried_and_a_refused_site_is_not(net):
    answers, calls = net
    answers += [TimeoutError("slow"), json.dumps(GOOD).encode()]
    assert solar._get(URL, "a.json", "outputs") == GOOD
    answers.append(urllib.error.HTTPError(URL, 400, "over the sea", {}, None))
    with pytest.raises(solar.Unavailable) as e:
        solar._get(URL, "b.json", "outputs")
    assert not e.value.down and len(calls) == 3


def test_cached_only_does_not_use_the_network(net):
    with pytest.raises(solar.Unavailable):
        solar._get(URL, "x.json", "outputs", cached_only=True)
    assert not net[1]


@pytest.mark.parametrize("down", [True, False])
def test_report_goes_on_without_the_solar_check(monkeypatch, down):
    asked = []

    def series(lat, lon, sysp, cached_only=False):
        asked.append(cached_only)
        if lat == 2:                                           # already in the cache
            n = 24 * 366
            keys = np.arange(np.datetime64("2016-01-01T00"), np.datetime64("2017-01-01T00"))
            return solar.SiteSeries(500, (sysp.tilt_deg, sysp.aspect_deg, sysp.pv_loss_pct), np.full(n, 100.0),
                                    np.full(n, 200.0), np.full(n, 10.0),
                                    np.array([int(str(k)[5:7]) for k in keys]), np.array([str(k)[:10] for k in keys]))
        raise solar.Unavailable("pvgis", down=down)
    monkeypatch.setattr(solar, "site_series", series)
    sites = {k: {"name": k, "lat": i, "lon": 0} for i, k in enumerate(("a", "b", "c", "target"))}
    lines = []
    got, missing = report._solar_checks(sites, list(sites), False, lines.append)
    assert list(got) == ["c"] and missing == ["a", "b", "target"]
    # a service out of order is asked once, a refused site says nothing about the others
    assert asked == ([False, True, True, True] if down else [False] * 4)
    assert len(lines) == (1 if down else 3)
