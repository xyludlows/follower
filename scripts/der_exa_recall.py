import argparse
import csv
import hashlib
import json
import os
import re
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from openpyxl import load_workbook


ROOT = Path(__file__).resolve().parents[1]
WATCHLIST = ROOT / "watchlist_ultramarinus_seed.xlsx"
OUT_DIR = ROOT / "outputs" / "exa"
EXA_ENDPOINT = "https://api.exa.ai/search"
DOMAIN_CONFIG = ROOT / "domain_config.md"

# Fallback excluded domains if config file is missing
DEFAULT_EXCLUDE_DOMAINS = [
    "eastmoney.com",
    "quote.eastmoney.com",
    "finance.sina.com.cn",
    "xueqiu.com",
    "q.stock.sohu.com",
    "investing.com",
    "aastocks.com",
    "futunn.com",
    "laohu8.com",
]

EXA_CATEGORIES = ["news", "company", "blog", "research_paper"]


@dataclass
class WatchItem:
    enabled: bool
    code: str
    name: str
    aliases: list[str]
    priority: str
    industry1: str
    industry2: str
    semantic_focus: str
    product_terms: list[str]
    variables: list[str]
    event_terms: list[str]
    customer_terms: list[str]
    competitor_terms: list[str]
    baseline: str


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


def load_domain_config(path: Path) -> tuple[list[str], list[str]]:
    included: list[str] = []
    excluded: list[str] = []
    current = excluded
    if not path.exists():
        return included, DEFAULT_EXCLUDE_DOMAINS
    section_map = {
        "included domains": included,
        "excluded domains": excluded,
    }
    for raw_line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            if line.lower().startswith("# included"):
                current = included
            elif line.lower().startswith("# excluded"):
                current = excluded
            continue
        current.append(line)
    return included, excluded


def split_terms(value: object) -> list[str]:
    if value is None:
        return []
    terms = []
    seen = set()
    for part in re.split(r"[;,，；、\n]+", str(value)):
        term = part.strip()
        if len(term) < 2:
            continue
        key = term.lower()
        if key not in seen:
            seen.add(key)
            terms.append(term)
    return terms


def load_watchlist(path: Path) -> list[WatchItem]:
    wb = load_workbook(path, read_only=True, data_only=True)
    ws = wb["companies"]
    headers = [cell.value for cell in ws[1]]
    items = []
    for values in ws.iter_rows(min_row=2, values_only=True):
        data = dict(zip(headers, values))
        if not data.get("公司简称"):
            continue
        enabled = str(data.get("是否启用", "1")).strip() not in {"0", "False", "false", ""}
        items.append(
            WatchItem(
                enabled=enabled,
                code=str(data.get("股票代码") or "").strip(),
                name=str(data.get("公司简称") or "").strip(),
                aliases=split_terms(data.get("别名")),
                priority=str(data.get("优先级") or "").strip(),
                industry1=str(data.get("一级行业") or "").strip(),
                industry2=str(data.get("二级行业") or "").strip(),
                semantic_focus=str(data.get("语义关注点") or "").strip(),
                product_terms=split_terms(data.get("产品关键词")),
                variables=split_terms(data.get("核心变量")),
                event_terms=split_terms(data.get("事件关键词")),
                customer_terms=split_terms(data.get("客户关键词")),
                competitor_terms=split_terms(data.get("竞争对手")),
                baseline=str(data.get("基石认知") or "").strip(),
            )
        )
    return items


def content_hash(text: str) -> str:
    normalized = re.sub(r"\s+", "", text).lower()
    return hashlib.sha1(normalized.encode("utf-8")).hexdigest()[:16]


def domain_from_url(url: str) -> str:
    try:
        return urllib.parse.urlparse(url).netloc.lower()
    except ValueError:
        return ""


def iso_utc(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def is_english_alias(term: str) -> bool:
    if not term or len(term) < 4:
        return False
    if not term.isascii():
        return False
    # Reject if contains CJK characters
    if re.search(r"[一-鿿　-〿]", term):
        return False
    return True


def pick_english_alias(aliases: list[str]) -> str | None:
    candidates = [a for a in aliases if is_english_alias(a)]
    if not candidates:
        return None
    # Prefer longer aliases (e.g., "Montage Technology" over "Montage")
    return max(candidates, key=len)


def build_query(item: WatchItem, start: datetime, end: datetime) -> str:
    if item.semantic_focus:
        focus = item.semantic_focus
    else:
        parts = item.product_terms[:4] + item.variables[:4] + item.event_terms[:3] + item.customer_terms[:3]
        focus = "、".join(parts)
    date_hint = f"{start.strftime('%Y-%m-%d')} to {end.strftime('%Y-%m-%d')}"
    en_alias = pick_english_alias(item.aliases)
    if en_alias:
        return (
            f"Recent news and industry updates about {en_alias} from {date_hint}. "
            f"Focus on: {focus}. "
            "Exclude stock price pages, forums, and generic market commentary without new facts."
        )
    return (
        f"寻找{start.strftime('%Y-%m-%d')} 至 {end.strftime('%Y-%m-%d')}期间与{item.name}相关的新增公开新闻、公告或产业信息。"
        f"重点关注：{focus}。"
        "排除股票行情页、历史价格页、个股资料页、论坛讨论和无新增事实的普通行情页面。"
    )


def exa_search(
    query: str,
    start: datetime,
    end: datetime,
    num_results: int,
    category: str,
    include_domains: list[str],
    exclude_domains: list[str],
) -> dict[str, Any]:
    api_key = os.environ.get("EXA_API_KEY")
    if not api_key:
        raise RuntimeError("EXA_API_KEY is not set")
    payload: dict[str, Any] = {
        "query": query,
        "type": "neural",
        "numResults": num_results,
        "contents": {
            "highlights": True,
            "maxAgeHours": 24,
        },
    }
    # company category does not support date filters
    if category != "company":
        payload["startPublishedDate"] = iso_utc(start)
        payload["endPublishedDate"] = iso_utc(end)
    if category:
        payload["category"] = category
    if include_domains:
        payload["includeDomains"] = include_domains
    if exclude_domains:
        payload["excludeDomains"] = exclude_domains
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        EXA_ENDPOINT,
        data=body,
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "x-api-key": api_key,
            "User-Agent": "DER/0.1",
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.loads(response.read().decode("utf-8", errors="replace"))


def result_text(result: dict[str, Any]) -> str:
    highlights = result.get("highlights") or []
    if isinstance(highlights, list):
        highlight_text = "\n".join(str(item) for item in highlights if item)
    else:
        highlight_text = str(highlights)
    return "\n".join(
        part
        for part in [
            result.get("title") or "",
            result.get("summary") or "",
            highlight_text,
            result.get("text") or "",
            result.get("url") or "",
        ]
        if part
    )


def score_result(item: WatchItem, result: dict[str, Any]) -> int:
    text = result_text(result).lower()
    score = 8
    for term in [item.name] + item.aliases:
        if term and term.lower() in text:
            score += 8
    for terms, weight in [
        (item.product_terms, 4),
        (item.variables, 4),
        (item.event_terms, 3),
        (item.customer_terms, 3),
        (item.competitor_terms, 3),
    ]:
        for term in terms:
            if term and term.lower() in text:
                score += weight
    if item.priority == "持仓":
        score += 4
    try:
        score += int(float(result.get("score") or 0) * 5)
    except (TypeError, ValueError):
        pass
    return score


def result_to_row(item: WatchItem, result: dict[str, Any], query: str) -> dict[str, object]:
    url = result.get("url") or ""
    title = result.get("title") or ""
    published_at = result.get("publishedDate") or result.get("published_at") or ""
    content = result_text(result)
    row_hash = content_hash(item.name + url + title + content[:300])
    return {
        "watch_name": item.name,
        "source_type": "exa_search",
        "source_url": url,
        "source_title": title,
        "source_domain": domain_from_url(url),
        "stock_code": item.code,
        "priority": item.priority,
        "topic_id": f"exa_{row_hash}",
        "published_at": published_at,
        "match_type": "exa_semantic",
        "score": score_result(item, result),
        "name_hits": item.name if item.name in content else "",
        "product_hits": "",
        "variable_hits": "",
        "event_hits": "",
        "customer_hits": "",
        "competitor_hits": "",
        "industry_hits": "",
        "content_hash": content_hash(content),
        "first_line": title,
        "content": content,
        "search_query": query,
    }


def run_exa_categories(
    item: WatchItem,
    query: str,
    start: datetime,
    end: datetime,
    num_results: int,
    include_domains: list[str],
    exclude_domains: list[str],
) -> list[dict[str, Any]]:
    all_results: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=4) as executor:
        futures = {
            executor.submit(
                exa_search,
                query,
                start,
                end,
                num_results,
                cat,
                include_domains,
                exclude_domains,
            ): cat
            for cat in EXA_CATEGORIES
        }
        for future in as_completed(futures):
            category = futures[future]
            try:
                data = future.result()
                for result in data.get("results", []):
                    result["_exa_category"] = category
                    all_results.append(result)
            except Exception as exc:
                print(f"exa_category_error item={item.name} category={category} error={exc}")
    return all_results


def read_existing_rows(path: Path) -> list[dict[str, object]]:
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def dedupe_rows(rows: list[dict[str, object]]) -> list[dict[str, object]]:
    by_key = {}
    for row in rows:
        key = (row.get("watch_name"), row.get("source_url") or row.get("content_hash"))
        old = by_key.get(key)
        if old is None or int(row.get("score", 0) or 0) > int(old.get("score", 0) or 0):
            by_key[key] = row
    return list(by_key.values())


def write_csv(path: Path, rows: list[dict[str, object]]) -> None:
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
        "content",
        "search_query",
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({field: row.get(field, "") for field in fields})


def default_lookback_days() -> int:
    weekday = datetime.now().weekday()
    return 3 if weekday == 0 else 1


def main() -> int:
    load_dotenv(ROOT / ".env")
    parser = argparse.ArgumentParser()
    parser.add_argument("--max-items", type=int, default=0)
    parser.add_argument("--results-per-item", type=int, default=5)
    parser.add_argument("--lookback-days", type=int, default=0)
    parser.add_argument("--category", default="")
    parser.add_argument("--sleep", type=float, default=0.2)
    parser.add_argument("--fresh", action="store_true")
    args = parser.parse_args()

    if not os.environ.get("EXA_API_KEY"):
        print("EXA_API_KEY is not set; add it to .env before running Exa recall.")
        return 2

    lookback_days = args.lookback_days if args.lookback_days else default_lookback_days()
    include_domains, exclude_domains = load_domain_config(DOMAIN_CONFIG)

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / "exa_candidates_with_content.csv"
    rows = [] if args.fresh else read_existing_rows(out)
    completed = {str(row.get("search_query") or "") for row in rows if row.get("search_query")}
    now = datetime.now(timezone.utc)
    start = now - timedelta(days=lookback_days)
    items = [item for item in load_watchlist(WATCHLIST) if item.enabled]
    if args.max_items:
        items = items[: args.max_items]

    searches = 0
    skipped = 0
    errors = 0
    for item in items:
        query = build_query(item, start, now)
        if query in completed:
            skipped += 1
            continue
        searches += 1
        try:
            results = run_exa_categories(
                item,
                query,
                start,
                now,
                args.results_per_item,
                include_domains,
                exclude_domains,
            )
            for result in results:
                rows.append(result_to_row(item, result, query))
            completed.add(query)
            rows = dedupe_rows(rows)
            rows.sort(key=lambda row: (row.get("watch_name", ""), -int(row.get("score", 0) or 0)))
            write_csv(out, rows)
        except Exception as exc:
            errors += 1
            print(f"exa_error item={item.name} error={exc}")
        time.sleep(args.sleep)

    rows = dedupe_rows(rows)
    rows.sort(key=lambda row: (row.get("watch_name", ""), -int(row.get("score", 0) or 0)))
    write_csv(out, rows)
    print(f"items={len(items)}")
    print(f"searches={searches}")
    print(f"skipped={skipped}")
    print(f"errors={errors}")
    print(f"rows={len(rows)}")
    print(f"csv={out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
