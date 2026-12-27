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


def pytest_addoption(parser):
    parser.addoption(
        "--live-deepseek", action="store_true",
        help="Also run the delivery test with paid DeepSeek calls on the fictional fixture.",
    )


def pytest_generate_tests(metafunc):
    if "delivery_provider" in metafunc.fixturenames:
        providers = ["fixture"]
        if metafunc.config.getoption("--live-deepseek"):
            providers.append("deepseek")
        metafunc.parametrize("delivery_provider", providers)
