import base64
from datetime import datetime
from email import policy
from email.parser import BytesParser
from time import sleep
from unittest.mock import Mock

import pymupdf
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from backend.config import Settings
from backend.integrations.gmail import Gmail
from backend.integrations.local import ROOT
from backend.main import create_app
from backend.models import Application, Candidate, EmailDraft, InboundEmail, Resume

RAW = (ROOT / "emails/M1.eml").read_bytes()
RESULT = (ROOT / "model_responses/A1.json").read_text()


def message(key, job="AI-ENG", sender="alex@example.com", data=None):
    msg = BytesParser(policy=policy.default).parsebytes(RAW)
    msg.replace_header("Message-ID", key)
    msg.replace_header("Subject", f"[{job}] Test")
    msg.replace_header("From", sender)
    if data is not None:
        msg.clear_content()
        msg.set_content("Test")
        if data:
            msg.add_attachment(
                data, maintype="application", subtype="pdf", filename="test.pdf"
            )
    return msg.as_bytes()


@pytest.fixture
def flow():
    with TestClient(create_app()) as client:
        intake = client.app.state.intake
        intake.model.parse_resume = Mock(wraps=intake.model.parse_resume)
        yield intake


def deliver(flow, raw):
    # Use the actual message identity for each delivery.
    key = BytesParser(policy=policy.default).parsebytes(raw)["Message-ID"]
    flow.source.list_messages = lambda: [str(key)]
    flow.source.get_message = lambda _: raw
    return flow.sync()


def test_replay_cross_job_and_revision(flow, monkeypatch):
    from backend.services import job_matcher

    analyze = Mock(wraps=job_matcher.match)
    monkeypatch.setattr(job_matcher, "match", analyze)
    assert flow.sync()["done"] == 1
    with Session(flow.engine) as db:
        assert db.query(EmailDraft).one().status == "pending"
    assert flow.sync()["registered"] == 0
    assert deliver(flow, message("<M2@example.com>"))["duplicate"] == 1
    assert deliver(flow, message("<M3@example.com>", "BACKEND"))["done"] == 1
    assert analyze.call_count == 2
    assert flow.model.parse_resume.call_count == 1
    with Session(flow.engine) as db:
        assert db.query(Candidate).one().phone is None
        resume = db.query(Resume).one()
        assert len(resume.parsed_json["pages"]) == 2
        assert db.query(Application).count() == 2
        db.get(Application, 1).stage = "reviewing"
        db.commit()
    with pymupdf.open(ROOT / "resumes/A1.pdf") as doc:
        doc[1].insert_text((55, 600), "Deployed a production service.")
        data = doc.tobytes()
    flow.model.parse_resume = Mock(return_value=RESULT)
    assert deliver(flow, message("<M4@example.com>", data=data))["done"] == 1
    with Session(flow.engine) as db:
        assert db.query(Resume).count() == 2
        assert (
            db.get(Application, 1).analysis_json["resume_id"]
            == db.get(Application, 1).resume_id
        )
        assert db.get(EmailDraft, 1).status == "superseded"
        assert db.get(EmailDraft, 3).status == "pending"
        assert db.get(Application, 1).stage == "reviewing"
        assert db.get(Application, 1).resume_id != db.get(Application, 2).resume_id
        assert db.get(InboundEmail, 1).resume_id == db.get(Application, 2).resume_id


def test_identity(flow):
    flow.sync()
    assert (
        deliver(flow, message("<conflict@example.com>", sender="other@example.com"))[
            "manual_review"
        ]
        == 1
    )
    with pymupdf.open(ROOT / "resumes/A1.pdf") as doc:
        page = doc[0]
        page.add_redact_annot(page.search_for("alex@example.com")[0])
        page.apply_redactions()
        page.insert_text((55, 164), "other@example.com")
        data = doc.tobytes()
    flow.model.parse_resume = Mock(
        return_value=RESULT.replace("alex@example.com", "other@example.com")
    )
    assert (
        deliver(
            flow, message("<new@example.com>", sender="other@example.com", data=data)
        )["done"]
        == 1
    )
    with Session(flow.engine) as db:
        assert db.query(Candidate).count() == 2
        assert db.get(InboundEmail, 2).error_code == "identity_conflict"
        assert db.query(EmailDraft).count() == 2


def test_bad_attachments(flow):
    with pymupdf.open() as doc:
        doc.new_page()
        blank = doc.tobytes()
    for i, data in enumerate([b"", b"fake", blank]):
        assert (
            deliver(flow, message(f"<bad{i}@example.com>", data=data))["manual_review"]
            == 1
        )
    assert (
        deliver(flow, message("<unknown@example.com>", job="UNKNOWN"))["manual_review"]
        == 1
    )
    flow.limit = 20
    assert deliver(flow, message("<big@example.com>"))["manual_review"] == 1
    flow.model.parse_resume.assert_not_called()
    with Session(flow.engine) as db:
        assert {m.error_code for m in db.query(InboundEmail)} == {
            "missing_attachment",
            "invalid_pdf",
            "no_text",
            "unknown_job",
            "attachment_too_large",
        }


def test_invalid_output(flow):
    flow.model.parse_resume = Mock(return_value="{}")
    assert flow.sync()["manual_review"] == 1
    assert flow.model.parse_resume.call_count == 2
    with Session(flow.engine) as db:
        assert db.query(Candidate).count() == 0


def test_timeout_limit(flow):
    flow.model.parse_resume = Mock(side_effect=TimeoutError)
    for i in range(3):
        assert flow.sync()["retry_wait"] == 1
        assert flow.sync()["retry_wait"] == 0
        with Session(flow.engine) as db:
            row = db.query(InboundEmail).one()
            assert row.attempts == i + 1
            row.next_retry_at = datetime(2000, 1, 1)
            db.commit()
    assert flow.sync()["manual_review"] == 1
    assert flow.model.parse_resume.call_count == 4


def test_restart():
    with TestClient(create_app()) as client:
        intake = client.app.state.intake
        intake.model.parse_resume = Mock(side_effect=SystemExit)
        with pytest.raises(SystemExit):
            intake.sync()
    with TestClient(create_app()) as client:
        intake = client.app.state.intake
        intake.source.get_message = Mock(side_effect=AssertionError)
        assert intake.sync(False)["done"] == 1
        intake.source.get_message.assert_not_called()
        assert client.post("/sync").json()["registered"] == 0
        with Session(intake.engine) as db:
            for table in (InboundEmail, Candidate, Resume, Application):
                assert db.query(table).count() == 1


def test_poll_and_origin():
    with TestClient(create_app(Settings(poll_seconds=1))) as client:
        assert (
            client.post("/sync", headers={"Origin": "https://example.org"}).status_code
            == 403
        )
        for _ in range(40):
            sleep(0.1)
            with Session(client.app.state.engine) as db:
                if db.query(Application).count():
                    break
        else:
            pytest.fail("poll did not run")
        assert client.post("/sync").json()["registered"] == 0


def test_gmail_pages():
    gmail = Gmail(Settings())
    users = gmail.users = Mock()
    users.labels().list().execute.return_value = {
        "labels": [{"name": "VAUX-Applications", "id": "L1"}]
    }
    messages = users.messages()
    messages.list.return_value.execute.side_effect = [
        {"messages": [{"id": "2"}], "nextPageToken": "next"},
        {"messages": [{"id": "1"}]},
    ]
    assert list(gmail.list_messages()) == ["1", "2"]
    messages.list.assert_called_with(userId="me", labelIds=["L1"], pageToken="next")
    messages.get.return_value.execute.return_value = {
        "raw": base64.urlsafe_b64encode(RAW).decode()
    }
    assert gmail.get_message("1") == RAW


def test_late_retry_does_not_replace_newer_submission(flow):
    flow.model.parse_resume.side_effect = [TimeoutError(), RESULT, RESULT]
    assert flow.sync()["retry_wait"] == 1
    assert deliver(flow, message("<later@example.com>"))["done"] == 1
    with Session(flow.engine) as db:
        db.get(InboundEmail, 1).next_retry_at = datetime(2000, 1, 1)
        db.commit()
    assert flow.sync(False)["manual_review"] == 1
    with Session(flow.engine) as db:
        assert db.get(InboundEmail, 1).error_code == "newer_submission_exists"
        assert (
            db.query(Application).one().resume_id == db.get(InboundEmail, 2).resume_id
        )


def test_openai_sdk_offline():
    import json

    import httpx
    from openai import OpenAI

    from backend.integrations.openai_client import OpenAIModel

    def respond(request):
        payload = json.loads(request.content)
        assert payload["store"] is False
        assert payload["text"]["format"]["type"] == "json_schema"
        return httpx.Response(
            200,
            json={
                "id": "resp_test",
                "created_at": 1,
                "object": "response",
                "model": "test",
                "status": "completed",
                "output": [
                    {
                        "id": "msg_test",
                        "type": "message",
                        "role": "assistant",
                        "status": "completed",
                        "content": [
                            {"type": "output_text", "text": RESULT, "annotations": []}
                        ],
                    }
                ],
            },
        )

    model = OpenAIModel(Settings(ai_provider="openai", openai_api_key="test-only"))
    model.client.close()
    with OpenAI(
        api_key="fake", http_client=httpx.Client(transport=httpx.MockTransport(respond))
    ) as client:
        model.client = client
        assert json.loads(model.parse_resume(["test"], "abc"))["phone"] is None
