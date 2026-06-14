import csv
import hashlib
import html
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from openpyxl import load_workbook


ROOT = Path(__file__).resolve().parents[1]
WATCHLIST = ROOT / "watchlist_ultramarinus_seed.xlsx"
OUT_DIR = ROOT / "outputs" / "html"
SOURCE_CACHE = ROOT / "outputs" / "html" / "der_5topics_20260614_sources.json"
MEMORY_DIR = Path(
    os.environ.get("DER_MEMORY_DIR")
    or r"D:\obsidian\researchbase\Ob-researchbase\09_watchlist"
)
EXA_ENDPOINT = "https://api.exa.ai/search"
REPORT_TOPICS = ["煤炭", "厄尔尼诺", "美联储", "锂矿", "储能"]
REPORT_DATE = date(2026, 6, 14)
START_DATE = date(2026, 6, 1)

EXA_QUERIES = {
    "煤炭": (
        "2026 China thermal coal coking coal coke supply safety inspection "
        "summer power demand port inventory June 2026"
    ),
    "厄尔尼诺": (
        "June 2026 ENSO El Nino La Nina forecast China heatwave rainfall "
        "power demand agriculture"
    ),
    "美联储": (
        "June 2026 Federal Reserve FOMC inflation jobs dot plot Treasury "
        "yields oil price"
    ),
    "锂矿": (
        "June 2026 lithium carbonate price spodumene lithium mine inventory "
        "China battery storage demand"
    ),
    "储能": (
        "2026 BESS battery energy storage AI data center PCS grid forming "
        "inverter June 2026"
    ),
}

ULTRA_TERMS = {
    "煤炭": ["动力煤", "炼焦煤", "焦煤", "焦炭", "秦皇岛港煤价", "蒙煤", "澳煤"],
    "厄尔尼诺": ["厄尔尼诺", "拉尼娜", "ENSO", "高温", "降水异常"],
    "美联储": ["美联储", "FOMC", "鲍威尔", "降息", "美国通胀", "美债收益率"],
    "锂矿": ["锂矿", "碳酸锂", "锂辉石", "云母锂", "盐湖提锂", "锂价"],
    "储能": ["储能", "BESS", "电化学储能", "储能系统", "大储", "PCS", "储能电池"],
}


def load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def load_watchlist() -> dict[str, dict[str, Any]]:
    wb = load_workbook(WATCHLIST, read_only=True, data_only=True)
    ws = wb["companies"]
    headers = [cell.value for cell in ws[1]]
    rows: dict[str, dict[str, Any]] = {}
    for values in ws.iter_rows(min_row=2, values_only=True):
        row = dict(zip(headers, values))
        name = str(row.get("公司简称") or "").strip()
        if name in REPORT_TOPICS:
            rows[name] = row
    missing = [name for name in REPORT_TOPICS if name not in rows]
    if missing:
        raise RuntimeError(f"missing watchlist topics: {missing}")
    return rows


def read_memory(topic: str) -> str:
    path = MEMORY_DIR / f"{topic}.md"
    if not path.exists():
        return ""
    return path.read_text(encoding="utf-8", errors="ignore")


def memory_section(text: str, heading: str, limit: int = 900) -> str:
    if not text:
        return ""
    pattern = rf"##\s*{re.escape(heading)}.*?\n(.*?)(?=\n##|\Z)"
    match = re.search(pattern, text, re.DOTALL)
    body = match.group(1).strip() if match else ""
    return body[:limit].strip()


def load_exclude_domains() -> list[str]:
    path = ROOT / "domain_config.md"
    fallback = [
        "eastmoney.com",
        "xueqiu.com",
        "finance.sina.com.cn",
        "mp.weixin.qq.com",
        "zhihu.com",
        "sohu.com",
        "163.com",
    ]
    if not path.exists():
        return fallback
    domains: list[str] = []
    in_excluded = False
    for raw_line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.lower().startswith("# excluded domains"):
            in_excluded = True
            continue
        if line.lower().startswith("# included domains"):
            in_excluded = False
            continue
        if in_excluded and not line.startswith("#"):
            domains.append(line)
    return domains or fallback


def exa_search(topic: str, exclude_domains: list[str], results: int = 7) -> list[dict[str, str]]:
    api_key = os.environ.get("EXA_API_KEY")
    if not api_key:
        raise RuntimeError("EXA_API_KEY is not set")
    payload = {
        "query": EXA_QUERIES[topic],
        "type": "neural",
        "numResults": results,
        "startPublishedDate": f"{START_DATE.isoformat()}T00:00:00.000Z",
        "endPublishedDate": f"{REPORT_DATE.isoformat()}T23:59:59.000Z",
        "excludeDomains": exclude_domains,
        "contents": {
            "highlights": True,
            "text": {"maxCharacters": 1800},
        },
    }
    request = urllib.request.Request(
        EXA_ENDPOINT,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "x-api-key": api_key,
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=45) as response:
        data = json.loads(response.read().decode("utf-8"))
    rows = []
    for item in data.get("results", []):
        highlights = item.get("highlights") or []
        text = item.get("text") or ""
        content = " ".join(str(x) for x in highlights if x) or text
        rows.append(
            {
                "title": item.get("title") or "",
                "url": item.get("url") or "",
                "domain": urllib.parse.urlparse(item.get("url") or "").netloc,
                "published": item.get("publishedDate") or "",
                "score": str(item.get("score") or ""),
                "content": " ".join(content.split())[:900],
            }
        )
    return rows


def ultra_chunks(topic: str, limit: int = 7) -> list[dict[str, str]]:
    sys.path.insert(0, str(ROOT / "scripts"))
    from ultra_db import query_chunks

    rows = query_chunks(ULTRA_TERMS[topic], start_date=START_DATE, end_date=REPORT_DATE, limit=limit)
    return [
        {
            "published": row.get("published_date", ""),
            "source": row.get("source_type", ""),
            "title": row.get("title", ""),
            "companies": row.get("companies", ""),
            "tags": row.get("tags", ""),
            "content": row.get("content", "")[:900],
        }
        for row in rows
    ]


def esc(value: Any) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def compact(value: str, limit: int = 420) -> str:
    text = " ".join((value or "").split())
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + "..."


def split_semicolon(value: Any) -> list[str]:
    raw = str(value or "")
    return [part.strip() for part in re.split(r"[;；]", raw) if part.strip()]


def card_list(items: list[str], klass: str = "") -> str:
    return "".join(f'<span class="pill {esc(klass)}">{esc(item)}</span>' for item in items)


def source_card(source: dict[str, str], kind: str) -> str:
    if kind == "exa":
        title = source.get("title") or source.get("domain") or source.get("url")
        url = source.get("url", "")
        title_html = (
            f'<a href="{esc(url)}" target="_blank" rel="noreferrer">{esc(title)}</a>'
            if url
            else esc(title)
        )
        meta = f"{source.get('published','')} · {source.get('domain','')} · Exa"
    else:
        title = source.get("title") or source.get("companies") or source.get("tags") or "ultramarinus chunk"
        title_html = esc(title)
        meta = f"{source.get('published','')} · {source.get('source','')} · ultramarinus"
    return f"""
      <article class="source-card {esc(kind)}">
        <div class="source-title">{title_html}</div>
        <div class="source-meta">{esc(meta)}</div>
        <p>{esc(compact(source.get("content", ""), 520))}</p>
      </article>
    """


def topic_section(topic: str, watch: dict[str, Any], memory: str, exa_rows: list[dict[str, str]], ultra_rows: list[dict[str, str]]) -> str:
    baseline = memory_section(memory, "当前基石认知", 850) or str(watch.get("基石认知") or "")
    events = memory_section(memory, "关键事件时间线", 650)
    hypotheses = memory_section(memory, "待验证假设", 650)
    variables = split_semicolon(watch.get("核心变量"))
    events_kw = split_semicolon(watch.get("事件关键词"))
    products = split_semicolon(watch.get("产品关键词"))
    exa_html = "\n".join(source_card(row, "exa") for row in exa_rows) or '<div class="empty">无 Exa 结果</div>'
    ultra_html = "\n".join(source_card(row, "ultra") for row in ultra_rows) or '<div class="empty">无云端 chunks 结果</div>'
    return f"""
    <section class="topic">
      <div class="topic-head">
        <div>
          <h2>{esc(topic)}</h2>
          <div class="topic-sub">{esc(watch.get("一级行业"))} / {esc(watch.get("二级行业"))}</div>
        </div>
        <div class="source-count">
          <span>Exa {len(exa_rows)}</span>
          <span>Chunks {len(ultra_rows)}</span>
        </div>
      </div>

      <div class="panel emphasis">
        <h3>当前基石认知</h3>
        <p>{esc(baseline)}</p>
      </div>

      <div class="grid two">
        <div class="panel">
          <h3>核心变量</h3>
          <div class="pills">{card_list(variables[:14], "blue")}</div>
        </div>
        <div class="panel">
          <h3>事件触发词</h3>
          <div class="pills">{card_list(events_kw[:14], "amber")}</div>
        </div>
      </div>

      <div class="panel">
        <h3>产品/主题关键词</h3>
        <div class="pills">{card_list(products[:16])}</div>
      </div>

      <div class="panel">
        <h3>Exa 外部公开信息（高权重）</h3>
        <div class="sources">{exa_html}</div>
      </div>

      <div class="panel">
        <h3>ultramarinus 云端 chunks（辅助验证）</h3>
        <div class="sources">{ultra_html}</div>
      </div>

      <div class="grid two">
        <div class="panel">
          <h3>关键事件时间线</h3>
          <p class="preline">{esc(events)}</p>
        </div>
        <div class="panel">
          <h3>待验证假设</h3>
          <p class="preline">{esc(hypotheses)}</p>
        </div>
      </div>
    </section>
    """


def render_html(data: dict[str, Any]) -> str:
    sections = []
    for topic in REPORT_TOPICS:
        sections.append(
            topic_section(
                topic,
                data["watchlist"][topic],
                data["memory"].get(topic, ""),
                data["exa"].get(topic, []),
                data["ultra"].get(topic, []),
            )
        )
    generated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    digest = hashlib.sha1(json.dumps(data, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:12]
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>DER 5 Topics · 2026-06-14</title>
  <style>
    :root {{
      --bg: #f5f7fa;
      --panel: #ffffff;
      --text: #111827;
      --muted: #667085;
      --line: #d8dee8;
      --blue: #175cd3;
      --blue-bg: #eff6ff;
      --amber: #b54708;
      --amber-bg: #fff7ed;
      --green: #067647;
      --green-bg: #ecfdf3;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Microsoft YaHei", sans-serif;
      color: var(--text);
      background: var(--bg);
      line-height: 1.58;
    }}
    .wrap {{ max-width: 1220px; margin: 0 auto; padding: 28px 22px 54px; }}
    header.top {{
      border-bottom: 1px solid var(--line);
      padding-bottom: 18px;
      margin-bottom: 24px;
      display: flex;
      justify-content: space-between;
      gap: 18px;
      align-items: flex-end;
    }}
    h1 {{ margin: 0; font-size: 28px; letter-spacing: 0; }}
    .subtitle {{ color: var(--muted); font-size: 14px; margin-top: 6px; }}
    .summary {{
      min-width: 280px;
      display: grid;
      grid-template-columns: repeat(3, 1fr);
      gap: 8px;
    }}
    .metric {{ background: var(--panel); border: 1px solid var(--line); border-radius: 8px; padding: 10px 12px; }}
    .metric b {{ display: block; font-size: 22px; }}
    .metric span {{ color: var(--muted); font-size: 12px; }}
    .topic {{ margin: 28px 0 34px; }}
    .topic-head {{ display: flex; align-items: flex-end; justify-content: space-between; gap: 16px; margin-bottom: 12px; }}
    h2 {{ margin: 0; font-size: 24px; }}
    .topic-sub {{ color: var(--muted); margin-top: 3px; }}
    .source-count {{ display: flex; gap: 8px; flex-wrap: wrap; }}
    .source-count span {{ background: var(--green-bg); color: var(--green); border: 1px solid #abefc6; border-radius: 999px; padding: 4px 10px; font-size: 13px; }}
    .panel {{ background: var(--panel); border: 1px solid var(--line); border-radius: 8px; padding: 16px; margin-bottom: 12px; }}
    .panel.emphasis {{ border-left: 4px solid var(--blue); }}
    h3 {{ margin: 0 0 10px; font-size: 16px; }}
    p {{ margin: 0; }}
    .grid.two {{ display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }}
    .pills {{ display: flex; flex-wrap: wrap; gap: 7px; }}
    .pill {{ border: 1px solid var(--line); border-radius: 999px; padding: 4px 9px; background: #f8fafc; font-size: 13px; }}
    .pill.blue {{ color: var(--blue); background: var(--blue-bg); border-color: #b2ddff; }}
    .pill.amber {{ color: var(--amber); background: var(--amber-bg); border-color: #fedf89; }}
    .sources {{ display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }}
    .source-card {{ border: 1px solid var(--line); border-radius: 8px; padding: 12px; background: #fbfcfe; }}
    .source-card.exa {{ border-left: 3px solid var(--green); }}
    .source-card.ultra {{ border-left: 3px solid var(--blue); }}
    .source-title {{ font-weight: 650; margin-bottom: 4px; }}
    .source-title a {{ color: var(--blue); text-decoration: none; }}
    .source-meta {{ color: var(--muted); font-size: 12px; margin-bottom: 8px; }}
    .source-card p {{ font-size: 13.5px; color: #344054; }}
    .preline {{ white-space: pre-line; }}
    .empty {{ color: var(--muted); }}
    @media (max-width: 820px) {{
      header.top {{ display: block; }}
      .summary {{ margin-top: 14px; min-width: 0; }}
      .grid.two, .sources {{ grid-template-columns: 1fr; }}
    }}
  </style>
</head>
<body>
  <div class="wrap">
    <header class="top">
      <div>
        <h1>Daily Edge Radar · 5 个新增主题</h1>
        <div class="subtitle">截止日期: 2026-06-14 · generated_at: {esc(generated_at)} · source digest: {esc(digest)}</div>
        <div class="subtitle">范围限定: 煤炭、厄尔尼诺、美联储、锂矿、储能。Exa 外部公开信息作为高权重信息源，ultramarinus chunks 用于辅助验证。</div>
      </div>
      <div class="summary">
        <div class="metric"><b>5</b><span>主题</span></div>
        <div class="metric"><b>{sum(len(v) for v in data["exa"].values())}</b><span>Exa 结果</span></div>
        <div class="metric"><b>{sum(len(v) for v in data["ultra"].values())}</b><span>云端 chunks</span></div>
      </div>
    </header>
    {"".join(sections)}
  </div>
</body>
</html>
"""


def collect_sources() -> dict[str, Any]:
    load_dotenv(ROOT / ".env")
    watchlist = load_watchlist()
    exclude_domains = load_exclude_domains()
    data: dict[str, Any] = {
        "report_date": REPORT_DATE.isoformat(),
        "start_date": START_DATE.isoformat(),
        "watchlist": watchlist,
        "memory": {},
        "exa": {},
        "ultra": {},
    }
    for topic in REPORT_TOPICS:
        print(f"collecting {topic} exa")
        data["memory"][topic] = read_memory(topic)
        data["exa"][topic] = exa_search(topic, exclude_domains)
        print(f"collecting {topic} ultramarinus")
        try:
            data["ultra"][topic] = ultra_chunks(topic)
        except Exception as exc:
            data["ultra"][topic] = [{"source": "error", "content": str(exc)}]
    return data


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    data = collect_sources()
    SOURCE_CACHE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    output = OUT_DIR / "der_5topics_20260614.html"
    output.write_text(render_html(data), encoding="utf-8")
    print(f"html={output}")
    print(f"sources={SOURCE_CACHE}")
    print(f"exa_rows={sum(len(v) for v in data['exa'].values())}")
    print(f"ultra_rows={sum(len(v) for v in data['ultra'].values())}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
