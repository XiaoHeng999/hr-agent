"""Line-level PDF provenance and conservative two-column reading order."""
from dataclasses import dataclass
from statistics import median


@dataclass(frozen=True)
class Line:
    id: str
    text: str
    bbox: tuple[float, ...]
    font_size: float
    relative_size: float


@dataclass(frozen=True)
class Page:
    number: int
    width: float
    height: float
    lines: list[Line]
    reading_order: list[str]

    def text(self):
        index = {line.id: line.text for line in self.lines}
        return "\n".join(index[key] for key in self.reading_order)


def reading_order(lines, width, size):
    # Require two sustained, vertically overlapping streams. Do not detach
    # a right-aligned column containing only dates from its corresponding rows.
    original = [line.id for line in lines]
    if len(lines) < 6:
        return original
    for fraction in (0.5, 0.4, 0.6, 0.3, 0.7):
        split = width * fraction
        left = [l for l in lines if l.bbox[2] <= split]
        right = [l for l in lines if l.bbox[0] >= split]
        if min(len(left), len(right)) < 3:
            continue
        gap = min(l.bbox[0] for l in right) - max(l.bbox[2] for l in left)
        if gap < 1.5 * size:
            continue
        top = max(min(l.bbox[1] for l in group) for group in (left, right)) - size
        bottom = max(l.bbox[3] for l in left + right)
        if any(l.bbox[0] < split < l.bbox[2] and top < l.bbox[3]
               and l.bbox[1] < bottom for l in lines):
            continue
        columns = [[l for l in group if l.bbox[1] >= top] for group in (left, right)]
        if any(len(group) < 3 or sum(any(c.isalpha() for c in l.text)
               for l in group) < 2 for group in columns):
            continue
        if min(max(l.bbox[1] for l in group) for group in columns) < top + 3*size:
            continue
        ordered = [l for l in lines if l.bbox[1] < top]
        for group in columns:
            ordered.extend(sorted(group, key=lambda l: (l.bbox[1], l.bbox[0])))
        ordered.extend(l for l in lines if l.bbox[1] >= bottom)
        keys = [l.id for l in ordered]
        if len(keys) == len(original) and set(keys) == set(original):
            return keys
    return original


def from_pdf_page(page):
    import pymupdf

    raw = page.get_text("dict", flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES)
    rows = []
    for block in raw["blocks"]:
        for line in block.get("lines", []):
            spans = line["spans"]
            text = "".join(s["text"] for s in spans).strip()
            if text:
                rows.append((text, tuple(line["bbox"]), max(s["size"] for s in spans)))
    size = median(row[2] for row in rows) if rows else 1
    size = size or 1
    number = page.number + 1
    lines = [Line(f"p{number}_l{i}", text, box, font, font/size)
             for i, (text, box, font) in enumerate(rows, 1)]
    return Page(number, raw["width"], raw["height"], lines,
                reading_order(lines, raw["width"], size))
