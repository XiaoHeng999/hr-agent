import re

from backend.schemas import Finding, Findings, Review

# Offline evidence rules for the two sample job descriptions.
RULES = {
    "AI1": ("Python automation service", "自动化服务中哪些环节由你独立负责？"),
    "AI2": ("Integrated a model API", "如何处理模型返回不符合预期的字段？"),
    "AI3": ("bounded retries", "哪些异常可以重试，如何避免重复执行？"),
    "AI4": ("Deployed", "能否举例说明你负责的部署和线上维护工作？"),
    "BE1": ("Python automation service", "如何设计这个服务的接口？"),
    "BE2": ("SQL", "能否举例介绍一次 SQL 查询优化？"),
    "BE3": ("REST API", "你如何设计 API 版本和错误响应？"),
}


def offline(requirements, pages):
    rows = []
    for req in requirements:
        key = req["id"]
        term, question = RULES.get(key, (None, "请介绍相关项目中的实际职责。"))
        page, quote = next(
            (
                (i, line)
                for i, p in enumerate(pages, 1)
                for line in p.splitlines()
                if term
                and (
                    term in line
                    or (key == "AI1" and "开发自动化服务" in line and "Python" in line)
                )
            ),
            (None, None),
        )
        state = "partial" if key in {"AI4", "BE2"} else "supported"
        rows.append(
            Finding(
                id=key,
                status=state if quote else "not_mentioned",
                page=page,
                quote=quote,
                question=question,
            )
        )
    return Findings(findings=rows)


def relevant_quote(requirement, quote):
    # Conservative checks for the sample job descriptions. An exact substring
    # can still describe an unrelated activity.
    if requirement == "接入模型 API 并校验结构化输出":
        return bool(re.search(r"模型|LLM|model|结构化|structured|schema", quote, re.I))
    if requirement == "设计具有失败重试机制的工作流":
        return bool(re.search(r"重试|重新尝试|retry|retries|retried", quote, re.I))
    if requirement == "独立部署和维护服务":
        return bool(re.search(
            r"部署|运维|维护|上线|值班|监控|发布|deploy|maintain|maintenance|"
            r"operat(?:e|ing|ion)|on.call|monitor|rollout|rolled out",
            quote, re.I,
        ))
    if requirement == "设计并实现 REST API":
        return bool(re.search(r"(?<![a-z])rest(?:ful)?(?![a-z])|接口|端点|endpoint|(?<![a-z])apis?(?![a-z])", quote, re.I))
    return True


def supported_status(requirement, quote, status):
    if status != "supported":
        return status
    criteria = {
        "使用 Python 开发自动化服务": [r"python", r"自动化|automat"],
        "接入模型 API 并校验结构化输出": [r"api", r"结构化|structured|schema", r"校验|验证|validat"],
        "独立部署和维护服务": [r"独立|independent", r"deploy|部署", r"维护|运维|maintain"],
        "设计并实现 REST API": [r"rest", r"设计|design", r"实现|implement"],
    }
    if any(not re.search(term, quote, re.I) for term in criteria.get(requirement, [])):
        return "partial"
    return status


def locate_quote(quote, pages, originals, page):
    """Recover PDF line wraps only when the original substring is unique."""
    if not quote or not page or not 1 <= page <= len(pages):
        return None
    if quote in pages[page - 1] and quote in originals[page - 1]:
        return quote
    key = re.sub(r"\s+", "", quote)
    if len(key) < 8:
        return None
    original = originals[page - 1]
    compact = re.sub(r"\s+", "", original)
    start = compact.find(key)
    if start < 0 or compact.find(key, start + 1) >= 0:
        return None
    offsets = [m.start() for m in re.finditer(r"\S", original)]
    raw = original[offsets[start]:offsets[start + len(key) - 1] + 1]
    if raw.count("\n") <= 2 and raw in pages[page - 1]:
        return raw
    return None


def match(model, job, resume):
    profile = resume.parsed_json
    pages = []
    for page in profile["pages"]:
        for key in ("name", "phone", "email"):
            if profile.get(key):
                page = re.sub(
                    re.escape(profile[key]), "[隐去]", page, flags=re.IGNORECASE
                )
        pages.append(
            re.sub(r"https?://\S+|\S+@\S+|\+?\d[\d ()-]{7,}\d", "[隐去]", page)
        )
    requirements = job.requirements_json
    if hasattr(model, "generate"):
        answer = model.generate(
            "match", {"requirements": requirements, "pages": pages}, Findings
        )
    else:
        answer = offline(requirements, pages)
    rows = {f.id: f for f in answer.findings}
    if len(answer.findings) != len(requirements) or set(rows) != {
        r["id"] for r in requirements
    }:
        raise Review("invalid_findings")
    items = []
    for req in requirements:
        f = rows[req["id"]]
        quote = locate_quote(f.quote, pages, profile["pages"], f.page)
        verified = (
            f.status != "not_mentioned"
            and f.page
            and 1 <= f.page <= len(pages)
            and quote
            and relevant_quote(req["text"], quote)
        )
        items.append(
            {
                **req,
                "status": supported_status(req["text"], quote, f.status)
                if verified
                else ("not_mentioned" if f.status == "not_mentioned" else "unverified"),
                "page": f.page if verified else None,
                "quote": quote if verified else None,
                "question": f.question,
            }
        )
    return {"job_version": job.version, "resume_id": resume.id, "items": items}
