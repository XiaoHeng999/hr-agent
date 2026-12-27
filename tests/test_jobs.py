from fastapi.testclient import TestClient
from backend.main import create_app


def test_job_versions():
    data = dict(code="DATA", title="分析师", description="1. SQL 查询；\n2. 数据建模。SQL 查询")
    with TestClient(create_app()) as client:
        first = client.post("/jobs", json=data)
        assert first.status_code == 200
        assert [i["text"] for i in first.json()["items"]] == ["SQL 查询", "数据建模"]
        assert client.post("/jobs", json=data).status_code == 409
        data.update(previous_version=1, description="Python 数据分析")
        assert client.post("/jobs", json=data).json()["code"] == "DATA-V2"
        page = client.get("/jobs").text
        assert "SQL 查询" in page and "Python 数据分析" in page
        data.update(previous_version=5)
        assert client.post("/jobs", json=data).status_code == 409


def test_reworded_requirements():
    from backend.services.job_matcher import offline, relevant_quote
    assert not relevant_quote("工作流需支持重试", "超时后从断点恢复")
    assert not relevant_quote("运维生产系统", "使用 FastAPI 开发服务")
    assert not relevant_quote("Python", "Never used Python")
    found = offline([dict(id="NEW", text="用 SQL 查询数据")],
                    ["Never used SQL", "Built SQL queries."]).findings[0]
    assert found.id == "NEW" and found.quote == "Built SQL queries."
