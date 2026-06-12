import csv
from collections import defaultdict
from pathlib import Path


inp = Path("outputs/ultra_watchlist_context.csv")
out = Path("outputs/ultra_watchlist_snippets.md")

rows_by_item = defaultdict(list)
with inp.open("r", encoding="utf-8-sig", newline="") as f:
    for row in csv.DictReader(f):
        rows_by_item[row["item"]].append(row)

lines = []
for item in sorted(rows_by_item):
    lines.append(f"# {item}")
    for row in rows_by_item[item][:12]:
        content = row["content"].replace("\n", " ")
        lines.append("")
        lines.append(f"- date: {row['published_date']} | source: {row['source_type']} | title: {row['title'][:80]}")
        lines.append(f"  content: {content[:700]}")
    lines.append("")

out.write_text("\n".join(lines), encoding="utf-8")
print(out.resolve())
