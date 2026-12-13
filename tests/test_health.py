from fastapi.testclient import TestClient

from backend.api.app import app
from backend.settings import get_limits


def test_health():
    assert TestClient(app).get("/health").json() == {"status": "ok"}


def test_limits_loaded_from_config():
    assert get_limits().pulse_max_words == 250
