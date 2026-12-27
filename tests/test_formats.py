from io import BytesIO
from zipfile import ZipFile
from email.message import EmailMessage

import pytest
from fastapi.testclient import TestClient

from backend.config import Settings
from backend.main import create_app
from backend.services import documents, word
from backend.schemas import Review


def docx(xml=None):
    data = BytesIO()
    with ZipFile(data, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml", xml or f"""
        <w:document xmlns:w="{word.W[1:-1]}"><w:body>
        <w:p><w:r><w:t>林舟</w:t></w:r></w:p><w:p><w:r><w:t>lin@example.com</w:t></w:r></w:p>
        <w:tbl><w:tr><w:tc><w:p><w:r><w:t>云岭大学</w:t></w:r></w:p></w:tc>
        <w:tc><w:p><w:r><w:t>本科</w:t></w:r></w:p></w:tc></w:tr></w:tbl>
        </w:body></w:document>""")
    return data.getvalue()


def test_docx_inbox_and_tables(tmp_path):
    data = docx()
    assert documents.extract(data) == ["林舟\nlin@example.com\n云岭大学 | 本科"]
    msg = EmailMessage()
    msg["From"] = "lin@example.com"
    msg["Subject"] = "[AI-ENG] Test"
    msg.add_attachment(data, maintype="application", subtype=word.MIME.split("/")[1],
                       filename="resume.DOCX")
    (tmp_path / "docx.eml").write_bytes(msg.as_bytes())
    with TestClient(create_app(Settings(fixture_dir=tmp_path, layout_enabled=True))) as c:
        assert c.post("/sync").json()["manual_review"] == 1
        assert "云岭大学 | 本科" in c.get("/intake/1/review").text
        assert c.app.state.intake.checkpoint(1).suffix == ".docx"


def test_docx_unsafe_xml():
    with pytest.raises(Review, match="invalid_docx"):
        documents.extract(docx("<!DOCTYPE doc><doc/>"))
