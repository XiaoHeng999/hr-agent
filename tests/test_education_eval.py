from unittest.mock import Mock

import pytest

from backend.schemas import Review
from backend.services.documents import extract, extract_layout
from backend.services.layout import Line, reading_order
from evals.layouts import cases, render
from evals.run import evaluate
from evals.score import compare


def test_dataset():
    suite = list(cases())
    assert len(set(case[0] for case in suite)) == 20
    for _, person, layout in suite:
        pdf = render(person, layout)
        assert pdf == render(person, layout)
        page, = extract_layout(pdf)
        assert page == extract_layout(pdf)[0]
        assert sorted(page.reading_order) == sorted(line.id for line in page.lines)
        assert all(line.relative_size > 0 for line in page.lines)
        assert person["email"] in page.text()
        assert sorted(page.text().splitlines()) == sorted(extract(pdf)[0].splitlines())
        if layout in ("left", "right") and person["id"] == "graduate":
            assert "统计学（硕士）\n2022.09" in page.text()
            assert "数学（本科）\n2018.09" in page.text()


def test_dates_remain_with_rows():
    lines = []
    for i in range(4):
        for x, text in [(30, "学校"), (350, "2020.09 – 2024.06")]:
            lines.append(Line(str(len(lines)), text, (x, i*30, x+120, i*30+10), 10, 1))
    assert reading_order(lines, 595, 10) == [line.id for line in lines]


def test_score_does_not_reward_missing_dates_or_false_positives():
    _, person, _ = next(cases())
    row = dict(status="accepted", expected=person["records"], education=[
        dict(school="星河大学", degree="机器人工程专业，本科", year=2027)])
    assert not compare(row)
    row["education"][0]["year"] = None
    assert "毕业年" in compare(row)[0]
    row["expected"] = []
    assert "误报" in compare(row)[0]
    assert compare(dict(status="review", education=[], expected=[]))


def test_wrapped_education():
    _, person, _ = next(cases())
    model = Mock()
    model.parse_resume.return_value = """
    {"name":"林澄","email":"lin@example.com","phone":null,
    "education":[{"school":"星河大学","degree":"机器人工程专业，本科","year":2027}],
    "experience":[],"skills":[],"links":[],"evidence":[]}
    """
    result = evaluate(model, person, render(person, "prose"), layout=True)
    assert result["status"] == "accepted" and result["calls"] == 1
    with pytest.raises(Review):
        extract_layout(b"not a PDF")


def test_layout_mail_to_detail(tmp_path):
    from email.message import EmailMessage
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import Session
    from backend.config import Settings
    from backend.main import create_app
    from backend.models import EmailDraft, Resume
    from backend.workflows.approval import fingerprint

    _, person, layout = next(case for case in cases() if case[0] == "student-right")
    msg = EmailMessage()
    msg["From"] = person["email"]
    msg["Subject"] = "[AI-ENG] synthetic"
    msg.add_attachment(render(person, layout), maintype="application",
                       subtype="pdf", filename="cv.pdf")
    (tmp_path / "test.eml").write_bytes(msg.as_bytes())
    cfg = Settings(layout_enabled=True, fixture_dir=tmp_path)
    with TestClient(create_app(cfg)) as c:
        model = c.app.state.intake.model
        model.parse_resume = Mock(return_value="""
        {"name":"林澄","email":"lin@example.com","phone":null,
        "education":[{"school":"星河大学","degree":"机器人工程（本科）","year":2027,
        "major":"机器人工程","level":"本科","status":"在读","start":"2023.09","end":"2027.06"}],
        "experience":[],"skills":[],"links":[],"evidence":[]}
        """)
        assert c.post("/sync").json()["done"] == 1
        assert c.post("/sync").json()["registered"] == 0
        model.parse_resume.assert_called_once()
        with Session(c.app.state.engine) as db:
            resume = db.query(Resume).one()
            assert resume.parser_version.endswith(":layout-v1")
            profile = resume.parsed_json
            line = profile["sources"]["education.0.line"]
            assert "星河大学" in profile["pages"][0].splitlines()[line-1]
            html = c.get("/applications/1").text
            assert '预计毕业 2027.06' in html and '机器人工程 · 本科' in html
            assert f'href="#edu-1-{line}"' in html and f'id="edu-1-{line}"' in html
            draft = db.query(EmailDraft).one()
            payload = dict(version=1, content_hash=fingerprint(draft), mode="dry_run")
        assert c.post("/drafts/1/approve-and-send", json=payload).status_code == 200
        assert c.post("/drafts/1/approve-and-send", json=payload).status_code == 409


def test_extended_fields_must_belong_to_same_school():
    from backend.schemas import Profile
    from backend.services.grounding import sources
    _, person, layout = next(case for case in cases() if case[0] == "graduate-left")
    pages = [p.text() for p in extract_layout(render(person, layout))]
    rows = [dict(**item, degree=None, year=int(item["end"][:4])) for item in person["records"]]
    profile = Profile(name=person["name"], email=person["email"], phone=None,
                      education=rows, experience=[], skills=[], links=[], evidence=[])
    assert sources(profile, pages, person["email"])["education.1"] == 1
    for key, wrong in [("major", "数学"), ("start", "2018.09"), ("status", "在读"),
                       ("end", "2022.09"), ("level", "博士")]:
        copy = profile.model_copy(deep=True)
        setattr(copy.education[0], key, wrong)
        with pytest.raises(Review):
            sources(copy, pages, person["email"])


def test_layout_hints_follow_display_order():
    from backend.services.layout import LayoutText, indexed_pages

    _, p, layout = next(c for c in cases() if c[0] == "graduate-right")
    text = LayoutText(extract_layout(render(p, layout)))
    rows, = indexed_pages(text)
    assert [row["text"] for row in rows] == text[0].splitlines()
    assert rows[-1]["id"] == f"p1_l{len(rows)}"
    assert rows[-1]["x"] > 0.5 and rows[0]["x"] < 0.5
    assert all(row["size"] and row["block"] for row in rows)


def test_unseen_has_separate_identities_and_layouts():
    earlier = {p["email"] for group in (cases(), cases(True)) for _, p, _ in group}
    new = list(cases(unseen=True))
    assert len(new) == 8
    for _, p, layout in new:
        assert p["email"] not in earlier
        pages = extract_layout(render(p, layout))
        assert len(pages) == (2 if layout == "nextpage" else 1)
        assert all(line in pages[-1].text() for line in p["lines"])
