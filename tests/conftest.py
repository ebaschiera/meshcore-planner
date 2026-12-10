import pytest


@pytest.fixture(autouse=True)
def no_analyzer_network(monkeypatch, tmp_path):
    """Tests never reach the MeshCore Italia analyzer nor read the real history in cache/."""
    from mcplan import analyzer

    def offline():
        raise OSError("network disabled in tests")

    monkeypatch.setattr(analyzer, "HISTORY", tmp_path / "analyzer_history.json")
    monkeypatch.setattr(analyzer, "fetch_nodes", offline)
