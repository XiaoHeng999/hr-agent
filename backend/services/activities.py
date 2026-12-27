"""Bind optional job and project details to local source spans."""
import re

from backend.schemas import Review
from backend.services.job_matcher import locate_quote
from backend.services.grounding import BARE_REPO, URL, clean, date_value, has_term

SECTION = re.compile(
    r"^(?:\d{1,2}[.、 ]*)?(实习经历|实习经验|internships?|internship experience|"
    r"工作经历|工作经验|employment|work experience|professional experience|"
    r"项目经历|项目经验|(?:selected )?projects|教育背景|education|"
    r"专业技能|技能|skills|联系方式|论文\s*/\s*研究经历|research|publications)[: ]*$", re.I
)


def section(line):
    match = SECTION.fullmatch(line)
    if not match:
        return None
    label = match[1].lower()
    if label.startswith(("实习", "intern")):
        return "internship"
    if label.startswith(("工作", "employment", "work", "professional")):
        return "employment"
    if label.startswith(("项目", "projects", "selected")):
        return "project"
    return "other"


def classify(line, heading):
    if re.search(r"实习|\bintern(?:ship)?\b", line, re.I) or heading == "internship":
        return "internship"
    if heading == "employment" or re.search(r"全职|\bfull.time\b", line, re.I):
        return "employment"
    return None


def bind(profile, pages, refs, *, normalize=False):
    """Discard unsupported model details. Reject unsupported manual edits."""
    lines = []
    heading = None
    for p, text in enumerate(pages, 1):
        for n, raw in enumerate(text.splitlines(), 1):
            line = clean(raw)
            heading = section(line) or heading
            lines.append((p, n, line, heading, raw))
    starts = {}
    for i, job in enumerate(profile.experience):
        key = f"experience.{i}"
        index = next(j for j, (p, n, *_) in enumerate(lines)
                     if (p, n) == (refs[key], refs[key + ".line"]))
        starts[index] = (key, job)
        if normalize or job.kind:
            kind = classify(lines[index][2], lines[index][3])
            if not normalize and job.kind != kind:
                raise Review("unverified_record")
            job.kind = kind

    # Bound a nested project by the closest explicit work header.
    owner = None
    owners = {}
    for j, (_, _, line, _, _) in enumerate(lines):
        if section(line):
            owner = None
        if j in starts:
            owner = starts[j][1].company
        owners[j] = owner

    projects = []
    for project in profile.projects:
        title = clean(project.name).casefold()
        hits = [j for j, (_, _, line, _, _) in enumerate(lines)
                if line.casefold().startswith(title) and has_term(line, title)
                and not section(line) and j not in starts
                and not re.search(r"续页|续写|[（(]续[）)]|continued", line, re.I)]
        if len(hits) > 1:
            # A repeat on another page is ambiguous without dated evidence.
            fields = [x for x in (project.start, project.end, project.role) if x]
            if fields:
                hits = [j for j in hits if all(has_term(lines[j][2], x) for x in fields)]
            elif project.employer:
                hits = [j for j in hits if owners[j] == project.employer]
        if len(hits) != 1:
            if normalize:
                continue
            raise Review("unverified_record")
        j = hits[0]
        key = f"projects.{len(projects)}"
        if normalize:
            project.employer = owners[j]
        elif project.employer and project.employer != owners[j]:
            raise Review("unverified_record")
        projects.append(project)
        starts[j] = (key, project)
        refs[key], refs[key + ".line"] = lines[j][:2]
    if normalize:
        profile.projects = projects

    for j, (key, item) in starts.items():
        p = lines[j][0]
        block = []
        for k in range(j, len(lines)):
            row = lines[k]
            if row[0] != p and row[1] == 1:
                # Only a marked continuation can extend an activity across pages.
                title = item.name if key.startswith("projects.") else item.company
                if not (has_term(row[2], title) and re.search(
                        r"续页|续写|[（(]续[）)]|continued", row[2], re.I)):
                    break
            if k > j and (k in starts or section(row[2])):
                break
            block.append(row)
        if key.startswith("projects."):
            header = " ".join(row[2] for row in block[:2])
            for field in ("role", "start", "end"):
                value = getattr(item, field)
                if value and not has_term(header, value):
                    if not normalize:
                        raise Review("unverified_record")
                    setattr(item, field, None)
            start, end = date_value(item.start), date_value(item.end)
            if start and end and start > end:
                raise Review("invalid_dates")
        parts = {}
        for row in block:
            parts.setdefault(row[0], []).append(row)
        texts = {page: "\n".join(row[4] for row in part) for page, part in parts.items()}
        for field in ("technologies", "contributions"):
            kept = []
            for value in getattr(item, field):
                number = None
                if field == "technologies":
                    for page, n, line, _, _ in block:
                        if has_term(BARE_REPO.sub("", URL.sub("", line)), value):
                            number = n
                            break
                else:
                    for page, block_text in texts.items():
                        raw = locate_quote(value, [block_text], [block_text], 1)
                        if raw:
                            break
                    if raw:
                        number = parts[page][0][1] + block_text.count("\n", 0, block_text.index(raw))
                        if normalize:
                            value = raw
                        elif value != raw:
                            raise Review("unverified_record")
                if number is None or value in kept:
                    if not normalize:
                        raise Review("unverified_record")
                    continue
                refs[f"{key}.{field}.{len(kept)}"] = page
                refs[f"{key}.{field}.{len(kept)}.line"] = number
                kept.append(value)
            if normalize:
                setattr(item, field, kept)
