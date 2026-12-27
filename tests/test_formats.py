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


def scan():
    import pymupdf
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_text((60, 95), "Alex Chen", fontsize=29)
        page.insert_text((60, 155), "alex@example.com", fontsize=22)
        image = page.get_pixmap(dpi=160).tobytes("png")
        with pymupdf.open() as doc:
            page = doc.new_page()
            page.insert_image(page.rect, stream=image)
            return doc.tobytes()


def test_scan_never_auto_files(tmp_path, monkeypatch):
    from backend.services import ocr
    msg = EmailMessage()
    msg["From"] = "alex@example.com"
    msg["Subject"] = "[AI-ENG] Test"
    msg.add_attachment(scan(), maintype="application", subtype="pdf", filename="resume.pdf")
    (tmp_path / "scan.eml").write_bytes(msg.as_bytes())
    with TestClient(create_app(Settings(fixture_dir=tmp_path, ocr_enabled=True))) as c:
        assert c.post("/sync").json()["manual_review"] == 1
        assert c.get("/intake/1/preview/1").content.startswith(b"\x89PNG")
        assert c.get("/intake/1/preview/2").status_code == 404
        monkeypatch.setattr(ocr, "recognize", lambda page: "Alex Chen\nalex@example.com")
        assert "Alex Chen" in c.get("/intake/1/review").text
        def fail(page):
            raise Review("ocr_low_quality")
        monkeypatch.setattr(ocr, "recognize", fail)
        assert "置信度不足" in c.get("/intake/1/review").text


def test_ruled_pdf_table_restores_rows_after_full_width_heading():
    import pymupdf
    with pymupdf.open() as doc:
        page = doc.new_page(width=500, height=600)
        page.insert_text((20, 35), "Education history and training")
        for x in [20, 240, 470]:
            page.draw_line((x, 60), (x, 180))
        for y in [60, 100, 140, 180]:
            page.draw_line((20, y), (470, y))
        for x, values in [(35, ["College A","College B","College C"]),
                          (270, ["Design","Math","Biology"])]:
            for j, value in enumerate(values):
                page.insert_text((x, 84+j*40), value)
        result = documents.extract_layout(doc.tobytes())[0]
        assert result.text().splitlines()[1:] == [
            "College A","Design","College B","Math","College C","Biology"]
