import pytest

from campaign import rides


@pytest.fixture(autouse=True)
def _no_real_stand_cache(tmp_path, monkeypatch):
    """What tests' made-up bases say about their stands never goes in the campaign's own cache."""
    monkeypatch.setattr(rides, "SERVED_PATH", tmp_path / "ride_stands.json")
