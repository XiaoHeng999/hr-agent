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
    fonts: tuple[str, ...] = ()
    bold: bool = False
    block: int = 0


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


def table_order(lines, width, size, segments):
    """Read a single ruled grid by rows, preserving native cells and source IDs."""
    if not (3 <= len(segments) <= 100):
        return None
    horizontal = [s for s in segments if s.width > width * .45 and s.height <= 2]
    vertical = [s for s in segments if s.height > size * 2 and s.width <= 2]
    if len(horizontal) < 3 or len(vertical) < 2:
        return None
    left, right = max(s.x0 for s in horizontal), min(s.x1 for s in horizontal)
    top, bottom = min(s.y0 for s in horizontal), max(s.y0 for s in horizontal)
    if right - left < width * .45 or not any(
        left + size < s.x0 < right - size and s.y0 <= top + 2 and s.y1 >= bottom - 2
        for s in vertical
    ):
        return None
    # Never reorder content outside this table's width.
    cells = [l for l in lines if top <= (l.bbox[1]+l.bbox[3])/2 <= bottom]
    if not cells or any(l.bbox[0] < left-2 or l.bbox[2] > right+2 for l in cells):
        return None
    boundaries = sorted({s.y0 for s in horizontal})
    columns = sorted({s.x0 for s in vertical})
    from bisect import bisect_right
    def position(line):
        x, y, _, end = line.bbox
        return (bisect_right(boundaries, (y+end)/2), bisect_right(columns, x), y, x)
    above = [l for l in lines if (l.bbox[1]+l.bbox[3])/2 < top]
    below = [l for l in lines if (l.bbox[1]+l.bbox[3])/2 > bottom]
    return [l.id for l in above + sorted(cells, key=position) + below]


def from_pdf_page(page):
    import pymupdf

    raw = page.get_text("dict", flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES)
    rows = []
    for block_id, block in enumerate(raw["blocks"], 1):
        for line in block.get("lines", []):
            spans = line["spans"]
            text = "".join(s["text"] for s in spans).strip()
            if text:
                rows.append((text, tuple(line["bbox"]), max(s["size"] for s in spans),
                             tuple(dict.fromkeys(s["font"] for s in spans)),
                             any(s["flags"] & 16 for s in spans), block_id))
    size = median(row[2] for row in rows) if rows else 1
    size = size or 1
    number = page.number + 1
    lines = [Line(f"p{number}_l{i}", text, box, font, font/size, fonts, bold, block)
             for i, (text, box, font, fonts, bold, block) in enumerate(rows, 1)]
    paths = page.get_cdrawings()
    segments = [pymupdf.Rect(path["rect"]) for path in paths if "rect" in path]
    order = table_order(lines, raw["width"], size, segments)
    return Page(number, raw["width"], raw["height"], lines,
                order or reading_order(lines, raw["width"], size))


class LayoutText(list):
    """Behaves like the legacy list of page strings, with optional layout hints."""

    def __init__(self, pages):
        super().__init__(page.text() for page in pages)
        self.hints = []
        for page in pages:
            lines = {line.id: line for line in page.lines}
            hints = []
            previous = None
            paragraph = 0
            for key in page.reading_order:
                line = lines[key]
                x, y, right, _ = line.bbox
                same_row = previous and abs(previous.bbox[1] - y) < line.font_size * 0.4
                adjacent = (previous and 0 < y - previous.bbox[1] < line.font_size * 1.8
                            and abs(previous.bbox[0] - x) < line.font_size * 1.5
                            and previous.block == line.block)
                if not (same_row or adjacent):
                    paragraph += 1
                previous = line
                hints.append(dict(block=line.block, group=paragraph, x=round(x/page.width, 3),
                                  y=round(y/page.height, 3), right=round(right/page.width, 3),
                                  size=round(line.relative_size, 2), bold=line.bold))
            self.hints.append(hints)


def indexed_pages(pages):
    """IDs use displayed order and are scoped to the current document."""
    hints = getattr(pages, "hints", None)
    result = []
    for p, text in enumerate(pages):
        rows = []
        for n, line in enumerate(text.splitlines()):
            row = {"id": f"p{p+1}_l{n+1}", "text": line}
            if hints and n < len(hints[p]):
                row.update(hints[p][n])
            rows.append(row)
        result.append(rows)
    return result
