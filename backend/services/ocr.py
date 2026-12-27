"""Local scan review. OCR output always needs human confirmation."""
import csv
from io import StringIO
import subprocess

import pymupdf

from backend.schemas import Review


def raster(page, dpi=180):
    rect = page.rect
    if not (0 < rect.width <= 3000 and 0 < rect.height <= 3000):
        raise Review("unsupported_pdf")
    scale = min(dpi / 72, 2500 / max(rect.width, rect.height))
    return page.get_pixmap(matrix=pymupdf.Matrix(scale, scale),
                           colorspace=pymupdf.csGRAY, alpha=False).tobytes("png")


def recognize(page):
    try:
        result = subprocess.run(
            ["tesseract", "stdin", "stdout", "-l", "chi_sim+eng", "--psm", "6", "tsv"],
            input=raster(page), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            check=True, timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        raise Review("ocr_unavailable") from None
    lines = {}
    confidence = []
    for row in csv.DictReader(StringIO(result.stdout.decode()), delimiter="\t", quoting=csv.QUOTE_NONE):
        if row["level"] != "5" or not row["text"]:
            continue
        key = (row["block_num"], row["par_num"], row["line_num"])
        lines.setdefault(key, []).append(row["text"])
        confidence.append(float(row["conf"]))
    if not confidence or sum(confidence)/len(confidence) < 65:
        raise Review("ocr_low_quality")
    return "\n".join(" ".join(tokens) for tokens in lines.values())
