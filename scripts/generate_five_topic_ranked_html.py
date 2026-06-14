import csv
import hashlib
import html
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
SOURCE_CACHE = ROOT / "outputs" / "html" / "der_5topics_20260614_sources.json"
OUT_DIR = ROOT / "outputs" / "five_topics"
HTML_OUT = ROOT / "outputs" / "html" / "der_5topics_ranked_20260614.html"
TOPICS = ["煤炭", "厄尔尼诺", "美联储", "锂矿", "储能"]

CANDIDATE_FIELDS = [
    "watch_name",
    "source_type",
    "source_url",
    "source_title",
    "source_domain",
    "stock_code",
    "priority",
    "topic_id",
    "published_at",
    "match_type",
    "score",
    "name_hits",
    "product_hits",
    "variable_hits",
    "event_hits",
    "customer_hits",
    "competitor_hits",
    "industry_hits",
    "content_hash",
    "first_line",
    "content",
    "search_query",
]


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


def content_hash(text: str) -> str:
    normalized = re.sub(r"\s+", "", text or "").lower()
    return hashlib.sha1(normalized.encode("utf-8")).hexdigest()[:16]


def first_line(text: str, limit: int = 180) -> str:
    text = " ".join((text or "").split())
    return text[:limit].rstrip()


def build_candidate_rows(
    data: dict[str, Any],
    topics: list[str] | None = None,
    per_topic_exa: int = 5,
    per_topic_ultra: int = 2,
) -> list[dict[str, str]]:
    topics = topics or TOPICS
    rows: list[dict[str, str]] = []
    for topic in topics:
        for idx, item in enumerate(data.get("exa", {}).get(topic, [])[:per_topic_exa], start=1):
            content = str(item.get("content") or "")
            rows.append(
                {
                    "watch_name": topic,
                    "source_type": "exa_search",
                    "source_url": str(item.get("url") or ""),
                    "source_title": str(item.get("title") or item.get("domain") or ""),
                    "source_domain": str(item.get("domain") or ""),
                    "stock_code": "",
                    "priority": "观察",
                    "topic_id": f"exa_{idx:03d}",
                    "published_at": str(item.get("published") or ""),
                    "match_type": "exa",
                    "score": str(100 - idx),
                    "name_hits": "",
                    "product_hits": "",
                    "variable_hits": "",
                    "event_hits": "",
                    "customer_hits": "",
                    "competitor_hits": "",
                    "industry_hits": "",
                    "content_hash": content_hash(content + str(item.get("url") or "")),
                    "first_line": first_line(content),
                    "content": content,
                    "search_query": "",
                }
            )
        for idx, item in enumerate(data.get("ultra", {}).get(topic, [])[:per_topic_ultra], start=1):
            content = str(item.get("content") or "")
            rows.append(
                {
                    "watch_name": topic,
                    "source_type": "ultramarinus_txt_short",
                    "source_url": "",
                    "source_title": str(item.get("title") or item.get("companies") or item.get("tags") or ""),
                    "source_domain": "ultramarinus",
                    "stock_code": "",
                    "priority": "观察",
                    "topic_id": f"ultra_{idx:03d}",
                    "published_at": str(item.get("published") or ""),
                    "match_type": str(item.get("source") or "chunk"),
                    "score": str(80 - idx),
                    "name_hits": "",
                    "product_hits": "",
                    "variable_hits": "",
                    "event_hits": "",
                    "customer_hits": "",
                    "competitor_hits": "",
                    "industry_hits": "",
                    "content_hash": content_hash(content + str(item.get("published") or "")),
                    "first_line": first_line(content),
                    "content": content,
                    "search_query": "",
                }
            )
    return rows


def write_candidates(path: Path, rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=CANDIDATE_FIELDS)
        writer.writeheader()
        writer.writerows({field: row.get(field, "") for field in CANDIDATE_FIELDS} for row in rows)


def esc(value: Any) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def short_text(value: str, limit: int = 900) -> str:
    text = " ".join((value or "").split())
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + "..."


def candidate_index(rows: list[dict[str, str]]) -> dict[tuple[str, str, str], dict[str, str]]:
    return {
        (row.get("watch_name", ""), row.get("topic_id", ""), row.get("source_type", "")): row
        for row in rows
    }


def merge_rows(rank_rows: list[dict[str, str]], candidate_rows: list[dict[str, str]]) -> list[dict[str, str]]:
    index = candidate_index(candidate_rows)
    merged = []
    for row in rank_rows:
        source = index.get((row.get("watch_name", ""), row.get("topic_id", ""), row.get("source_type", "")), {})
        item = dict(row)
        item["first_line"] = source.get("first_line", "")
        item["source_text"] = source.get("content", "")
        item["match_type"] = source.get("match_type", "")
        item["recall_score"] = source.get("score", "")
        merged.append(item)
    return merged


def sort_rows(rows: list[dict[str, str]]) -> list[dict[str, str]]:
    priority_order = {"P0": 0, "P1": 1, "FILTER": 2}
    direction_order = {"positive": 0, "negative": 1, "mixed": 2, "verify": 3, "neutral": 4}

    def confidence(row: dict[str, str]) -> float:
        try:
            return float(row.get("confidence", "") or 0)
        except ValueError:
            return 0.0

    return sorted(
        rows,
        key=lambda row: (
            priority_order.get(row.get("priority", ""), 9),
            direction_order.get(row.get("direction", ""), 9),
            -confidence(row),
            row.get("watch_name", ""),
            row.get("topic_id", ""),
        ),
    )


def badge(label: str, value: str) -> str:
    if not value:
        return ""
    klass = f"badge badge-{value.lower()}"
    return f'<span class="{esc(klass)}">{esc(label)}: {esc(value)}</span>'


def source_link(row: dict[str, str]) -> str:
    url = row.get("source_url", "")
    title = row.get("source_title", "") or row.get("source_domain", "") or url
    if not url:
        return esc(title)
    return f'<a href="{esc(url)}" target="_blank" rel="noreferrer">{esc(title or url)}</a>'


def metric_card(label: str, value: int, klass: str = "") -> str:
    return f"""
      <div class="metric {esc(klass)}">
        <div class="metric-label">{esc(label)}</div>
        <div class="metric-value">{value}</div>
      </div>
    """


def row_card(row: dict[str, str]) -> str:
    priority = row.get("priority", "")
    title = f"{row.get('watch_name', '')} / topic {row.get('topic_id', '')}"
    source_text = short_text(row.get("source_text", ""), 900)
    source_block = ""
    if source_text:
        source_block = f"""
          <details class="source">
            <summary>原文片段</summary>
            <p>{esc(source_text)}</p>
          </details>
        """
    filter_reason = row.get("filter_reason", "")
    filter_block = ""
    if priority == "FILTER" and filter_reason:
        filter_block = f"""
          <div class="field">
            <div class="field-label">过滤原因</div>
            <div class="field-body">{esc(filter_reason)}</div>
          </div>
        """
    first_line = row.get("first_line", "")
    first_line_block = f'<p class="first-line">{esc(first_line)}</p>' if first_line else ""
    return f"""
      <article class="item item-{esc(priority.lower())}">
        <header class="item-head">
          <div>
            <div class="item-title">{esc(title)}</div>
            <div class="item-meta">
              {badge("direction", row.get("direction", ""))}
              {badge("evidence", row.get("evidence_strength", ""))}
              {badge("confidence", row.get("confidence", ""))}
              {badge("source", row.get("source_type", ""))}
              {badge("match", row.get("match_type", ""))}
              {badge("recall", row.get("recall_score", ""))}
            </div>
          </div>
          <div class="priority">{esc(priority)}</div>
        </header>
        <div class="source-line">
          <span>{esc(row.get("source_type", "") or "unknown_source")}</span>
          <span>{esc(row.get("source_domain", ""))}</span>
          {source_link(row)}
        </div>
        {first_line_block}
        <div class="grid">
          <div class="field">
            <div class="field-label">基石认知映射</div>
            <div class="field-body">{esc(row.get("previous_view", ""))}</div>
          </div>
          <div class="field">
            <div class="field-label">新增信息</div>
            <div class="field-body">{esc(row.get("new_info", ""))}</div>
          </div>
          <div class="field field-wide">
            <div class="field-label">边际变化</div>
            <div class="field-body">{esc(row.get("delta", ""))}</div>
          </div>
          <div class="field">
            <div class="field-label">影响变量</div>
            <div class="field-body">{esc(row.get("impact_variables", ""))}</div>
          </div>
          <div class="field">
            <div class="field-label">传导链条</div>
            <div class="field-body">{esc(row.get("transmission_chain", ""))}</div>
          </div>
          <div class="field field-wide">
            <div class="field-label">建议动作</div>
            <div class="field-body">{esc(row.get("suggested_action", ""))}</div>
          </div>
          {filter_block}
        </div>
        {source_block}
      </article>
    """


def section(title: str, rows: list[dict[str, str]], collapsed: bool = False) -> str:
    cards = "\n".join(row_card(row) for row in rows) if rows else '<div class="empty">none</div>'
    if collapsed:
        return f"""
          <details class="section" open>
            <summary>{esc(title)} <span>{len(rows)}</span></summary>
            <div class="section-body">{cards}</div>
          </details>
        """
    return f"""
      <section class="section">
        <h2>{esc(title)} <span>{len(rows)}</span></h2>
        <div class="section-body">{cards}</div>
      </section>
    """


def grouped_sections(rows: list[dict[str, str]], topic_order: list[str] | None = None) -> str:
    topic_order = topic_order or TOPICS
    grouped: dict[str, list[dict[str, str]]] = {}
    for row in rows:
        grouped.setdefault(row.get("watch_name", ""), []).append(row)

    ordered_topics = [topic for topic in topic_order if topic in grouped]
    ordered_topics.extend(topic for topic in sorted(grouped) if topic not in ordered_topics)

    parts = []
    for topic in ordered_topics:
        topic_rows = sort_rows(grouped[topic])
        p0 = [row for row in topic_rows if row.get("priority") == "P0"]
        p1 = [row for row in topic_rows if row.get("priority") == "P1"]
        filtered = [row for row in topic_rows if row.get("priority") == "FILTER"]
        p0_html = "\n".join(row_card(row) for row in p0) if p0 else '<div class="empty">none</div>'
        p1_html = "\n".join(row_card(row) for row in p1) if p1 else '<div class="empty">none</div>'
        filter_html = "\n".join(row_card(row) for row in filtered) if filtered else '<div class="empty">none</div>'
        parts.append(
            f"""
      <section class="topic-group" id="topic-{esc(topic)}">
        <header class="topic-head">
          <div>
            <h2>{esc(topic)}</h2>
            <div class="topic-sub">按 watchlist 公司简称归拢的信息条目</div>
          </div>
          <div class="topic-metrics">
            <span>Total {len(topic_rows)}</span>
            <span class="p0">P0 {len(p0)}</span>
            <span class="p1">P1 {len(p1)}</span>
            <span>FILTER {len(filtered)}</span>
          </div>
        </header>
        <div class="topic-body">
          <section class="topic-priority">
            <h3>P0 <span>{len(p0)}</span></h3>
            <div class="section-body">{p0_html}</div>
          </section>
          <section class="topic-priority">
            <h3>P1 <span>{len(p1)}</span></h3>
            <div class="section-body">{p1_html}</div>
          </section>
          <details class="topic-priority filter-group" open>
            <summary>FILTER <span>{len(filtered)}</span></summary>
            <div class="section-body">{filter_html}</div>
          </details>
        </div>
      </section>
            """
        )
    return "\n".join(parts)


def render_ranked_html(rank_rows: list[dict[str, str]], candidate_rows: list[dict[str, str]]) -> str:
    rows = sort_rows(merge_rows(rank_rows, candidate_rows))
    p0 = [row for row in rows if row.get("priority") == "P0"]
    p1 = [row for row in rows if row.get("priority") == "P1"]
    filtered = [row for row in rows if row.get("priority") == "FILTER"]
    generated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>DER Daily Edge Radar · 5 Topics</title>
  <style>
    :root {{
      --bg: #f6f7f8;
      --panel: #ffffff;
      --text: #111827;
      --muted: #667085;
      --line: #d9dee5;
      --p0: #b42318;
      --p0-bg: #fff3f1;
      --p1: #175cd3;
      --p1-bg: #eff6ff;
      --filter: #475467;
      --filter-bg: #f2f4f7;
      --green: #067647;
      --amber: #b54708;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Microsoft YaHei", sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.55;
    }}
    .wrap {{ max-width: 1240px; margin: 0 auto; padding: 28px 24px 48px; }}
    .topbar {{
      display: flex;
      justify-content: space-between;
      gap: 20px;
      align-items: flex-end;
      padding-bottom: 18px;
      border-bottom: 1px solid var(--line);
    }}
    h1 {{ margin: 0; font-size: 28px; letter-spacing: 0; }}
    .subtitle {{ color: var(--muted); margin-top: 6px; font-size: 14px; }}
    .metrics {{ display: grid; grid-template-columns: repeat(4, minmax(86px, 1fr)); gap: 10px; min-width: 420px; }}
    .metric {{ background: var(--panel); border: 1px solid var(--line); padding: 12px 14px; border-radius: 8px; }}
    .metric-label {{ color: var(--muted); font-size: 12px; }}
    .metric-value {{ font-size: 24px; font-weight: 700; margin-top: 2px; }}
    .metric-p0 .metric-value {{ color: var(--p0); }}
    .metric-p1 .metric-value {{ color: var(--p1); }}
    .layout {{ display: grid; grid-template-columns: minmax(0, 1fr); gap: 24px; margin-top: 24px; }}
    .section {{ display: block; }}
    .section h2, .section summary {{
      margin: 0 0 12px;
      font-size: 18px;
      font-weight: 750;
      cursor: default;
    }}
    .section summary {{ cursor: pointer; }}
    .section h2 span, .section summary span {{ color: var(--muted); font-weight: 600; margin-left: 6px; }}
    .section-body {{ display: grid; gap: 14px; }}
    .item {{
      background: var(--panel);
      border: 1px solid var(--line);
      border-left-width: 5px;
      border-radius: 8px;
      padding: 16px;
    }}
    .item-p0 {{ border-left-color: var(--p0); }}
    .item-p1 {{ border-left-color: var(--p1); }}
    .item-filter {{ border-left-color: #98a2b3; }}
    .item-head {{ display: flex; justify-content: space-between; gap: 16px; align-items: flex-start; }}
    .item-title {{ font-size: 17px; font-weight: 750; }}
    .priority {{
      min-width: 58px;
      text-align: center;
      border-radius: 6px;
      padding: 5px 8px;
      font-weight: 800;
      background: var(--filter-bg);
      color: var(--filter);
    }}
    .item-p0 .priority {{ background: var(--p0-bg); color: var(--p0); }}
    .item-p1 .priority {{ background: var(--p1-bg); color: var(--p1); }}
    .item-meta {{ display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }}
    .badge {{ display: inline-flex; align-items: center; min-height: 24px; padding: 2px 8px; border-radius: 999px; background: #f2f4f7; color: #344054; font-size: 12px; }}
    .badge-positive, .badge-strong, .badge-high {{ background: #ecfdf3; color: var(--green); }}
    .badge-negative {{ background: #fff1f3; color: var(--p0); }}
    .badge-medium, .badge-mixed, .badge-verify {{ background: #fffaeb; color: var(--amber); }}
    .first-line {{ margin: 12px 0 0; color: #344054; font-size: 14px; }}
    .source-line {{ display: flex; flex-wrap: wrap; gap: 8px; margin-top: 10px; color: var(--muted); font-size: 13px; }}
    .source-line span {{ color: var(--muted); }}
    .source-line a {{ color: #175cd3; text-decoration: none; word-break: break-all; }}
    .source-line a:hover {{ text-decoration: underline; }}
    .grid {{ display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; margin-top: 14px; }}
    .field {{
      border: 1px solid #eaecf0;
      border-radius: 8px;
      padding: 10px 12px;
      background: #fcfcfd;
    }}
    .field-wide {{ grid-column: 1 / -1; }}
    .field-label {{ color: var(--muted); font-size: 12px; margin-bottom: 4px; }}
    .field-body {{ font-size: 14px; word-break: break-word; }}
    .source {{ margin-top: 12px; border-top: 1px dashed var(--line); padding-top: 10px; color: #344054; }}
    .source summary {{ cursor: pointer; color: var(--muted); font-size: 13px; }}
    .source p {{ margin: 8px 0 0; font-size: 13px; }}
    .empty {{ color: var(--muted); background: var(--panel); border: 1px solid var(--line); border-radius: 8px; padding: 14px; }}
    @media (max-width: 780px) {{
      .wrap {{ padding: 20px 14px 36px; }}
      .topbar {{ align-items: stretch; flex-direction: column; }}
      .metrics {{ grid-template-columns: repeat(2, minmax(0, 1fr)); min-width: 0; }}
      .grid {{ grid-template-columns: 1fr; }}
      .item-head {{ flex-direction: column; }}
      .priority {{ align-self: flex-start; }}
    }}
  </style>
</head>
<body>
  <main class="wrap">
    <header class="topbar">
      <div>
        <h1>DER Daily Edge Radar</h1>
        <div class="subtitle">截止日期: 2026-06-14 · generated_at: {esc(generated_at)} · source: Exa + ultramarinus chunks + watchlist + memory + LLM</div>
        <div class="subtitle">范围限定: 煤炭、厄尔尼诺、美联储、锂矿、储能；Exa 候选优先级高于云端 chunks。</div>
      </div>
      <div class="metrics">
        {metric_card("Total", len(rows))}
        {metric_card("P0", len(p0), "metric-p0")}
        {metric_card("P1", len(p1), "metric-p1")}
        {metric_card("FILTER", len(filtered))}
      </div>
    </header>
    <div class="layout">
      {section("P0", p0)}
      {section("P1", p1)}
      {section("FILTER", filtered, collapsed=True)}
    </div>
  </main>
</body>
</html>
"""


def render_grouped_ranked_html(
    rank_rows: list[dict[str, str]],
    candidate_rows: list[dict[str, str]],
    topic_order: list[str] | None = None,
) -> str:
    rows = sort_rows(merge_rows(rank_rows, candidate_rows))
    p0 = [row for row in rows if row.get("priority") == "P0"]
    p1 = [row for row in rows if row.get("priority") == "P1"]
    filtered = [row for row in rows if row.get("priority") == "FILTER"]
    generated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>DER Daily Edge Radar · Grouped</title>
  <style>
    :root {{
      --bg: #f6f7f8;
      --panel: #ffffff;
      --text: #111827;
      --muted: #667085;
      --line: #d9dee5;
      --p0: #b42318;
      --p0-bg: #fff3f1;
      --p1: #175cd3;
      --p1-bg: #eff6ff;
      --filter: #475467;
      --filter-bg: #f2f4f7;
      --green: #067647;
      --amber: #b54708;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Microsoft YaHei", sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.55;
    }}
    .wrap {{ max-width: 1240px; margin: 0 auto; padding: 28px 24px 48px; }}
    .topbar {{
      display: flex;
      justify-content: space-between;
      gap: 20px;
      align-items: flex-end;
      padding-bottom: 18px;
      border-bottom: 1px solid var(--line);
    }}
    h1 {{ margin: 0; font-size: 28px; letter-spacing: 0; }}
    .subtitle {{ color: var(--muted); margin-top: 6px; font-size: 14px; }}
    .metrics {{ display: grid; grid-template-columns: repeat(4, minmax(86px, 1fr)); gap: 10px; min-width: 420px; }}
    .metric {{ background: var(--panel); border: 1px solid var(--line); padding: 12px 14px; border-radius: 8px; }}
    .metric-label {{ color: var(--muted); font-size: 12px; }}
    .metric-value {{ font-size: 24px; font-weight: 700; margin-top: 2px; }}
    .metric-p0 .metric-value {{ color: var(--p0); }}
    .metric-p1 .metric-value {{ color: var(--p1); }}
    .layout {{ display: grid; grid-template-columns: minmax(0, 1fr); gap: 26px; margin-top: 24px; }}
    .topic-group {{
      background: transparent;
      border-top: 1px solid var(--line);
      padding-top: 22px;
    }}
    .topic-head {{ display: flex; justify-content: space-between; gap: 16px; align-items: flex-end; margin-bottom: 14px; }}
    .topic-head h2 {{ margin: 0; font-size: 22px; }}
    .topic-sub {{ color: var(--muted); font-size: 13px; margin-top: 4px; }}
    .topic-metrics {{ display: flex; flex-wrap: wrap; gap: 7px; justify-content: flex-end; }}
    .topic-metrics span {{
      border: 1px solid var(--line);
      background: var(--panel);
      border-radius: 999px;
      padding: 4px 10px;
      font-size: 12px;
      color: #344054;
      font-weight: 650;
    }}
    .topic-metrics .p0 {{ color: var(--p0); background: var(--p0-bg); border-color: #fecdca; }}
    .topic-metrics .p1 {{ color: var(--p1); background: var(--p1-bg); border-color: #b2ddff; }}
    .topic-body {{ display: grid; gap: 14px; }}
    .topic-priority h3, .topic-priority summary {{
      margin: 0 0 10px;
      font-size: 16px;
      font-weight: 750;
    }}
    .topic-priority h3 span, .topic-priority summary span {{ color: var(--muted); margin-left: 6px; }}
    .topic-priority summary {{ cursor: pointer; }}
    .section-body {{ display: grid; gap: 14px; }}
    .item {{
      background: var(--panel);
      border: 1px solid var(--line);
      border-left-width: 5px;
      border-radius: 8px;
      padding: 16px;
    }}
    .item-p0 {{ border-left-color: var(--p0); }}
    .item-p1 {{ border-left-color: var(--p1); }}
    .item-filter {{ border-left-color: #98a2b3; }}
    .item-head {{ display: flex; justify-content: space-between; gap: 16px; align-items: flex-start; }}
    .item-title {{ font-size: 17px; font-weight: 750; }}
    .priority {{
      min-width: 58px;
      text-align: center;
      border-radius: 6px;
      padding: 5px 8px;
      font-weight: 800;
      background: var(--filter-bg);
      color: var(--filter);
    }}
    .item-p0 .priority {{ background: var(--p0-bg); color: var(--p0); }}
    .item-p1 .priority {{ background: var(--p1-bg); color: var(--p1); }}
    .item-meta {{ display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }}
    .badge {{ display: inline-flex; align-items: center; min-height: 24px; padding: 2px 8px; border-radius: 999px; background: #f2f4f7; color: #344054; font-size: 12px; }}
    .badge-positive, .badge-strong, .badge-high {{ background: #ecfdf3; color: var(--green); }}
    .badge-negative {{ background: #fff1f3; color: var(--p0); }}
    .badge-medium, .badge-mixed, .badge-verify {{ background: #fffaeb; color: var(--amber); }}
    .first-line {{ margin: 12px 0 0; color: #344054; font-size: 14px; }}
    .source-line {{ display: flex; flex-wrap: wrap; gap: 8px; margin-top: 10px; color: var(--muted); font-size: 13px; }}
    .source-line span {{ color: var(--muted); }}
    .source-line a {{ color: #175cd3; text-decoration: none; word-break: break-all; }}
    .source-line a:hover {{ text-decoration: underline; }}
    .grid {{ display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; margin-top: 14px; }}
    .field {{
      border: 1px solid #eaecf0;
      border-radius: 8px;
      padding: 10px 12px;
      background: #fcfcfd;
    }}
    .field-wide {{ grid-column: 1 / -1; }}
    .field-label {{ color: var(--muted); font-size: 12px; margin-bottom: 4px; }}
    .field-body {{ font-size: 14px; word-break: break-word; }}
    .source {{ margin-top: 12px; border-top: 1px dashed var(--line); padding-top: 10px; color: #344054; }}
    .source summary {{ cursor: pointer; color: var(--muted); font-size: 13px; }}
    .source p {{ margin: 8px 0 0; font-size: 13px; }}
    .empty {{ color: var(--muted); background: var(--panel); border: 1px solid var(--line); border-radius: 8px; padding: 14px; }}
    @media (max-width: 780px) {{
      .wrap {{ padding: 20px 14px 36px; }}
      .topbar {{ align-items: stretch; flex-direction: column; }}
      .metrics {{ grid-template-columns: repeat(2, minmax(0, 1fr)); min-width: 0; }}
      .topic-head {{ align-items: stretch; flex-direction: column; }}
      .topic-metrics {{ justify-content: flex-start; }}
      .grid {{ grid-template-columns: 1fr; }}
      .item-head {{ flex-direction: column; }}
      .priority {{ align-self: flex-start; }}
    }}
  </style>
</head>
<body>
  <main class="wrap">
    <header class="topbar">
      <div>
        <h1>DER Daily Edge Radar</h1>
        <div class="subtitle">截止日期: 2026-06-14 · generated_at: {esc(generated_at)} · source: Exa + ultramarinus chunks + watchlist + memory + LLM</div>
        <div class="subtitle">主体按 watchlist「公司简称」归拢；每个主题内保留原信息条目的完整字段。</div>
      </div>
      <div class="metrics">
        {metric_card("Total", len(rows))}
        {metric_card("P0", len(p0), "metric-p0")}
        {metric_card("P1", len(p1), "metric-p1")}
        {metric_card("FILTER", len(filtered))}
      </div>
    </header>
    <div class="layout">
      {grouped_sections(rows, topic_order)}
    </div>
  </main>
</body>
</html>
"""


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def write_ranked_html(rank_csv: Path, candidates_csv: Path, output: Path) -> None:
    rank_rows = read_csv(rank_csv)
    candidate_rows = read_csv(candidates_csv)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(render_grouped_ranked_html(rank_rows, candidate_rows), encoding="utf-8")


def run_llm_rank(candidates: list[dict[str, str]], model: str | None = None) -> tuple[Path, Path]:
    sys.path.insert(0, str(ROOT / "scripts"))
    import der_llm_rank

    load_dotenv(ROOT / ".env")
    der_llm_rank.load_dotenv(ROOT / ".env")
    if model:
        der_llm_rank.DEFAULT_MODEL = model
    else:
        der_llm_rank.DEFAULT_MODEL = os.environ.get("DER_LLM_MODEL", der_llm_rank.DEFAULT_MODEL)

    watchlist = der_llm_rank.load_watchlist(der_llm_rank.WATCHLIST)
    records = []
    for idx, candidate in enumerate(candidates, start=1):
        watch = watchlist.get(candidate.get("watch_name", ""), {})
        records.append(der_llm_rank.jsonl_record(idx, candidate, watch))

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    prompts = OUT_DIR / "rank_prompts_20260614.jsonl"
    raw = OUT_DIR / "rank_results_raw_20260614.jsonl"
    rank_csv = OUT_DIR / "rank_results_20260614.csv"
    rank_md = OUT_DIR / "rank_report_20260614.md"
    der_llm_rank.write_prompt_jsonl(records, prompts)
    if not records:
        raise RuntimeError("no candidates to rank")
    config = der_llm_rank.resolve_llm_config(der_llm_rank.DEFAULT_MODEL)
    if not config["api_key"]:
        raise RuntimeError("LLM API key is not set")
    results = der_llm_rank.call_openai(records, raw)
    rows = der_llm_rank.flatten_results(results)
    der_llm_rank.write_results_csv(rows, rank_csv)
    der_llm_rank.write_markdown(rows, rank_md)
    return rank_csv, raw


def main() -> int:
    if not SOURCE_CACHE.exists():
        raise RuntimeError(f"missing source cache: {SOURCE_CACHE}")
    data = json.loads(SOURCE_CACHE.read_text(encoding="utf-8"))
    candidates = build_candidate_rows(data, per_topic_exa=5, per_topic_ultra=2)
    candidates_csv = OUT_DIR / "candidates_20260614.csv"
    write_candidates(candidates_csv, candidates)
    rank_csv, raw = run_llm_rank(candidates)
    write_ranked_html(rank_csv, candidates_csv, HTML_OUT)
    print(f"candidates={candidates_csv}")
    print(f"rank_csv={rank_csv}")
    print(f"raw_results={raw}")
    print(f"html={HTML_OUT}")
    print(f"candidate_rows={len(candidates)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
