import csv
import hashlib
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from openpyxl import load_workbook


ROOT = Path(__file__).resolve().parents[1]
WATCHLIST = ROOT / "watchlist_ultramarinus_seed.xlsx"
TXT_SHORT_ROOT = Path(r"D:\projects\ultramarinus\workspace\01_raw\txt_short")
OUT_DIR = ROOT / "outputs" / "dry_run"


GLOBAL_EVENT_TERMS = [
    "爆炸",
    "停产",
    "限产",
    "涨价",
    "降价",
    "制裁",
    "出口管制",
    "招标",
    "中标",
    "召回",
    "临床失败",
    "产能爬坡",
    "订单",
    "扩产",
    "复产",
    "供给",
    "缺口",
    "去库",
    "交期",
    "验证",
    "客户突破",
]

LOW_SIGNAL_TERMS = {
    "产能释放",
    "国产替代",
    "客户验证",
    "验证",
    "客户突破",
    "订单",
    "扩产",
    "供给",
    "缺口",
    "交期",
    "涨价",
    "放量",
}


@dataclass
class Topic:
    topic_id: int
    published_at: str
    content: str
    first_line: str
    content_hash: str
    char_count: int


@dataclass
class WatchItem:
    enabled: bool
    code: str
    name: str
    aliases: list[str]
    priority: str
    industry1: str
    industry2: str
    product_terms: list[str]
    variables: list[str]
    event_terms: list[str]
    customer_terms: list[str]
    competitor_terms: list[str]
    baseline: str
    note: str


def split_terms(value: object) -> list[str]:
    if value is None:
        return []
    text = str(value).strip()
    if not text:
        return []
    parts = re.split(r"[;,，；、\n]+", text)
    seen = set()
    terms = []
    for part in parts:
        term = part.strip()
        if len(term) < 2:
            continue
        key = term.lower()
        if key not in seen:
            seen.add(key)
            terms.append(term)
    return terms


def normalize_text(text: str) -> str:
    return re.sub(r"\s+", "", text).lower()


def content_hash(text: str) -> str:
    normalized = normalize_text(text)
    return hashlib.sha1(normalized.encode("utf-8")).hexdigest()[:16]


def latest_txt_file(root: Path) -> Path:
    files = sorted(
        root.glob("*/*短评信息-*.txt"),
        key=lambda p: (p.parent.name, p.stat().st_mtime),
        reverse=True,
    )
    if not files:
        raise FileNotFoundError(f"No txt_short files found under {root}")
    return files[0]


def parse_header(text: str) -> dict[str, str]:
    header = {}
    for line in text.splitlines()[:8]:
        if "：" in line:
            key, value = line.split("：", 1)
            header[key.strip()] = value.strip()
    return header


def parse_topics(path: Path) -> tuple[dict[str, str], list[Topic]]:
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    header = parse_header(text)
    pattern = re.compile(
        r"(?ms)^【主题\s*(\d+)】\s*\n【时间】([^\n]+)\s*\n【内容】\s*\n(.*?)(?=^【主题\s*\d+】\s*$|\Z)"
    )
    topics = []
    for match in pattern.finditer(text):
        topic_id = int(match.group(1))
        published_at = match.group(2).strip()
        content = match.group(3).strip()
        content = re.sub(r"\n?-{20,}\s*$", "", content).strip()
        first_line = next((line.strip() for line in content.splitlines() if line.strip()), "")
        topics.append(
            Topic(
                topic_id=topic_id,
                published_at=published_at,
                content=content,
                first_line=first_line,
                content_hash=content_hash(content),
                char_count=len(content),
            )
        )
    return header, topics


def load_watchlist(path: Path) -> list[WatchItem]:
    wb = load_workbook(path, read_only=True, data_only=True)
    ws = wb["companies"]
    headers = [cell.value for cell in ws[1]]
    rows = []
    for values in ws.iter_rows(min_row=2, values_only=True):
        data = dict(zip(headers, values))
        if not data.get("公司简称"):
            continue
        enabled = str(data.get("是否启用", "1")).strip() not in {"0", "False", "false", ""}
        rows.append(
            WatchItem(
                enabled=enabled,
                code=str(data.get("股票代码") or "").strip(),
                name=str(data.get("公司简称") or "").strip(),
                aliases=split_terms(data.get("别名")),
                priority=str(data.get("优先级") or "").strip(),
                industry1=str(data.get("一级行业") or "").strip(),
                industry2=str(data.get("二级行业") or "").strip(),
                product_terms=split_terms(data.get("产品关键词")),
                variables=split_terms(data.get("核心变量")),
                event_terms=split_terms(data.get("事件关键词")),
                customer_terms=split_terms(data.get("客户关键词")),
                competitor_terms=split_terms(data.get("竞争对手")),
                baseline=str(data.get("基石认知") or "").strip(),
                note=str(data.get("备注") or "").strip(),
            )
        )
    return rows


def find_terms(content: str, terms: list[str]) -> list[str]:
    lowered = content.lower()
    hits = []
    for term in terms:
        if term.lower() in lowered:
            hits.append(term)
    return hits


def score_hit(item: WatchItem, topic: Topic) -> dict[str, object] | None:
    content = topic.content
    name_hits = find_terms(content, [item.name])
    alias_hits = find_terms(content, item.aliases)
    code_hits = find_terms(content, [item.code] if item.code else [])
    product_hits = find_terms(content, item.product_terms)
    variable_hits = find_terms(content, item.variables)
    specific_variable_hits = [term for term in variable_hits if term not in LOW_SIGNAL_TERMS]
    event_hits = find_terms(content, item.event_terms + GLOBAL_EVENT_TERMS)
    customer_hits = find_terms(content, item.customer_terms)
    competitor_hits = find_terms(content, item.competitor_terms)
    industry_hits = find_terms(content, [item.industry1, item.industry2])

    strong_hits = name_hits + alias_hits + code_hits
    medium_hits = product_hits + specific_variable_hits
    weak_hits = customer_hits + competitor_hits + industry_hits

    if not (strong_hits or (medium_hits and event_hits) or (weak_hits and event_hits)):
        return None

    score = 0
    score += 10 * len(name_hits)
    score += 8 * len(alias_hits)
    score += 8 * len(code_hits)
    score += 4 * len(product_hits)
    score += 4 * len(specific_variable_hits)
    score += 1 * (len(variable_hits) - len(specific_variable_hits))
    score += 3 * len(customer_hits)
    score += 3 * len(competitor_hits)
    score += 2 * len(industry_hits)
    score += min(10, 2 * len(event_hits))
    if item.priority == "持仓":
        score += 5
    elif item.priority == "重点主题":
        score += 3

    if strong_hits:
        match_type = "strong"
    elif medium_hits and event_hits:
        match_type = "medium"
    else:
        match_type = "weak"

    return {
        "watch_name": item.name,
        "source_type": "ultramarinus_txt_short",
        "source_url": "",
        "source_title": "",
        "source_domain": "",
        "stock_code": item.code,
        "priority": item.priority,
        "topic_id": topic.topic_id,
        "published_at": topic.published_at,
        "match_type": match_type,
        "score": score,
        "name_hits": "; ".join(name_hits + alias_hits + code_hits),
        "product_hits": "; ".join(product_hits),
        "variable_hits": "; ".join(variable_hits),
        "event_hits": "; ".join(dict.fromkeys(event_hits)),
        "customer_hits": "; ".join(customer_hits),
        "competitor_hits": "; ".join(competitor_hits),
        "industry_hits": "; ".join(industry_hits),
        "content_hash": topic.content_hash,
        "first_line": topic.first_line,
        "content": topic.content,
    }


def dedupe_hits(hits: list[dict[str, object]]) -> tuple[list[dict[str, object]], int]:
    by_key = {}
    duplicate_count = 0
    for hit in hits:
        key = (hit["watch_name"], hit["content_hash"])
        old = by_key.get(key)
        if old is None or int(hit["score"]) > int(old["score"]):
            if old is not None:
                duplicate_count += 1
            by_key[key] = hit
        else:
            duplicate_count += 1
    return list(by_key.values()), duplicate_count


def select_llm_candidates(rows: list[dict[str, object]], per_item_limit: int = 12) -> list[dict[str, object]]:
    selected_by_item = defaultdict(list)
    for row in rows:
        score = int(row["score"])
        match_type = row["match_type"]
        keep = False
        if match_type == "strong":
            keep = True
        elif match_type == "medium" and score >= 12:
            keep = True
        elif match_type == "weak" and score >= 22:
            # Very high weak hits are usually industry-chain events involving
            # multiple customer/competitor terms. Keep a small number for review.
            keep = True
        if keep:
            selected_by_item[row["watch_name"]].append(row)

    selected = []
    for item_rows in selected_by_item.values():
        item_rows.sort(key=lambda r: (int(r["score"]), str(r["published_at"])), reverse=True)
        selected.extend(item_rows[:per_item_limit])
    selected.sort(key=lambda r: (r["watch_name"], -int(r["score"]), str(r["published_at"])))
    return selected


def write_csv(path: Path, rows: list[dict[str, object]], include_content: bool) -> None:
    fields = [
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
    ]
    if include_content:
        fields.append("content")
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({field: row.get(field, "") for field in fields})


def write_markdown(
    path: Path,
    source_file: Path,
    header: dict[str, str],
    topics: list[Topic],
    rows: list[dict[str, object]],
    duplicate_count: int,
    title: str = "DER dry-run recall report",
) -> None:
    grouped = defaultdict(list)
    for row in rows:
        grouped[row["watch_name"]].append(row)

    lines = [
        f"# {title}",
        "",
        f"- generated_at: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"- source_file: {source_file}",
        f"- exported_at: {header.get('导出时间', '')}",
        f"- date_range: {header.get('时间范围', '')}",
        f"- parsed_topics: {len(topics)}",
        f"- recalled_rows_after_dedupe: {len(rows)}",
        f"- duplicate_rows_removed: {duplicate_count}",
        "",
        "## Summary",
        "",
    ]
    counts = Counter(row["watch_name"] for row in rows)
    for name, count in counts.most_common():
        strong = sum(1 for row in grouped[name] if row["match_type"] == "strong")
        medium = sum(1 for row in grouped[name] if row["match_type"] == "medium")
        weak = sum(1 for row in grouped[name] if row["match_type"] == "weak")
        lines.append(f"- {name}: {count} hits (strong {strong}, medium {medium}, weak {weak})")

    lines.extend(["", "## Top Hits", ""])
    for name in sorted(grouped):
        lines.append(f"### {name}")
        top = sorted(grouped[name], key=lambda r: (int(r["score"]), str(r["published_at"])), reverse=True)[:8]
        for row in top:
            snippet = str(row["content"]).replace("\n", " ")
            if len(snippet) > 360:
                snippet = snippet[:360] + "..."
            reasons = []
            for field, label in [
                ("name_hits", "name"),
                ("product_hits", "product"),
                ("variable_hits", "variable"),
                ("event_hits", "event"),
                ("customer_hits", "customer"),
                ("competitor_hits", "competitor"),
            ]:
                if row.get(field):
                    reasons.append(f"{label}: {row[field]}")
            lines.append("")
            lines.append(f"- topic {row['topic_id']} | {row['published_at']} | {row['match_type']} | score {row['score']}")
            lines.append(f"  - first_line: {row['first_line']}")
            lines.append(f"  - reasons: {' | '.join(reasons)}")
            lines.append(f"  - snippet: {snippet}")
        lines.append("")

    path.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    txt_file = latest_txt_file(TXT_SHORT_ROOT)
    header, topics = parse_topics(txt_file)
    items = [item for item in load_watchlist(WATCHLIST) if item.enabled]

    raw_hits = []
    for item in items:
        for topic in topics:
            hit = score_hit(item, topic)
            if hit:
                raw_hits.append(hit)

    deduped, duplicate_count = dedupe_hits(raw_hits)
    deduped.sort(key=lambda r: (r["watch_name"], -int(r["score"]), str(r["published_at"])), reverse=False)

    write_csv(OUT_DIR / "recall_hits.csv", deduped, include_content=False)
    write_csv(OUT_DIR / "recall_hits_with_content.csv", deduped, include_content=True)
    write_markdown(OUT_DIR / "recall_report.md", txt_file, header, topics, deduped, duplicate_count)

    llm_candidates = select_llm_candidates(deduped)
    write_csv(OUT_DIR / "llm_candidates.csv", llm_candidates, include_content=False)
    write_csv(OUT_DIR / "llm_candidates_with_content.csv", llm_candidates, include_content=True)
    write_markdown(
        OUT_DIR / "llm_candidates_report.md",
        txt_file,
        header,
        topics,
        llm_candidates,
        0,
        title="DER dry-run LLM candidate shortlist",
    )

    print(f"source_file={txt_file}")
    print(f"parsed_topics={len(topics)}")
    print(f"watch_items={len(items)}")
    print(f"raw_hits={len(raw_hits)}")
    print(f"deduped_hits={len(deduped)}")
    print(f"llm_candidates={len(llm_candidates)}")
    print(f"duplicate_rows_removed={duplicate_count}")
    print(f"report={OUT_DIR / 'recall_report.md'}")
    print(f"candidate_report={OUT_DIR / 'llm_candidates_report.md'}")
    print(f"csv={OUT_DIR / 'recall_hits.csv'}")
    print(f"candidate_csv={OUT_DIR / 'llm_candidates.csv'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
