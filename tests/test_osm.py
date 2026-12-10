from io import BytesIO

from mcplan import osm


def test_query_falls_back_on_partial_response_and_caches_success(monkeypatch, tmp_path):
    monkeypatch.setattr(osm, "CACHE", tmp_path)
    calls = []
    messages = []

    def fetch(request, timeout):
        calls.append(request.full_url)
        if len(calls) == 1:
            return BytesIO(b'{"elements":[],"remark":"runtime error"}')
        return BytesIO(b'{"elements":[{"id":1}]}')

    monkeypatch.setattr(osm.urllib.request, "urlopen", fetch)
    for _ in range(2):
        assert osm.query("out;", bbox=(46, 12, 47, 13), log=messages.append) == {"elements": [{"id": 1}]}
    assert calls == [osm.EUROPE_ENDPOINT, osm.ENDPOINTS[0]]
    assert any("runtime error" in message for message in messages)


def test_european_endpoint_first_anywhere_in_europe(monkeypatch, tmp_path):
    monkeypatch.setattr(osm, "CACHE", tmp_path)
    calls = []

    def fetch(request, timeout):
        calls.append(request.full_url)
        return BytesIO(b'{"elements":[{"id":1}]}')

    monkeypatch.setattr(osm.urllib.request, "urlopen", fetch)
    osm.query("out; // linz", bbox=(48.25, 14.25, 48.5, 14.5))
    osm.query("out; // oslo", bbox=(59.9, 10.7, 60.0, 10.8))
    osm.query("out; // svalbard", bbox=(78.0, 15.0, 78.2, 15.4))
    assert calls == [osm.EUROPE_ENDPOINT, osm.EUROPE_ENDPOINT, osm.ENDPOINTS[0]]
