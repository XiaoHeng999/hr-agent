"""Exercise both scheduled jobs against the same isolated recruiting pipeline."""
from datetime import UTC, datetime
from threading import Event

from apscheduler.events import EVENT_JOB_EXECUTED
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from backend.config import Settings
from backend.demo import add_sample
from backend.main import create_app
from backend.models import Application, DailyReport, EmailDraft, ModelCall, Resume
from backend.workflows.approval import fingerprint


def test_delivery(tmp_path, monkeypatch):
    import backend.main as main

    setup = main.setup
    events = {key: Event() for key in ("poll", "daily")}

    def capture(engine, cfg):
        nonlocal scheduler
        intake, scheduler = setup(engine, cfg)
        scheduler.add_listener(
            lambda event: events[event.job_id].set() if event.job_id in events else None,
            EVENT_JOB_EXECUTED,
        )
        return intake, scheduler

    scheduler = None
    monkeypatch.setattr(main, "setup", capture)
    add_sample(tmp_path, 1)
    add_sample(tmp_path, 2)
    cfg = Settings(_env_file=None, fixture_dir=tmp_path, poll_seconds=3600,
                   database_url=f"sqlite:///{tmp_path}/test.db")
    with TestClient(create_app(cfg)) as client:
        scheduler.modify_job("poll", next_run_time=datetime.now(UTC))
        assert events["poll"].wait(10)
        with Session(client.app.state.engine) as db:
            profile = db.query(Resume).one().parsed_json
            assert all(profile[k] for k in ("name", "email", "education", "experience", "skills", "links"))
            items = db.query(Application).one().analysis_json["items"]
            assert any(i["quote"] and i["page"] for i in items)
            assert all(i["question"] for i in items)
            draft = db.query(EmailDraft).one()
            assert draft.status == "pending" and profile["name"] in draft.body
            data = dict(version=draft.version, content_hash=fingerprint(draft), mode="dry_run")
            url = f"/drafts/{draft.id}/approve-and-send"
        assert client.post(url, json=data).json()["status"] == "simulated"
        scheduler.modify_job("daily", next_run_time=datetime.now(UTC))
        assert events["daily"].wait(10)
        with Session(client.app.state.engine) as db:
            metrics = db.query(DailyReport).one().metrics_json
            assert metrics["new_candidates"] == metrics["new_applications"] == 1
            assert metrics["duplicates"] == 1
            assert metrics["pending"] == metrics["sent"] == 0
            assert db.query(ModelCall).count() == 0
