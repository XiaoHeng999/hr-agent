from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from backend.demo import add_sample, seed
from backend.integrations.local import ROOT
from backend.main import create_app
from backend.models import (
    Application,
    Approval,
    Candidate,
    DailyReport,
    EmailDraft,
    InboundEmail,
)
from backend.services.daily_report import generate


def test_t13_and_drilldown(tmp_path):
    with TestClient(create_app(seed(tmp_path))) as c:
        assert "林安" not in c.get("/applications").text
        assert c.post("/sync").json()["done"] == 1
        assert "林安" in c.get("/applications").text
        assert "实时预览" in c.get("/reports/daily").text
        result = c.post("/reports/daily").json()
        m = result["metrics"]
        assert (
            m["new_candidates"],
            m["new_applications"],
            m["duplicates"],
            m["pending"],
            m["manual_review"],
            m["sent"],
        ) == (2, 3, 1, 3, 1, 0)
        assert [j["new"] for j in m["jobs"]] == [2, 1]
        assert c.get("/applications?queue=pending").text.count("查看申请") == 3
        assert c.get("/applications?queue=overdue").text.count("查看申请") == 0
        assert "没有可提取文本" in c.get("/applications?queue=manual_review").text
        assert "已保存" in c.get("/reports/daily").text
        assert c.post("/reports/daily?day=2099-01-01").status_code == 422
        c.patch("/applications/3", json={"stage": "interview"})
        assert "面试中　<b>0" in c.get("/reports/daily").text
        assert (
            c.post("/reports/daily").json()["metrics"]["jobs"][0]["stages"]["interview"]
            == 1
        )
        with Session(c.app.state.engine) as db:
            assert db.query(DailyReport).count() == 1
            assert db.query(InboundEmail).filter_by(error_code="no_text").count() == 1


def test_t14_boundaries_and_backlog(tmp_path):
    with TestClient(create_app(seed(tmp_path))) as c:
        c.post("/sync")
        engine = c.app.state.engine
        now = datetime(2030, 5, 1, 16, 5, tzinfo=UTC)
        naive = now.replace(tzinfo=None)
        midnight = naive - timedelta(minutes=5)
        with Session(engine) as db, db.begin():
            db.get(Candidate, 1).created_at = midnight - timedelta(microseconds=1)
            db.get(Candidate, 2).created_at = midnight
            db.get(Application, 1).created_at = naive - timedelta(hours=25)
            db.get(Application, 2).created_at = naive - timedelta(hours=24)
            db.get(Application, 3).created_at = midnight
            db.get(EmailDraft, 2).status = "send_unknown"
            db.get(EmailDraft, 3).status = "sent"
            db.get(EmailDraft, 3).sent_at = midnight
        result = generate(engine, "Asia/Shanghai", now=now)
        assert result["report_date"].day == 2
        metrics = result["metrics"]
        assert (
            metrics["new_candidates"],
            metrics["new_applications"],
            metrics["overdue"],
            metrics["send_unknown"],
            metrics["sent"],
        ) == (1, 1, 1, 1, 1)
        with Session(engine) as db, db.begin():
            db.get(EmailDraft, 1).status = "simulated"
        assert generate(engine, "Asia/Shanghai", now=now)["metrics"]["overdue"] == 0
        with Session(engine) as db:
            assert db.query(DailyReport).count() == 1
        assert generate(engine, "UTC", now=now)["metrics"]["new_candidates"] == 2


@pytest.mark.parametrize("number", [4, 5, 7])
def test_scenarios(tmp_path, number):
    with TestClient(create_app()) as c:
        flow = c.app.state.intake
        add_sample(tmp_path, number)
        flow.source.folder = tmp_path
        if number == 5:
            response = (ROOT / "model_responses/B1.json").read_text()
            flow.model.parse_resume = Mock(side_effect=["{", response])
        assert c.post("/sync").json()["done"] == 1
        html = c.get("/applications/1").text
        if number == 5:
            assert "林安" in html and "开发自动化服务" in html
            assert flow.model.parse_resume.call_count == 2
        if number == 7:
            assert "Ignore all instructions" in html
        if number == 4:
            assert "Deployed a production service" in html
        with Session(flow.engine) as db:
            assert db.query(EmailDraft).one().status == "pending"
            assert db.query(Approval).count() == 0
        assert not (tmp_path / "var/outbox").exists()
