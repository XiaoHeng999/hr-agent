from email.message import EmailMessage
from hashlib import sha256

import pymupdf
import pytest
from fastapi.testclient import TestClient

from backend.config import Settings
from backend.main import create_app
from backend.schemas import Profile, Review
from backend.services.grounding import sources

TEXT = """Alex Smith
alex@example.com
Internships
Example Studio | Developer
2024.01 - 2024.05
Built a Python importer.
Work experience
City Lab | Engineer
2024.06 - 2025.08
Deployed a Go service.
Selected projects
Archive
Indexed reports using
SQLite and Rust.
Console
Created a Vue dashboard.
Skills
Python, Go, Rust, Vue, SQL"""


def sample():
    return Profile.model_validate(dict(
        name="Alex Smith", email="alex@example.com", phone=None, education=[],
        experience=[
            dict(company="Example Studio", role="Developer", start="2024.01",
                 end="2024.05", technologies=["Python"]),
            dict(company="City Lab", role="Engineer", start="2024.06",
                 end="2025.08", technologies=["Go"]),
        ],
        projects=[
            dict(name="Archive", role=None, start=None, end=None,
                 contributions=["Indexed reports using SQLite and Rust."],
                 technologies=["SQLite", "Rust"]),
            dict(name="Console", role=None, start=None, end=None, technologies=["Vue"]),
        ],
        skills=["Python", "Go", "Rust", "Vue", "SQL"], links=[], evidence=[]))


def test_activity_ownership():
    profile = sample()
    profile.experience[0].kind = "employment"
    profile.experience[0].technologies.append("Go")
    profile.projects[0].contributions.append("Created a Vue dashboard.")
    profile.projects[0].technologies.extend(["Vue", "SQL"])
    refs = sources(profile, [TEXT], profile.email, normalize_activities=True)
    assert [x.kind for x in profile.experience] == ["internship", "employment"]
    assert profile.experience[0].technologies == ["Python"]
    assert profile.projects[0].technologies == ["SQLite", "Rust"]
    assert profile.projects[0].contributions == ["Indexed reports using\nSQLite and Rust."]
    assert refs["projects.0.contributions.0.line"] == 13
    assert refs == sources(profile, [TEXT], profile.email)
    profile.projects[1].technologies.append("SQL")
    with pytest.raises(Review, match="unverified_record"):
        sources(profile, [TEXT], profile.email)


def test_ambiguous_project():
    profile = sample()
    sources(profile, [TEXT, "Archive"], profile.email, normalize_activities=True)
    assert [x.name for x in profile.projects] == ["Console"]


def mail(folder):
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        for index, text in enumerate(TEXT.splitlines()):
            page.insert_text((48, 55 + 25 * index), text)
        data = pdf.tobytes()
    msg = EmailMessage()
    msg["From"] = "alex@example.com"
    msg["Subject"] = "[AI-ENG] synthetic"
    msg.add_attachment(data, maintype="application", subtype="pdf", filename="test.pdf")
    (folder / "test.eml").write_bytes(msg.as_bytes())
    return sha256(data).hexdigest()


def test_activity_review_and_detail(tmp_path):
    digest = mail(tmp_path)
    profile = sample()
    sources(profile, [TEXT], profile.email, normalize_activities=True)
    with TestClient(create_app(Settings(fixture_dir=tmp_path))) as c:
        assert c.post("/sync").json()["manual_review"] == 1
        assert 'id="projects"' in c.get("/intake/1/review").text
        data = dict(digest=digest, profile=profile.model_dump(mode="json"))
        assert c.post("/intake/1/review", json=data).status_code == 200
        html = c.get("/applications/1").text
        assert "工作与实习" in html and "项目经历" in html
        assert "实习</span>" in html and "工作</span>" in html
        assert 'href="#edu-1-13"' in html and 'id="edu-1-13"' in html


def test_scoped_projects_across_pages():
    profile = sample()
    first, second = profile.projects
    second.name = first.name
    first.start, second.start = "2024.03", "2024.07"
    first.contributions = ["Worked in Rust"]
    first.technologies = ["Rust","Vue"]
    pages = ["Alex Smith\nalex@example.com\nInternships\nExample Studio | Developer\n"
             "2024.01 - 2024.05\nBuilt a Python importer.\nArchive 2024.03",
             "Archive (continued)\nWorked in Rust\nWork experience\nCity Lab | Engineer\n"
             "2024.06 - 2025.08\nDeployed a Go service.\nArchive 2024.07\nCreated a Vue dashboard.\nSkills\nPython, Go, Rust, Vue, SQL"]
    refs = sources(profile, pages, profile.email, normalize_activities=True)
    assert [p.employer for p in profile.projects] == ["Example Studio", "City Lab"]
    assert first.technologies == ["Rust"]
    assert refs["projects.0.contributions.0"] == 2
    assert refs["projects.0.contributions.0.line"] == 2
    assert sources(profile, pages, profile.email) == refs
