from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend.config import Settings
from backend.main import create_app


def test_example_matches_safe_defaults():
    example = Path(__file__).resolve().parents[1] / ".env.example"
    settings = Settings(_env_file=example)
    assert settings == Settings()
    assert settings.mail_source == settings.ai_provider == "fixture"
    assert settings.email_send_mode == "dry_run"
    assert not settings.allowed_recipients
    assert not settings.openai_api_key.get_secret_value()


def test_environment_overrides_dotenv(monkeypatch):
    Path(".env").write_text("POLL_SECONDS=60\nREPORT_HOUR=15\n")
    monkeypatch.setenv("POLL_SECONDS", "90")
    settings = Settings()
    assert settings.poll_seconds == 90
    assert settings.report_hour == 15


@pytest.mark.parametrize(
    "address",
    [
        "",
        "   ",
        "*",
        "a@example.com,b@example.com",
        "Alex <alex@example.com>",
        "a@example.com\nBcc: x@example.com",
    ],
)
def test_gmail_requires_one_plain_test_recipient(address):
    with pytest.raises(ValidationError, match="ALLOWED_RECIPIENTS"):
        Settings(email_send_mode="gmail", allowed_recipients=address)


def test_external_credentials_are_required():
    with pytest.raises(ValidationError, match="OAuth"):
        Settings(email_send_mode="gmail", allowed_recipients="alex@example.com")
    with pytest.raises(ValidationError, match="OAuth"):
        Settings(mail_source="gmail")
    with pytest.raises(ValidationError, match="OPENAI_API_KEY"):
        Settings(ai_provider="openai")


def test_unavailable_sender_never_falls_back_to_simulation():
    for name in ("client.json", "token.json"):
        Path(name).touch()
    config = Settings(
        email_send_mode="gmail",
        allowed_recipients="alex@example.com",
        gmail_client_file="client.json",
        gmail_token_file="token.json",
    )
    with (
        pytest.raises(RuntimeError, match="External adapters"),
        TestClient(create_app(config)),
    ):
        pytest.fail("An unsupported external mode started")


@pytest.mark.parametrize(
    "invalid",
    [
        {"email_send_mode": "send"},
        {"mail_source": "imap"},
        {"ai_provider": "unknown"},
        {"database_url": "postgresql://example.com/db"},
        {"report_hour": 24},
        {"report_timezone": "Invalid/Invalid"},
        {"poll_seconds": 0},
        {"max_attachment_mb": -1},
    ],
)
def test_invalid_configuration_hides_secrets(invalid):
    with pytest.raises(ValidationError) as error:
        Settings(openai_api_key="never-print-this", **invalid)
    assert "never-print-this" not in str(error.value)
