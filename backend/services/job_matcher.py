import re

from backend.schemas import Finding, Findings, Review

# Bilingual action vocabulary; no job IDs or full job descriptions.
ACTIONS = {
    "retry": r"重试|重新尝试|\bretr(?:y|ies|ied|ying)\b",
    "deploy": r"部署|上线|发布|\bdeploy\w*|rollout",
    "maintain": r"运维|维护|监控|\bmaint(?:ain|enance)\w*|monitor\w*",
    "independent": r"独立|independent\w*",
    "automation": r"自动化|\bautomat\w*",
    "rest": r"\brest(?:ful)?\b",
    "model": r"模型|\bllm\b|\bmodel\b",
    "structured": r"结构化|structured|schema",
    "validate": r"校验|验证|validat\w*",
    "query": r"查询|\bquer(?:y|ies)\b",
}
NEGATED = re.compile(r"从未|未曾|没有使用|无相关|未使用|未负责|不会|不熟悉|\b(?:no|never|without|not)\b", re.I)


def concepts(text):
    tokens = {word.lower() for word in re.findall(r"[A-Za-z][A-Za-z0-9+#.\-]*", text)
              if len(word) > 1 and word.lower() not in {"the", "and", "or", "with", "in", "of", "to", "for"}}
    for action, pattern in ACTIONS.items():
        if re.search(pattern, text, re.I | re.ASCII):
            tokens.add(action)
    return tokens


def relevant_quote(requirement, quote):
    if NEGATED.search(quote):
        return False
    need, have = concepts(requirement), concepts(quote)
    if "retry" in need and "retry" not in have:
        return False
    if "rest" in need and "rest" not in have:
        return False
    if need & {"deploy", "maintain"} and not have & {"deploy", "maintain"}:
        return False
    if need & {"model", "structured"} and not have & {"model", "structured"}:
        return False
    if not need:
        return any(pair in quote for pair in re.findall(r"(?=([一-鿿]{2}))", requirement))
    return bool(need & have)


def supported_status(requirement, quote, status):
    if status == "supported" and not concepts(requirement) <= concepts(quote):
        return "partial"
    return status


def offline(requirements, pages):
    # Lexical matches alone are only partial evidence.
    lines = [(i, line) for i, p in enumerate(pages, 1) for line in p.splitlines() if line.strip()]
    rows = []
    for req in requirements:
        text = req["text"]
        need = concepts(text)
        candidates = [(len(need & concepts(line)) + int(text in line), i, line)
                      for i, line in lines if relevant_quote(text, line)]
        score, page, quote = max(candidates, default=(0, None, None), key=lambda x: x[0])
        rows.append(Finding(
            id=req["id"], status="partial" if score else "not_mentioned",
            page=page if score else None, quote=quote if score else None,
            question=f"关于「{text}」，请说明你在具体项目中的职责和验证结果。",
        ))
    return Findings(findings=rows)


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
