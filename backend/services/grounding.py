"""Deterministic source checks. Reject ambiguous matches instead of guessing."""

import re
import unicodedata
from datetime import date
from urllib.parse import urlsplit

from pydantic import HttpUrl

from backend.schemas import Review

EMAIL = re.compile(r"[\w.!#$%&'*+/=?^`{|}~-]+@[\w-]+(?:\.[\w-]+)+", re.ASCII)
URL = re.compile(r"https?://[^\s<>\"'，。；、]+", re.IGNORECASE)
BARE_REPO = re.compile(
    r"(?<![\w@./-])(?:github\.com|gitlab\.com|gitee\.com)/[\w.-]+(?:/[\w.-]+)*/?(?=$|[\s,;，。；、])",
    re.I,
)
BARE_SITE = re.compile(r"(?:[a-z0-9-]+\.)+(?:com|org|net|dev|io|app|live|ai|me|cn)/?", re.I)


def visible_links(line):
    # Only accept a bare host on its own line or a complete repository path.
    line = clean(line)
    for url in URL.findall(line):
        yield url.rstrip(".,;!")
    if BARE_SITE.fullmatch(line):
        yield "https://" + line
    for repo in BARE_REPO.findall(URL.sub(" ", line)):
        yield "https://" + repo.rstrip(".,")


PHONE = re.compile(r"(?<![\d+])\+?\d[\d ().-]{5,27}\d(?!\d)")
PHONE_LABEL = re.compile(
    r"(?:电话|手机|联系电话|\b(?:mobile|tel|phone)\b)\s*[:：]?", re.IGNORECASE
)
NEGATION = re.compile(
    r"(?:no experience (?:with|in)|not familiar with|never used|未使用过|不熟悉|不会|未掌握)\s*$",
    re.IGNORECASE,
)
NAME_LABEL = re.compile(r"^(?:(?:full\s+)?name|姓名|名字)\s*[:：]\s*", re.IGNORECASE)
DATE = re.compile(r"(\d{4})(?:[-./年](\d{1,2})(?:[-./月](\d{1,2})日?|月)?)?年?")
PRESENT = {"present", "current", "now", "至今", "目前"}


def clean(text):
    return " ".join(unicodedata.normalize("NFKC", text).split())


def phone_digits(text):
    return re.sub(r"\D", "", text)


def url_key(value):
    try:
        url = urlsplit(value)
    except ValueError:
        raise Review("unverified_link") from None
    if url.username is not None or not url.hostname:
        raise Review("unverified_link")
    return (
        url.scheme.lower(),
        url.netloc.lower(),
        url.path or "/",
        url.query,
        url.fragment,
    )


def has_term(line, value):
    # ASCII token boundaries preserve C++, C#, .NET, and skills touching Chinese text.
    term = clean(str(value))
    if not term:
        return False
    match = re.search(
        r"(?<![a-zA-Z0-9_+#])" + re.escape(term) + r"(?![a-zA-Z0-9_+#]|\.[A-Za-z])",
        line,
        re.IGNORECASE,
    )
    return bool(match and not NEGATION.search(line[: match.start()]))


def date_value(value):
    if not value or value.casefold() in PRESENT:
        return None
    m = DATE.fullmatch(clean(value))
    if not m:
        return None
    try:
        return date(*(int(x or 1) for x in m.groups()))
    except ValueError:
        raise Review("invalid_dates") from None


# Recognize explicit numeric ranges without inferring dates from other records.
MONTH = r"(?:19|20)\d{2}(?:[-./年]\d{1,2}(?:[-./月]\d{1,2}日?|月)?)?"
RANGE = re.compile(
    rf"(?<!\d)({MONTH})\s*(?:to|至(?!今)|[～~–—-])\s*({MONTH}|present|current|now|至今|目前)(?!\d)",
    re.IGNORECASE,
)


def validate_range(span, fields):
    ranges = RANGE.findall(span)
    if not ranges:
        return
    if len(ranges) > 1:
        raise Review("unverified_record")
    first, last = ranges[0]
    if len(fields) == 3:
        if last[:4].isdigit() and fields[-1] != int(last[:4]):
            raise Review("invalid_dates")
        return
    start, end = fields[-2:]
    if start != first or (
        end != last and not (end is None and last.casefold() in PRESENT)
    ):
        raise Review("invalid_dates")


def check_explicit_skills(lines, skills):
    # Only enforce completeness for an unambiguous, delimited skills list.
    for i, (_, line) in enumerate(lines):
        match = re.fullmatch(
            r"(?:technical skills|skills|专业技能|技能)\s*:?\s*(.*)",
            line,
            re.IGNORECASE,
        )
        if not match:
            continue
        value = match[1] or (lines[i + 1][1] if i + 1 < len(lines) else "")
        entries = [
            x.strip().casefold() for x in re.split(r"[,、;]", value) if x.strip()
        ]
        if (
            len(entries) > 1
            and all(re.fullmatch(r"[\w+#.-]{1,30}", x) for x in entries)
            and not set(entries).issubset(skills)
        ):
            raise Review("missing_section")


def education_span(item, span):
    for value in (item.major, item.level, item.status, item.start, item.end):
        if value and not has_term(span, value):
            return False
    start, end = date_value(item.start), date_value(item.end)
    if start and end and start > end:
        raise Review("invalid_dates")
    if end and item.year and end.year != item.year:
        raise Review("invalid_dates")
    for first, last in RANGE.findall(span):
        if (item.start and item.start != first) or (item.end and item.end != last):
            raise Review("invalid_dates")
    return True


def record_page(lines, fields, anchors, education=None, locations=None):
    """Require all supplied fields in a short, contiguous source span on one page."""
    primary, *rest = fields
    for start, (number, line) in enumerate(lines):
        if not has_term(line, primary):
            continue
        span = line
        for offset in range(3):
            if offset:
                if start + offset >= len(lines):
                    break
                p, next_line = lines[start + offset]
                if (
                    p != number
                    or not next_line
                    or any(has_term(next_line, a) for a in anchors)
                ):
                    break
                # A Chinese sentence may wrap directly after a comma.
                continued = (len(fields) == 3 and span.endswith(",")
                             and re.match(r"[一-鿿]", next_line))
                span += ("" if continued else " ") + next_line
            if all(has_term(span, x) for x in rest if x is not None):
                if education and not education_span(education, span):
                    continue
                validate_range(span, fields)
                if locations is not None:
                    locations.append(1 + sum(p == number for p, _ in lines[:start]))
                return number
            if (
                offset == 0
                and any(has_term(line, x) for x in rest if x is not None)
                and re.search(r"\b(?:19|20)\d\d\b", line)
            ):
                break
    raise Review("unverified_record")


def normalize_live_profile(profile, pages):
    """Keep only verbatim optional quotes and resolve unique page hits."""
    verified = []
    for item in profile.evidence:
        hits = [i for i, page in enumerate(pages, 1) if item.quote in page]
        if item.page in hits:
            verified.append(item)
        elif len(hits) == 1:
            verified.append(item.model_copy(update={"page": hits[0]}))
    # If all quotes failed, preserve the normal retry and manual review path.
    if verified:
        profile.evidence = verified
    for page in pages:
        for line in page.splitlines():
            for url in visible_links(line):
                if url.startswith(("https://github.com/", "https://gitlab.com/", "https://gitee.com/")):
                    link = HttpUrl(url)
                    if link not in profile.links:
                        profile.links.append(link)
    return profile


def sources(profile, pages, sender, *, normalize_activities=False):
    if not profile.email or profile.email.casefold() != sender.casefold():
        raise Review("identity_conflict")
    if not profile.name or not pages or not profile.name.isprintable():
        raise Review("unverified_identity")
    lines = [
        (i, clean(line))
        for i, page in enumerate(pages, 1)
        for line in page.splitlines()
    ]
    result = {}
    emails = {}
    phones = {}
    urls = {}
    ordinary = []
    for page, line in lines:
        for url in visible_links(line):
            urls[url_key(url)] = page
        stripped = BARE_REPO.sub(" ", URL.sub(" ", line))
        for email in EMAIL.findall(stripped):
            emails[email.casefold()] = page
        stripped = EMAIL.sub(" ", stripped)
        ordinary.append((page, stripped))
        for raw in PHONE.findall(stripped):
            digits = phone_digits(raw)
            if 7 <= len(digits) <= 15 and (
                PHONE_LABEL.search(stripped)
                or raw.startswith("+")
                or (len(digits) >= 10 and not re.search(r"\d{4}[-./]\d{1,2}", raw))
            ):
                phones[digits] = page
    if set(emails) != {sender.casefold()}:
        raise Review("ambiguous_email" if len(emails) > 1 else "unverified_identity")
    result["email"] = emails[sender.casefold()]
    headings = {
        "skills",
        "experience",
        "education",
        "portfolio",
        "work experience",
        "resume",
        "curriculum vitae",
        "工作经历",
        "教育经历",
        "技能",
        "作品集",
        "个人简历",
    }
    name = clean(profile.name).casefold()
    if name in headings or len(name) > 100 or not any(x.isalpha() for x in name):
        raise Review("unverified_identity")
    for page, line in ordinary[:10]:
        if line.casefold().rstrip(":") in headings - {
            "resume",
            "个人简历",
            "curriculum vitae",
        }:
            break
        candidate = NAME_LABEL.sub("", line).strip(" |·,;")
        if page == 1 and name in [
            part.strip().casefold() for part in re.split(r"[|·]|\s+[-–—]\s+", candidate)
        ]:
            result["name"] = page
            break
    if "name" not in result:
        raise Review("unverified_identity")
    if profile.phone:
        digits = phone_digits(profile.phone)
        if set(phones) != {digits}:
            raise Review("unverified_phone")
        result["phone"] = phones[digits]
    elif phones:
        raise Review("unverified_phone")
    for rows in (profile.education, profile.experience):
        if len(rows) > 60 or len({r.model_dump_json() for r in rows}) != len(rows):
            raise Review("unverified_record")
    for i, item in enumerate(profile.education):
        locations = []
        result[f"education.{i}"] = record_page(
            ordinary,
            [item.school, item.degree, item.year],
            [x.school for x in profile.education],
            education=item, locations=locations,
        )
        result[f"education.{i}.line"] = locations[0]
    for i, item in enumerate(profile.experience):
        start, end = date_value(item.start), date_value(item.end)
        if (start and end and end < start) or (
            item.start and item.start.casefold() in PRESENT
        ):
            raise Review("invalid_dates")
        locations = []
        result[f"experience.{i}"] = record_page(
            ordinary,
            [item.company, item.role, item.start, item.end],
            [x.company for x in profile.experience], locations=locations,
        )
        result[f"experience.{i}.line"] = locations[0]
    from backend.services.activities import bind

    from backend.services.supplements import validate_sections

    bind(profile, pages, result, normalize=normalize_activities)
    validate_sections(profile, pages, result, normalize=normalize_activities)
    skills = [clean(s).casefold() for s in profile.skills]
    if len(set(skills)) != len(skills) or len(skills) > 150:
        raise Review("unverified_skill")
    for i, skill in enumerate(profile.skills):
        found = next(
            (
                p
                for p, line in ordinary
                if name not in line.casefold() and has_term(line, skill)
            ),
            None,
        )
        if not found:
            raise Review("unverified_skill")
        result[f"skills.{i}"] = found
    check_explicit_skills(ordinary, skills)
    for i, link in enumerate(profile.links):
        key = url_key(str(link))
        if key not in urls:
            raise Review("unverified_link")
        result[f"links.{i}"] = urls[key]
    if len(set(map(str, profile.links))) != len(profile.links):
        raise Review("unverified_link")
    for e in profile.evidence:
        if e.page < 1 or e.page > len(pages) or e.quote not in pages[e.page - 1]:
            raise Review("unverified_quote")
    for key, heading in (
        ("education", "education|教育背景|教育经历"),
        ("experience", "(?:work |professional )?experience|工作经历|工作经验"),
        ("skills", "(?:technical )?skills|专业技能|技能"),
        ("links", "portfolio|作品集"),
    ):
        if not getattr(profile, key) and any(
            re.fullmatch(f"({heading})[:：]?", line, re.IGNORECASE)
            for _, line in ordinary
        ):
            raise Review("missing_section")
    return result
