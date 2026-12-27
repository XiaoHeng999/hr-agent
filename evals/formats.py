"""Offline smoke comparison for four document paths. No model or mailbox access."""
from io import BytesIO
from pathlib import Path
from time import monotonic
from zipfile import ZipFile

import pymupdf

from backend.services import documents, word
from backend.schemas import Review

FIELDS = ["Alex Chen", "alex@example.com", "Example Institute", "Computer Science"]


def pdf(scan=False, table=False):
    with pymupdf.open() as doc:
        page = doc.new_page()
        for i, value in enumerate(FIELDS):
            page.insert_text((45, 85 + i*55), value, fontsize=20)
        if table:
            for x in [30, 340, 540]:
                page.draw_line((x, 50), (x, 270))
            for i in range(5):
                page.draw_line((30, 50 + i*55), (540, 50 + i*55))
            for i, label in enumerate(["Name", "Email", "School", "Major"]):
                page.insert_text((360, 85 + i*55), label)
        if scan:
            image = page.get_pixmap(dpi=160).tobytes("png")
            with pymupdf.open() as dest:
                target = dest.new_page()
                target.insert_image(target.rect, stream=image)
                return dest.tobytes()
        return doc.tobytes()


def docx():
    data = BytesIO()
    with ZipFile(data, "w") as archive:
        archive.writestr("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
        archive.writestr("_rels/.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
        entries = "".join(f"<w:p><w:r><w:t>{x}</w:t></w:r></w:p>" for x in FIELDS)
        archive.writestr("word/document.xml", f'<w:document xmlns:w="{word.W[1:-1]}"><w:body>{entries}</w:body></w:document>')
    return data.getvalue()


def main():
    out = Path("var/evals/formats")
    out.mkdir(parents=True, exist_ok=True)
    lines = ["# 文档格式离线实测", "", "每种格式使用一份合成材料，检查四段文字能否完整找回。只测本地识别，未调用模型，API 费用为零。", "",
             "| 文件 | 原文命中 | 耗时 ms | 处理 |", "|---|---|---|---|"]
    for filename, data, reader in [
        ("text.pdf", pdf(), documents.extract),
        ("table.pdf", pdf(table=True), lambda b: [p.text() for p in documents.extract_layout(b)]),
        ("word.docx", docx(), documents.extract),
        ("scan.pdf", pdf(scan=True), documents.scanned_pages),
    ]:
        (out/filename).write_bytes(data)
        start = monotonic()
        try:
            text = "\n".join(reader(data))
            count = sum(field in text for field in FIELDS)
            state = "人工核对" if filename == "scan.pdf" else "文本提取"
        except Review as error:
            count, state = 0, str(error)
        lines.append(f"| [{filename}]({filename}) | {count}/4 | {(monotonic()-start)*1000:.1f} | {state} |")
    print("\n".join(lines))
    (out/"summary.md").write_text("\n".join(lines)+"\n")


if __name__ == "__main__":
    main()
