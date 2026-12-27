import os

import pytest

from backend.config import Settings


@pytest.fixture(autouse=True)
def isolate_environment(monkeypatch, tmp_path):
    """Never read developer credentials or write into the local demo database."""
    monkeypatch.chdir(tmp_path)
    for key in list(os.environ):
        if key.lower() in Settings.model_fields:
            monkeypatch.delenv(key)
