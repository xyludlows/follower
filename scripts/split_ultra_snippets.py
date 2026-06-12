import re
from pathlib import Path


src = Path("outputs/ultra_watchlist_snippets.md").read_text(encoding="utf-8")
outdir = Path("outputs/ultra_snippets_by_item")
outdir.mkdir(parents=True, exist_ok=True)

parts = re.split(r"(?m)^# ", src)
for part in parts:
    if not part.strip():
        continue
    first, *rest = part.splitlines()
    item = first.strip()
    safe = re.sub(r"[^\w\u4e00-\u9fff.-]+", "_", item)
    (outdir / f"{safe}.md").write_text("# " + part, encoding="utf-8")
    print(outdir / f"{safe}.md")
