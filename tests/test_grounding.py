import json
from unittest.mock import Mock

import pymupdf
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from backend.integrations.local import ROOT
from backend.main import create_app
from backend.models import Candidate, EmailDraft, InboundEmail, Resume
from backend.schemas import Profile, Review
from backend.services import documents, resume_parser
from backend.services.grounding import sources

ALEX = "alex@example.com"
A1 = (ROOT / "model_responses/A1.json").read_text()
PAGES = documents.extract((ROOT / "resumes/A1.pdf").read_bytes())


def fake(data):
    return Mock(parse_resume=Mock(return_value=json.dumps(data)))


@pytest.mark.parametrize(
    "field,wrong",
    [
        ("name", "Alex"),
        ("name", "Skills"),
        ("email", "lex@example.com"),
        ("phone", "1234567"),
        ("education", [{"school": "Example Institute", "degree": "PhD", "year": 2023}]),
        (
            "education",
            [
                {
                    "school": "Example Institute",
                    "degree": "BSc Computer Science",
                    "year": 2021,
                }
            ],
        ),
        (
            "experience",
            [
                {
                    "company": "Example Labs",
                    "role": "Director",
                    "start": "2023-08",
                    "end": None,
                }
            ],
        ),
        (
            "experience",
            [
                {
                    "company": "Example Labs",
                    "role": "Automation Engineer",
                    "start": "2023-08",
                    "end": "2025",
                }
            ],
        ),
        ("skills", ["Java"]),
        ("skills", ["Fast"]),
        ("skills", ["Alex"]),
        ("links", ["https://example.com/al"]),
        ("links", ["https://example.com/Alex"]),
        ("links", ["https://example.com/alex?q=x"]),
        ("links", ["javascript:alert(1)"]),
        ("evidence", [{"page": 2, "quote": "Example Labs"}]),
        ("evidence", [{"page": 0, "quote": "Alex Chen"}]),
        ("evidence", [{"page": True, "quote": "Alex Chen"}]),
        ("education", []),
        ("skills", []),
        ("links", []),
        ("experience", []),
        ("send_now", True),
    ],
)
def test_invalid_fields(field, wrong):
    data = json.loads(A1)
    data[field] = wrong
    with pytest.raises(Review):
        resume_parser.parse(fake(data), PAGES, "hash", ALEX)


@pytest.mark.parametrize("key", ["A1", "A2", "B1", "injection"])
def test_all_fields_roundtrip(key):
    raw = (ROOT / f"model_responses/{key}.json").read_text()
    expected = json.loads(raw)
    pages = documents.extract((ROOT / f"resumes/{key}.pdf").read_bytes())
    actual = resume_parser.parse(fake(expected), pages, "hash", expected["email"])
    assert actual.model_dump(mode="json") == expected
    refs = sources(actual, pages, expected["email"])
    assert (
        refs["name"]
        == refs["email"]
        == refs["education.0"]
        == refs["experience.0"]
        == 1
    )
    if key != "B1":
        assert refs["links.0"] == 2


def test_mixed_contact_and_false_matches():
    for text in [
        "notalex@example.com",
        "alex@example.com.evil",
        "alex@example.com\nref@example.com",
    ]:
        with pytest.raises(Review):
            resume_parser.parse(
                fake(json.loads(A1)),
                [PAGES[0].replace(ALEX, text), PAGES[1]],
                "hash",
                ALEX,
            )
    for line, skill in [
        ("JavaScript", "Java"),
        ("C++", "C"),
        ("No experience with Rust", "Rust"),
        ("不熟悉 Java", "Java"),
        ("https://example.com/Kotlin", "Kotlin"),
    ]:
        with pytest.raises(Review, match="unverified_skill"):
            resume_parser.parse(
                fake({**json.loads(A1), "skills": [skill]}),
                [*PAGES, line],
                "hash",
                ALEX,
            )


def test_same_line_false_employer_and_dates():
    data = json.loads(A1)
    data["experience"].append(
        {"company": "Studio", "role": "Designer", "start": "2019-01", "end": "2022-02"}
    )
    pages = [
        PAGES[0].replace("Skills", "Studio / Designer / 2019-01 - 2022-02\nSkills"),
        PAGES[1],
    ]
    assert len(resume_parser.parse(fake(data), pages, "hash", ALEX).experience) == 2
    data["experience"][0]["role"] = "Designer"
    with pytest.raises(Review, match="unverified_record"):
        resume_parser.parse(fake(data), pages, "hash", ALEX)
    data["experience"][0]["role"] = "Automation Engineer"
    for when in ("2023-13", "2023-02-29", "2018-12"):
        data["experience"][1]["end"] = when
        with pytest.raises(Review, match="invalid_dates"):
            resume_parser.parse(
                fake(data), [pages[0].replace("2022-02", when), pages[1]], "hash", ALEX
            )


def test_multilingual_normalization():
    data = {
        "name": "林安",
        "email": "lin+test@example.com",
        "phone": "+86 138-0000-0000",
        "education": [],
        "experience": [],
        "skills": ["C++", "C#", "JavaScript"],
        "links": [],
        "evidence": [],
    }
    pages = [
        "姓名：林安\nLIN+TEST@example.com\n手机：+86 138 0000 0000",
        "Skills\nC++、C#、JavaScript",
    ]
    refs = sources(Profile(**data), pages, data["email"])
    assert refs["phone"] == 1 and refs["skills.1"] == 2
    for phone in (None, "13800000000", "+8613800000001"):
        with pytest.raises(Review, match="unverified_phone"):
            sources(Profile(**{**data, "phone": phone}), pages, data["email"])


def test_real_pdf_edge_cases():
    with pymupdf.open() as doc:
        doc.new_page().insert_text((60, 60), "Header")
        with pymupdf.open(ROOT / "resumes/scan.pdf") as scan:
            doc.insert_pdf(scan)
        with pytest.raises(Review, match="mixed_scan"):
            documents.extract(doc.tobytes())
        with pytest.raises(Review, match="unsupported_pdf"):
            documents.extract(
                doc.tobytes(
                    encryption=pymupdf.PDF_ENCRYPT_AES_256,
                    owner_pw="sample",
                    user_pw="sample",
                )
            )
        for _ in range(29):
            doc.new_page()
        with pytest.raises(Review, match="unsupported_pdf"):
            documents.extract(doc.tobytes())
    with pytest.raises(Review, match="invalid_pdf"):
        documents.extract(b"%PDF-invalid")


def test_invalid_then_corrected():
    model = Mock()
    model.parse_resume.side_effect = [A1.replace("Example Labs", "Wrong Co"), A1]
    assert (
        resume_parser.parse(model, PAGES, "hash", ALEX).experience[0].company
        == "Example Labs"
    )
    assert model.parse_resume.call_count == 2


def test_reject_without_partial_archive():
    with TestClient(create_app()) as c:
        c.app.state.intake.model.parse_resume = Mock(
            return_value=A1.replace("Example Labs", "Wrong Co")
        )
        assert c.post("/sync").json()["manual_review"] == 1
        with Session(c.app.state.engine) as db:
            assert db.query(InboundEmail).one().error_code == "unverified_record"
            for table in (Candidate, Resume, EmailDraft):
                assert db.query(table).count() == 0


@pytest.mark.parametrize(
    "bad",
    [
        "missing_skills",
        "missing_month",
        "duplicate_company",
        "wrong_end",
        "wrong_degree_year",
    ],
)
def test_missing_or_misaligned_details(bad):
    profile = json.loads(A1)
    pages = PAGES.copy()
    if bad == "missing_skills":
        profile["skills"].remove("SQL")
    elif bad == "missing_month":
        profile["experience"][0]["start"] = "2023"
    elif bad == "duplicate_company":
        profile["experience"] *= 2
    elif bad == "wrong_end":
        pages[0] = pages[0].replace("2023-08 to present", "2023-08 to 2024-05")
    else:
        pages[0] = pages[0].replace(" /  2023\n", " /  2019 - 2023\n")
        profile["education"][0]["year"] = 2019
    with pytest.raises(Review):
        resume_parser.parse(fake(profile), pages, "hash", ALEX)


def test_bilingual_resume_visible_links_and_quote_recovery():
    from backend.schemas import Profile
    from backend.services.grounding import normalize_live_profile, sources

    pages = ["李明 Ming Li\nming@example.com\n广州大学 机器人工程（本科）\n2023.09 – 2027.06\n"
             "随手播｜平台开发\nhttps://anivo.live/\n2026.08 — 2026.12",
             "GitHub：github.com/demo/Amp\n开发自动化服务"]
    data = Profile.model_validate(dict(
        name="李明 Ming Li", email="ming@example.com", phone=None,
        education=[dict(school="广州大学", degree="机器人工程（本科）", year=2027)],
        experience=[dict(company="随手播", role="平台开发", start="2026.08", end="2026.12")],
        skills=[], links=[], evidence=[dict(page=1, quote="开发自动化服务"),
                                       dict(page=2, quote="未出现的改写")]))
    normalize_live_profile(data, pages)
    refs = sources(data, pages, data.email)
    assert refs["links.0"] == 2
    assert [(e.page, e.quote) for e in data.evidence] == [(2, "开发自动化服务")]
    data.links = ["https://github.com/demo"]
    with pytest.raises(Review, match="unverified_link"):
        sources(data, pages, data.email)
