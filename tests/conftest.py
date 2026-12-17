import pytest


@pytest.fixture(autouse=True)
def offline_labeller(monkeypatch):
    """Tests never call the Claude API, even if a key is set in the environment."""
    monkeypatch.setenv("CE_LABELLER", "rules")
