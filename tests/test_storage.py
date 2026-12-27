import json
from email import policy
from email.parser import BytesParser
from pathlib import Path

import pymupdf
import pytest
from sqlalchemy import inspect, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.database import create_database, initialize_database
from backend.models import Application, Candidate, InboundEmail, Job, Resume


def test_sample():
    root = Path(__file__).resolve().parents[1] / "fixtures"
    msg = BytesParser(policy=policy.default).parsebytes(
        (root / "emails/M1.eml").read_bytes()
    )
    (attachment,) = msg.iter_attachments()
    data = attachment.get_payload(decode=True)
    assert data == (root / "resumes/A1.pdf").read_bytes()
    result = json.loads((root / "model_responses/A1.json").read_text())
    assert result["phone"] is None
    assert result["email"] in msg["From"]
    with pymupdf.open(stream=data, filetype="pdf") as pdf:
        assert len(pdf) == 2
        assert result["links"][0] in pdf[1].get_text()
        for item in result["evidence"]:
            assert item["quote"] in pdf[item["page"] - 1].get_text()


def test_schema_and_uniqueness():
    engine = create_database("sqlite:///test.db")
    initialize_database(engine)
    initialize_database(engine)
    assert set(inspect(engine).get_table_names()) == {
        "jobs",
        "candidates",
        "resumes",
        "applications",
        "inbound_emails",
        "email_drafts",
        "approvals",
        "daily_reports",
        "workflow_events",
        "model_calls",
    }
    with Session(engine) as session:
        jobs = session.scalars(select(Job).order_by(Job.code)).all()
        assert [job.code for job in jobs] == ["AI-ENG", "BACKEND"]

        def save(row):
            with session.begin_nested():
                session.add(row)
                session.flush()
            return row.id

        mail = {"mailbox": "jobs@example.com", "message_id": "M1"}
        save(InboundEmail(**mail))
        with pytest.raises(IntegrityError):
            save(InboundEmail(**mail))
        cid = save(Candidate(normalized_email="alex@example.com"))
        resume = {
            "candidate_id": cid,
            "file_hash": "abc",
            "parser_version": "1",
            "storage_key": "A1",
            "parsed_json": {},
        }
        rid = save(Resume(**resume))
        with pytest.raises(IntegrityError):
            save(Resume(**resume))
        application = {"candidate_id": cid, "resume_id": rid, "job_version": 1}
        first = Application(**application, job_id=jobs[0].id)
        save(first)
        with pytest.raises(IntegrityError):
            save(Application(**application, job_id=jobs[0].id))
        save(Application(**application, job_id=jobs[1].id))
        first.stage = "closed"
        save(Application(**application, job_id=jobs[0].id))
    engine.dispose()
