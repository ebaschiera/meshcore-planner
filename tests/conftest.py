import pytest


@pytest.fixture(autouse=True)
def no_analyzer_network(monkeypatch, tmp_path):
    """Tests never reach the MeshCore Italia analyzer nor read the real history in cache/."""
    from mcplan import analyzer

    def offline():
        raise OSError("network disabled in tests")

    monkeypatch.setattr(analyzer, "HISTORY", tmp_path / "analyzer_history.json")
    monkeypatch.setattr(analyzer, "fetch_nodes", offline)


@pytest.fixture(autouse=True)
def no_edge_collector_network(monkeypatch, tmp_path):
    """Tests never poll the analyzer packet API nor write the real link database."""
    from mcplan import edgecollect

    def offline(*args, **kwargs):
        raise OSError("network disabled in tests")

    monkeypatch.setattr(edgecollect, "DB", tmp_path / "edges.db")
    monkeypatch.setattr(edgecollect, "get", offline)


@pytest.fixture(autouse=True)
def no_local_osm(monkeypatch, tmp_path):
    """Tests never read the real local OpenStreetMap store."""
    from mcplan import osm_local

    monkeypatch.setattr(osm_local, "STORE", tmp_path / "osm_local")
