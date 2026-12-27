from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from pydantic import ValidationError

from backend.config import Settings
from backend.integrations.openai_client import OpenAIModel
from backend.schemas import Profile
from backend.integrations.local import ROOT
from backend.verify import status


def test_deepseek():
    with pytest.raises(ValidationError):
        Settings(ai_provider="deepseek")
    cfg = Settings(ai_provider="deepseek", deepseek_api_key="dummy")
    assert status(cfg)["model_key_present"]
    model = OpenAIModel(cfg)
    assert model.client.base_url.host == "api.deepseek.com"
    model.client.close()
    model.client = Mock()
    call = model.client.chat.completions.create
    msg = SimpleNamespace(content=(ROOT / "model_responses/A1.json").read_text())
    call.return_value.choices = [SimpleNamespace(message=msg, finish_reason="stop")]
    assert model.generate("parse", ["test"], Profile).name == "Alex Chen"
    assert call.call_args.kwargs["model"] == "deepseek-flash"
    msg.content = "{}"
    with pytest.raises(ValidationError):
        model.generate("parse", ["test"], Profile)


def test_exact_but_irrelevant_quote_is_withheld():
    from backend.schemas import Finding, Findings
    from backend.services.job_matcher import match

    quote = "Built a Python automation service using FastAPI and SQL."
    requirements = [
        {"id": "AI4", "text": "独立部署和维护服务"},
        {"id": "BE3", "text": "设计并实现 REST API"},
    ]
    job = SimpleNamespace(requirements_json=requirements, version=1)
    resume = SimpleNamespace(id=1, parsed_json={"pages": [quote]})
    model = Mock()
    model.generate.return_value = Findings(findings=[
        Finding(id=req["id"], status="partial", page=1, quote=quote, question="请举例")
        for req in requirements
    ])
    for item in match(model, job, resume)["items"]:
        assert item["status"] == "unverified"
        assert item["quote"] is None and item["page"] is None


def test_wrapped_evidence_and_partial_matches():
    from backend.services.job_matcher import locate_quote, relevant_quote, supported_status

    pages = ["使用 Python 开发自动\n化服务"]
    assert locate_quote("使用 Python 开发自动化服务", pages, pages, 1) == pages[0]
    assert locate_quote("使用 Python 开发自动化服务", ["隐去"], pages, 1) is None
    assert not relevant_quote("设计具有失败重试机制的工作流", "有断点恢复能力")
    assert not relevant_quote("接入模型 API 并校验结构化输出", "异步抽取、校验和更新")
    assert supported_status("使用 Python 开发自动化服务", "Python 网关", "supported") == "partial"


def test_deepseek_estimate():
    from backend.services.usage import estimate

    assert estimate("deepseek-flash", 100, 20, 15) == 80*300 + 20*6 + 15*1200
    assert estimate("deepseek-v4-pro", 100, 0, 10) == 100*1320 + 10*3960
    assert estimate("deepseek-flash", 10, None, 1) is None
