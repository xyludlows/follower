import argparse
import csv
import html
from datetime import datetime
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
RANK_RESULTS = ROOT / "outputs" / "llm_rank" / "rank_results.csv"
COMBINED_CANDIDATES = ROOT / "outputs" / "combined" / "llm_candidates_with_content.csv"
DRY_RUN_CANDIDATES = ROOT / "outputs" / "dry_run" / "llm_candidates_with_content.csv"
CANDIDATES = COMBINED_CANDIDATES if COMBINED_CANDIDATES.exists() else DRY_RUN_CANDIDATES
OUT_DIR = ROOT / "outputs" / "html"


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def esc(value: Any) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def short_text(value: str, limit: int = 500) -> str:
    value = " ".join((value or "").split())
    if len(value) <= limit:
        return value
    return value[:limit].rstrip() + "..."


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
        if not source:
            source = next(
                (
                    item
                    for item in candidate_rows
                    if item.get("watch_name", "") == row.get("watch_name", "")
                    and item.get("topic_id", "") == row.get("topic_id", "")
                ),
                {},
            )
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
    filter_reason = row.get("filter_reason", "")
    source_text = short_text(row.get("source_text", ""), 900)
    source_block = ""
    if source_text:
        source_block = f"""
          <details class="source">
            <summary>原文片段</summary>
            <p>{esc(source_text)}</p>
          </details>
        """
    source_info = f"""
      <div class="source-line">
        <span>{esc(row.get("source_type", "") or "unknown_source")}</span>
        <span>{esc(row.get("source_domain", ""))}</span>
        {source_link(row)}
      </div>
    """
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
        {source_info}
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


def render_html(rows: list[dict[str, str]]) -> str:
    rows = sort_rows(rows)
    p0 = [row for row in rows if row.get("priority") == "P0"]
    p1 = [row for row in rows if row.get("priority") == "P1"]
    filtered = [row for row in rows if row.get("priority") == "FILTER"]
    generated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>DER Daily Edge Radar</title>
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
        <div class="subtitle">generated_at: {esc(generated_at)} · source: ultramarinus txt short + Exa + watchlist + LLM</div>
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


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rank-results", type=Path, default=RANK_RESULTS)
    parser.add_argument("--candidates", type=Path, default=CANDIDATES)
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args()

    rank_rows = read_csv(args.rank_results)
    candidate_rows = read_csv(args.candidates)
    merged = merge_rows(rank_rows, candidate_rows)

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    output = args.output or OUT_DIR / f"der_report_{datetime.now().strftime('%Y%m%d_%H%M%S')}.html"
    output.write_text(render_html(merged), encoding="utf-8")
    print(f"html={output}")
    print(f"rows={len(merged)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
