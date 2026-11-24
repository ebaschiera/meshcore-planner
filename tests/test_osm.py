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
