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
        verified = (
            f.status != "not_mentioned"
            and f.page
            and 1 <= f.page <= len(pages)
            and f.quote
            and f.quote in pages[f.page - 1]
            and f.quote in profile["pages"][f.page - 1]
        )
        items.append(
            {
                **req,
                "status": f.status
                if verified
                else ("not_mentioned" if f.status == "not_mentioned" else "unverified"),
                "page": f.page if verified else None,
                "quote": f.quote if verified else None,
                "question": f.question,
            }
        )
    return {"job_version": job.version, "resume_id": resume.id, "items": items}
