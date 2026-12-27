from types import SimpleNamespace
from unittest.mock import Mock

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from backend.config import Settings
from backend.demo import seed
from backend.integrations.local import ROOT
from backend.integrations.openai_client import OpenAIModel
from backend.main import create_app
from backend.models import Approval, EmailDraft, ModelCall, Resume, WorkflowEvent
from backend.schemas import Profile
from backend.services.usage import estimate
from backend.workflows.approval import fingerprint


def test_person_search(tmp_path):
    with TestClient(create_app(seed(tmp_path))) as c:
        c.post("/sync")
        html = c.get("/candidates").text
        assert html.count("Alex Chen") == 1 and "林安" in html

        def search(**data):
            return c.post("/candidates/search", json=data).text

        assert "林安" in search(term="林")
        assert "Alex Chen" not in search(term="林")
        assert "林安" not in search(term="alex@")
        assert "Alex Chen" in search(term="fastapi")
        assert "林安" not in search(job=2)
        assert "没有找到候选人" in search(term="%")
        assert "没有找到候选人" in search(stage="interview")
        assert "其他申请" in c.get("/applications/1").text
        assert "人工核对" in c.get("/intake/4/events").text
        assert c.get("/intake/4/review").status_code == 409


def test_manual_review_and_timeline():
    import json
    from hashlib import sha256

    with TestClient(create_app()) as c:
        flow = c.app.state.intake
        flow.model.responses.clear()
        assert c.post("/sync").json()["manual_review"] == 1
        assert "对照建档" in c.get("/applications").text
        assert "Alex Chen" in c.get("/intake/1/review").text
        profile = json.loads((ROOT / "model_responses/A1.json").read_text())
        body = {"digest": "wrong", "profile": profile}
        endpoint = "/intake/1/review"
        assert c.post(endpoint, json=body).status_code == 409
        body["digest"] = sha256((ROOT / "resumes/A1.pdf").read_bytes()).hexdigest()
        profile["skills"].append("COBOL")
        assert c.post(endpoint, json=body).status_code == 422
        profile["skills"].pop()
        assert c.post(endpoint, json=body).json() == {"application_id": 1}
        assert c.post(endpoint, json=body).status_code == 409
        with Session(flow.engine) as db:
            assert db.query(Resume).one().parsed_json["sources"]["links.0"] == 2
            assert db.query(Approval).count() == 0
            draft = db.query(EmailDraft).one()
            digest = fingerprint(draft)
        c.patch("/applications/1", json={"stage": "interview"})
        c.post(
            "/drafts/1/approve-and-send",
            json={"version": 1, "content_hash": digest, "mode": "dry_run"},
        )
        html = c.get("/applications/1").text
        assert "人工核对并建档" in html and "模拟发送完成" in html
        with Session(flow.engine) as db:
            events = db.query(WorkflowEvent).order_by(WorkflowEvent.id).all()
            assert [e.action for e in events][-4:] == [
                "stage",
                "approved",
                "sending",
                "simulated",
            ]
            assert not any("alex@" in str(e.detail) for e in events)


def test_cost_summary_and_failures():
    import pytest

    with TestClient(create_app()) as c:
        engine = c.app.state.engine
        model = OpenAIModel(Settings(openai_api_key="test"), engine)
        model.client.close()
        model.client = Mock()
        tokens = SimpleNamespace(
            input_tokens=1000,
            output_tokens=20,
            input_tokens_details=SimpleNamespace(cached_tokens=200),
        )
        model.client.responses.parse.side_effect = [
            SimpleNamespace(
                usage=tokens,
                output_parsed=Profile.model_validate_json(
                    (ROOT / "model_responses/A1.json").read_text()
                ),
            ),
            TimeoutError,
        ]
        model.parse_resume(["private resume"], "test")
        with pytest.raises(TimeoutError):
            model.parse_resume(["private resume"], "test")
        with Session(engine) as db:
            good, bad = db.query(ModelCall).order_by(ModelCall.id).all()
            assert good.cost_nano_usd == 705000
            assert bad.success == 0 and bad.cost_nano_usd is None
            assert "private resume" not in str(vars(good))
        assert estimate("another-model", 1000, 0, 10) is None
        html = c.get("/usage").text
        assert "1 / 2" in html and "0.000705" in html and "private resume" not in html


def test_new_pdf_end_to_end(tmp_path):
    from email.message import EmailMessage
    from hashlib import sha256

    import pymupdf

    from backend.models import Application, Candidate

    with pymupdf.open() as doc:
        for lines in [
            [
                "Mira O'Neil",
                "mira+demo@example.com",
                "Phone: +1 (202) 555-0148",
                "Education",
                "Sample University / BSc Computing / 2018",
                "Experience",
                "Ocean Lab / QA Analyst / 2018-09 to 2020-05",
            ],
            [
                "Example Robotics / Senior Engineer / 2020-06 to present",
                "Skills",
                "Python, C++, SQL",
                "Portfolio",
                "https://example.org/CaseStudy?v=2",
            ],
        ]:
            page = doc.new_page()
            for i, line in enumerate(lines):
                page.insert_text((40, 48 + i * 34), line)
        pdf = doc.tobytes()
    msg = EmailMessage()
    msg["From"] = "Mira <mira+demo@example.com>"
    msg["Subject"] = "[BACKEND] application"
    msg["Message-ID"] = "<new-sample@example.com>"
    msg.set_content("Test")
    msg.add_attachment(pdf, maintype="application", subtype="pdf", filename="CV.PDF")
    (tmp_path / "custom.eml").write_bytes(msg.as_bytes())
    profile = {
        "name": "Mira O'Neil",
        "email": "mira+demo@example.com",
        "phone": "+1 (202) 555-0148",
        "education": [
            {"school": "Sample University", "degree": "BSc Computing", "year": 2018}
        ],
        "experience": [
            {
                "company": "Ocean Lab",
                "role": "QA Analyst",
                "start": "2018-09",
                "end": "2020-05",
            },
            {
                "company": "Example Robotics",
                "role": "Senior Engineer",
                "start": "2020-06",
                "end": None,
            },
        ],
        "skills": ["Python", "C++", "SQL"],
        "links": ["https://example.org/CaseStudy?v=2"],
        "evidence": [],
    }
    with TestClient(create_app(Settings(fixture_dir=tmp_path))) as c:
        assert c.post("/sync").json()["manual_review"] == 1
        result = c.post(
            "/intake/1/review",
            json={"digest": sha256(pdf).hexdigest(), "profile": profile},
        )
        assert result.status_code == 200, result.text
        with Session(c.app.state.engine) as db:
            parsed = db.query(Resume).one().parsed_json
            assert {k: parsed[k] for k in profile} == profile
            assert parsed["sources"]["experience.0"] == 1
            assert (
                parsed["sources"]["experience.1"] == parsed["sources"]["links.0"] == 2
            )
            assert db.query(Candidate).one().phone == profile["phone"]
            assert db.query(Application).one().stage == "applied"
            assert db.query(EmailDraft).one().recipient == profile["email"]
            assert db.query(Approval).count() == 0


def test_draft_generation_does_not_reopen_closed_application(monkeypatch):
    from backend.models import Application
    from backend.services import email_writer

    with TestClient(create_app()) as c:
        write = email_writer.write

        def close_while_writing(*args):
            with Session(c.app.state.engine) as db, db.begin():
                db.get(Application, 1).stage = "closed"
            return write(*args)

        monkeypatch.setattr(email_writer, "write", close_while_writing)
        assert c.post("/sync").json()["done"] == 1
        with Session(c.app.state.engine) as db:
            assert db.query(EmailDraft).count() == 0


def test_legacy_profile_readonly_and_versions():
    with TestClient(create_app()) as c:
        c.post("/sync")
        with Session(c.app.state.engine) as db, db.begin():
            resume = db.query(Resume).one()
            resume.parsed_json = {
                k: v for k, v in resume.parsed_json.items() if k != "sources"
            }
        assert 'class="source" href="#page-2"' in c.get("/applications/1").text
        with Session(c.app.state.engine) as db:
            assert "sources" not in db.query(Resume).one().parsed_json


def test_automatic_retries_and_cache_events(tmp_path):
    with TestClient(create_app(seed(tmp_path))) as c:
        flow = c.app.state.intake
        reply = (ROOT / "model_responses/B1.json").read_text()
        flow.model.parse_resume = Mock(side_effect=["invalid", reply])
        c.post("/sync")
        with Session(flow.engine) as db:
            assert db.query(WorkflowEvent).filter_by(action="cache_hit").count() == 2
            assert db.query(WorkflowEvent).filter_by(action="parse_retry").count() == 1
        assert "重新提取" in c.get("/applications/3").text
