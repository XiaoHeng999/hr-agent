"""Read OOXML text and table rows locally. Never unpack or resolve external links."""
from io import BytesIO
import re
from zipfile import BadZipFile, ZipFile

from defusedxml.ElementTree import fromstring
from defusedxml.common import DefusedXmlException
from xml.etree.ElementTree import ParseError

from backend.schemas import Review

MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def paragraph(node):
    return "".join(x.text or "" if x.tag == W+"t" else " "
                   for x in node.iter() if x.tag in (W+"t", W+"br", W+"tab")).strip()


def read(data):
    lines = []
    try:
        with ZipFile(BytesIO(data)) as doc:
            names = doc.namelist()
            if (len(names) > 1000 or len(set(names)) != len(names)
                    or "[Content_Types].xml" not in names
                    or any("vbaproject" in n.lower() for n in names)
                    or sum(f.file_size for f in doc.infolist()) > 32_000_000):
                raise Review("invalid_docx")
            parts = sorted(n for n in names if re.fullmatch(r"word/header\d+.xml", n))
            parts.append("word/document.xml")
            parts.extend(sorted(n for n in names if re.fullmatch(r"word/footer\d+.xml", n)))
            for name in parts:
                if doc.getinfo(name).file_size > 4_000_000:
                    raise Review("invalid_docx")
                root = fromstring(doc.read(name), forbid_dtd=True)
                body = root.find(W+"body") if name == "word/document.xml" else root
                if body is None:
                    raise Review("invalid_docx")
                for node in body:
                    if node.tag == W+"tbl":
                        for row in node.findall(W+"tr"):
                            lines.append(" | ".join(paragraph(c) for c in row.findall(W+"tc")))
                    elif node.tag == W+"p":
                        lines.append(paragraph(node))
    except (BadZipFile, KeyError, RuntimeError, ParseError, DefusedXmlException, ValueError):
        raise Review("invalid_docx") from None
    text = "\n".join(line for line in lines if line.strip(" |"))
    if not text:
        raise Review("no_text")
    if len(text) > 60000:
        raise Review("text_too_long")
    return [text]
