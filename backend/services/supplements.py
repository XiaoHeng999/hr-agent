"""Only publish supplemental facts anchored to the current resume."""
import re
from backend.schemas import Review
from backend.services.layout import indexed_pages


def validate_sections(profile, pages, refs, *, normalize=False):
    if not profile.sections:
        return
    rows = {row["id"]: row["text"] for page in indexed_pages(pages) for row in page}
    titles = {s.source_id for s in profile.sections if s.title in rows.get(s.source_id, "")}
    positions = {key: i for i, key in enumerate(rows)}
    accepted = []
    for section in profile.sections:
        sid = section.source_id
        if sid not in rows or section.title not in rows[sid]:
            if normalize:
                continue
            raise Review("unverified_section")
        key = f"sections.{len(accepted)}"
        page, line = map(int, re.findall(r"\d+", sid))
        refs[key], refs[key + ".line"] = page, line
        facts = []
        for attr in section.attributes:
            aid = attr.source_id
            raw = rows.get(aid, "")
            pos = positions.get(aid, -1)
            start = positions[sid]
            valid = (
                aid.startswith(f"p{page}_") and start <= pos <= start + 20
                and not any(start < positions[t] <= pos for t in titles)
                and all(t in raw for t in (attr.label, attr.value, attr.unit, attr.condition) if t)
                and re.search(r"(?<![\d.])" + re.escape(attr.value) + r"(?!\d|\.\d)", raw)
            )
            if not valid:
                if normalize:
                    continue
                raise Review("unverified_section")
            field = f"{key}.attributes.{len(facts)}"
            refs[field] = page
            refs[field + ".line"] = int(aid.split("_l")[1])
            facts.append(attr)
        if normalize:
            section.attributes = facts
        accepted.append(section)
    if normalize:
        profile.sections = accepted


def retry_facts(model, profile, pages, original):
    """One bounded call for incomplete supplemental items, never for identity."""
    import logging
    from backend.schemas import Supplements

    def key(s):
        return (s.source_id, s.title, s.category)

    previous = {key(s): s for s in original}
    missing = [s for s in profile.sections
               if len(previous[key(s)].attributes) > len(s.attributes)]
    if not missing or not getattr(type(model), "generate", None):
        return
    rows = {r["id"]: r["text"] for page in indexed_pages(pages) for r in page}
    requests = []
    for section in missing[:5]:
        page, line = map(int, re.findall(r"\d+", section.source_id))
        ids = [f"p{page}_l{i}" for i in range(line, line + 12)]
        requests.append(dict(category=section.category, title=section.title,
                             source_id=section.source_id,
                             rows={i: rows[i][:500] for i in ids if i in rows}))
    try:
        result = model.generate("repair", requests, Supplements)
    except Exception:
        # A failed optional repair must not replay the main extraction.
        logging.getLogger(__name__).warning("supplement_repair_failed")
        return
    requested = {r["source_id"]: r["rows"] for r in requests}
    for item in missing:
        for candidate in result.sections:
            if key(item) != key(candidate) or item.source_id not in requested:
                continue
            for fact in candidate.attributes:
                if fact.source_id in requested[item.source_id] and fact not in item.attributes:
                    if len(item.attributes) < len(previous[key(item)].attributes):
                        item.attributes.append(fact)
    validate_sections(profile, pages, {}, normalize=True)


def uncovered_lines(pages, refs, profile):
    """Index text without a direct citation, not a claim of missing semantics."""
    cited = {(refs[k[:-5]], n) for k, n in refs.items()
             if k.endswith(".line") and k[:-5] in refs}
    for e in profile.evidence:
        for line, text in enumerate(pages[e.page-1].splitlines(), 1):
            if e.quote in text:
                cited.add((e.page, line))
    return [[p, n] for p, page in enumerate(pages, 1)
            for n, line in enumerate(page.splitlines(), 1)
            if line.strip() and (p, n) not in cited]
