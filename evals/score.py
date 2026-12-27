"""Score saved results locally without another model request."""
import argparse
import json
import re
from collections import Counter
from pathlib import Path


def degree_parts(value):
    text = re.sub(r"[（）()\s·/，,]", "", value or "")
    text = text.removesuffix("在读").removesuffix("已毕业")
    level = next((x for x in ("本科", "硕士", "博士") if x in text), None)
    major = text.replace(level, "") if level else text
    return major.removesuffix("专业") or None, level


def compare(row):
    # The synthetic suite uses distinct schools within each candidate.
    actual = list(row["education"])
    problems = []
    if row["status"] != "accepted":
        return [row.get("reason", row["status"])]
    for ref in row["expected"]:
        school = ref["school"]
        record = next((r for r in actual if r["school"] == school), None)
        if not record:
            problems.append("漏提 " + school)
            continue
        actual.remove(record)
        if row.get("education_v2") or "major" in record:
            major, level = record.get("major"), record.get("level")
            for field in ("start", "end", "status"):
                if ref[field] != record.get(field):
                    problems.append(f"{school} {field} {record.get(field)} → {ref[field]}")
        else:
            major, level = degree_parts(record["degree"])
        year = int(ref["end"][:4]) if ref["end"] else None
        for field, expected, got in [
            ("专业", ref["major"], major), ("层次", ref["level"], level),
            ("毕业年", year, record["year"]),
        ]:
            if expected != got:
                problems.append(f"{school} {field} {got} → {expected}")
    problems.extend("误报 " + item["school"] for item in actual)
    return problems


def summarize(report):
    rows = report["rows"]
    if not rows or any("status" not in r for r in rows):
        raise ValueError("No model output to score")
    counts = Counter(r["status"] for r in rows)
    matched = sum(not compare(r) for r in rows)
    calls = sum(r["calls"] for r in rows)
    elapsed = sum(r["elapsed_ms"] for r in rows)
    lines = [
        "# 教育经历解析基线", "",
        f"模型版本 `{report['model']}`，运行时间 {report['created']}。",
        f"共 {len(rows)} 例，自动通过 {counts['accepted']}，字段一致 {matched}，"
        f"人工复核 {counts['review']}，运行错误 {counts['error']}。",
        f"共尝试调用 {calls} 次，累计耗时 {elapsed/1000:.1f} 秒。", "",
        "按学校逐段核对专业、学历层次和毕业年。人工复核不算通过。"
        "新版同时核对入学、毕业时间和就读状态，旧版仅核对原有字段。", "",
        "| 用例 | 结果 | 调用次数 | 耗时 ms | 差异或原因 |",
        "| --- | --- | ---: | ---: | --- |",
    ]
    for r in rows:
        diff = "；".join(compare(r)) or "一致"
        lines.append(f"| [{r['case']}]({r['case']}.pdf) | {r['status']} | "
                     f"{r['calls']} | {r['elapsed_ms']} | {diff} |")
    errors = [issue for row in rows if row["status"] == "accepted" for issue in compare(row)]
    missed = sum(e.startswith("漏提 ") for e in errors)
    spurious = sum(e.startswith("误报 ") for e in errors)
    lines.extend(["", f"已通过校验的记录中，漏提学校 {missed} 条，误报学校 {spurious} 条，"
                  f"其他字段差异 {len(errors)-missed-spurious} 处。"])
    usage = [u for row in rows for u in row.get("usage", [])]
    if usage:
        cost = sum(u["cost_nano_usd"] or 0 for u in usage)
        unknown = sum(u["cost_nano_usd"] is None for u in usage)
        inputs = sum(u["input_tokens"] or 0 for u in usage)
        outputs = sum(u["output_tokens"] or 0 for u in usage)
        lines.extend(["", f"输入 {inputs} tokens，输出 {outputs} tokens。"
                      f"按高峰单价估算 {cost/1e9:.6f} USD，未计价请求 {unknown} 次。"])
    return "\n".join(lines) + "\n"


def save(folder, report):
    summary = summarize(report)
    (folder / "summary.md").write_text(summary)
    print(summary)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    folder = parser.parse_args().folder
    save(folder, json.loads((folder / "results.json").read_text()))
