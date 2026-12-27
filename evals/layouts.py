"""Generate synthetic PDF inputs without embedding the reference answers."""
import json
from pathlib import Path

import pymupdf

FIXTURE = Path(__file__).parent / "fixtures" / "education.json"
LAYOUTS = ("large", "small", "header", "left", "right", "prose")


def cases(holdout=False, unseen=False):
    if unseen:
        for person in json.loads(FIXTURE.with_name("unseen.json").read_text()):
            for layout in ("footer", "nextpage"):
                yield f"{person['id']}-{layout}", person, layout
        return
    fixture = FIXTURE.with_name("holdout.json") if holdout else FIXTURE
    for person in json.loads(fixture.read_text()):
        for layout in LAYOUTS if "prose" in person else ("pair",):
            yield f"{person['id']}-{layout}", person, layout


def render(person, layout):
    with pymupdf.open() as doc:
        page = doc.new_page(width=595, height=842)

        def line(x, y, text, size=11):
            page.insert_text((x, y), text, fontname="china-s", fontsize=size,
                             color=(0.08, 0.19, 0.27))

        line(36, 48, person["name"], 22)
        page.insert_text((36, 72), person["email"], fontsize=11)
        page.draw_line((36, 88), (558, 88), color=(0.1, 0.5, 0.45))
        if layout in ("footer", "nextpage"):
            line(36, 140, "实践记录", 16)
            line(36, 170, "参与工具使用培训与需求整理。")
            if layout == "nextpage":
                page = doc.new_page(width=595, height=842)
            for idx, text in enumerate(person["lines"]):
                line(96, (650 if layout == "footer" else 60) + 26*idx, text, 10)
            return doc.tobytes(no_new_id=True)
        side = layout in ("left", "right")
        x = 310 if layout == "right" else 36
        other = 310 if layout == "left" else 36
        heading = "教育背景" if person["records"] else "合作经历"
        y = 120
        if layout not in ("header", "pair", "prose"):
            line(x, y, heading, {"large": 20, "small": 9}.get(layout, 14))
            y += 30
        lines = person["prose"] if layout == "prose" else person["lines"]
        if side:
            page.draw_line((290, 105), (290, 295), color=(0.7, 0.8, 0.8))
        # Interleave the two columns in the content stream.
        project = ["项目经历", "文档检索平台", "2024.03 – 2024.09", "负责检索功能测试。"]
        for i, text in enumerate(lines):
            line(x, y + 23*i, text)
            if side and i < len(project):
                line(other, 120 + 23*i, project[i], 14 if not i else 11)
        for i, text in enumerate(project):
            if not side or i >= len(lines):
                line(other, (120 if side else 300) + 23*i, text, 14 if not i else 11)
        return doc.tobytes(no_new_id=True)
