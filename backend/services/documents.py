from email import policy
from email.parser import BytesParser

import pymupdf
from email_validator import EmailNotValidError, validate_email

from backend.schemas import Review
from backend.services import word


def envelope(raw):
    msg = BytesParser(policy=policy.default).parsebytes(raw)
    try:
        (header,) = msg.get_all("From", [])
        (address,) = header.addresses
        if header.defects:
            raise Review("invalid_sender")
        sender = validate_email(
            address.addr_spec, check_deliverability=False
        ).normalized.casefold()
    except (ValueError, AttributeError, EmailNotValidError):
        raise Review("invalid_sender") from None
    return msg, sender, str(msg.get("Subject", "")).strip()


def attachment(msg, limit):
    parts = [
        p
        for p in msg.walk()
        if p.get_filename()
        or p.is_attachment()
        or p.get_content_type() in ("application/pdf", word.MIME)
    ]
    if not parts:
        raise Review("missing_attachment")
    if len(parts) != 1:
        raise Review("multiple_attachments")
    part = parts[0]
    data = part.get_payload(decode=True) or b""
    if len(data) > limit:
        raise Review("attachment_too_large")
    if part.get_content_type() == word.MIME:
        if not (part.get_filename() or "").lower().endswith(".docx") or not data.startswith(b"PK\x03\x04"):
            raise Review("invalid_docx")
        return data
    if (
        part.get_content_type() != "application/pdf"
        or not (part.get_filename() or "").lower().endswith(".pdf")
        or not data.startswith(b"%PDF-")
    ):
        raise Review("invalid_pdf")
    return data


def extract(data):
    if data.startswith(b"PK\x03\x04"):
        return word.read(data)
    return _extract(data, layout=False)


def extract_layout(data):
    return _extract(data, layout=True)


def scanned_pages(data):
    return _extract(data, layout=False, ocr=True)


def _extract(data, *, layout, ocr=False):
    from backend.services.layout import from_pdf_page

    try:
        with pymupdf.open(stream=data, filetype="pdf") as pdf:
            if pdf.needs_pass or pdf.page_count > 30:
                raise Review("unsupported_pdf")
            pages = []
            image_only = False
            scans = 0
            size = 0
            for page in pdf:
                text = page.get_text().strip()
                if not text and ocr:
                    from backend.services.ocr import recognize
                    scans += 1
                    if scans > 5:
                        raise Review("ocr_page_limit")
                    text = recognize(page)
                elif not text and page.get_images():
                    image_only = True
                if "�" in text or "\x00" in text:
                    raise Review("unreadable_text")
                size += len(text)
                if size > 60000:
                    raise Review("text_too_long")
                pages.append(from_pdf_page(page) if layout else text)
    except (RuntimeError, ValueError, pymupdf.FileDataError):
        raise Review("invalid_pdf") from None
    if not size:
        raise Review("no_text")
    if image_only:
        raise Review("mixed_scan")
    return pages
