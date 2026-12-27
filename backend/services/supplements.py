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
