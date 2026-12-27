from email.message import EmailMessage
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from backend import verify
from backend.config import Settings
from backend.main import create_app
from backend.models import EmailDraft
from backend.schemas import Review
from backend.workflows import approval


def test_bootstrap(monkeypatch, capsys):
    monkeypatch.setenv("EMAIL_SEND_MODE", "gmail")
    monkeypatch.setenv("OPENAI_API_KEY", "never-print-me")
    monkeypatch.setattr("sys.argv", ["verify", "status"])
    assert verify.main() == 0
    assert "never-print-me" not in capsys.readouterr().out
    monkeypatch.setattr("sys.argv", ["verify", "authorize"])
    assert verify.main() == 1
    assert "missing_client" in capsys.readouterr().out


def test_authorize_without_overwriting_on_failure(monkeypatch):
    config = Settings()
    config.gmail_client_file.parent.mkdir(parents=True)
    config.gmail_client_file.touch()
    flow = Mock()
    monkeypatch.setattr(verify.InstalledAppFlow, "from_client_secrets_file", flow)
    creds = flow.return_value.run_local_server.return_value
    creds.granted_scopes = [verify.SCOPE + "readonly"]
    creds.to_json.return_value = '{"test":true}'
    verify.authorize(config)
    assert flow.call_args.kwargs["scopes"] == [verify.SCOPE + "readonly"]
    assert config.gmail_token_file.stat().st_mode & 0o077 == 0
    creds.to_json.return_value = "failed"
    with pytest.raises(Review, match="incomplete_authorization"):
        verify.authorize(config, True)
    assert config.gmail_token_file.read_text() == '{"test":true}'


def test_sample_and_readonly_probe(monkeypatch):
    config = Settings(allowed_recipients="tester@example.com")
    verify.sample(config)
    msg = EmailMessage()
    msg["From"] = config.allowed_recipients
    msg["Subject"] = verify.SUBJECT
    msg.add_attachment(
        verify.SAMPLE.read_bytes(),
        maintype="application",
        subtype="pdf",
        filename="application.pdf",
    )
    gmail = Mock(mailbox=config.allowed_recipients)
    gmail.list_messages.return_value = ["secret-id"]
    gmail.get_message.return_value = msg.as_bytes()
    monkeypatch.setattr(verify, "Gmail", lambda _: gmail)
    result = verify.check_gmail(config)
    assert result["message_verified"] and "secret-id" not in str(result)
    gmail.mailbox = "other@example.com"
    with pytest.raises(Review, match="account_mismatch"):
        verify.check_gmail(config)
    gmail.users.messages.assert_not_called()


def test_readonly_receipt(monkeypatch):
    with TestClient(create_app()) as c:
        c.post("/sync")
        config = c.app.state.config
        config.allowed_recipients = "alex@example.com"
        config.email_send_mode = "gmail"
        with Session(c.app.state.engine) as db:
            draft = db.get(EmailDraft, 1)
            msg = EmailMessage()
            msg["To"] = draft.recipient
            msg["Subject"] = draft.subject
            msg.set_content(draft.body)
            digest = approval.fingerprint(draft)
        send = Mock(return_value="fake")
        monkeypatch.setattr(approval, "dispatch", send)
        c.post(
            "/drafts/1/approve-and-send",
            json={"version": 1, "content_hash": digest, "mode": "gmail"},
        )
        gmail = Mock(mailbox=config.allowed_recipients)
        monkeypatch.setattr(verify, "Gmail", lambda _: gmail)
        metadata = gmail.users.messages().get.return_value.execute
        metadata.return_value = {"labelIds": ["SENT"]}
        with pytest.raises(Review, match="inbox_confirmation_missing"):
            verify.receipt(config, 1)
        metadata.return_value = {"labelIds": ["SENT", "INBOX"]}
        gmail.get_message.return_value = msg.as_bytes()
        assert verify.receipt(config, 1)["verified"]
        msg.set_content("unexpected")
        gmail.get_message.return_value = msg.as_bytes()
        with pytest.raises(Review, match="receipt_mismatch"):
            verify.receipt(config, 1)
        send.assert_called_once()


def test_model_reference_diff_is_redacted(monkeypatch):
    import json

    model = Mock()
    monkeypatch.setattr(verify, "OpenAIModel", lambda _: model)
    config = Settings(openai_api_key="test-only")
    raw = (verify.ROOT / "model_responses/A1.json").read_text()
    model.parse_resume.return_value = raw
    assert verify.check_model(config)["structured_parse"]
    data = json.loads(raw)
    data["skills"].append("API")
    model.parse_resume.return_value = json.dumps(data)
    assert verify.check_model(config) == {
        "error": "reference_mismatch",
        "fields": ["skills"],
    }


def test_self_test_search_requires_exact_attachment(monkeypatch):
    config = Settings(allowed_recipients="tester@example.com")
    verify.sample(config)
    gmail = Mock(mailbox=config.allowed_recipients)
    monkeypatch.setattr(verify, "Gmail", lambda _: gmail)
    gmail.list_messages.side_effect = RuntimeError("label_missing")
    with pytest.raises(Review, match="label_missing"):
        verify.check_gmail(config)
    api = gmail.users.messages()
    api.list.return_value.execute.return_value = {"messages": [{"id": "mock"}]}
    msg = EmailMessage()
    msg["From"] = config.allowed_recipients
    msg["Subject"] = verify.SUBJECT
    msg.add_attachment(verify.SAMPLE.read_bytes(), maintype="application",
                       subtype="pdf", filename="application.pdf")
    gmail.get_message.return_value = msg.as_bytes()
    assert verify.check_gmail(config, self_test=True)["message_verified"]
    assert "from:me to:me" in api.list.call_args.kwargs["q"]
    verify.SAMPLE.write_bytes(b"different")
    with pytest.raises(Review, match="sample_not_found"):
        verify.check_gmail(config, self_test=True)
