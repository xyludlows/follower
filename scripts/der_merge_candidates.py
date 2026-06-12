import argparse
import csv
from collections import defaultdict
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
ULTRA_CANDIDATES = ROOT / "outputs" / "dry_run" / "llm_candidates_with_content.csv"
EXA_CANDIDATES = ROOT / "outputs" / "exa" / "exa_candidates_with_content.csv"
OUT_DIR = ROOT / "outputs" / "combined"


FIELDS = [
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


def read_csv(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def normalize_row(row: dict[str, str], default_source_type: str) -> dict[str, str]:
    normalized = {field: row.get(field, "") for field in FIELDS}
    normalized["source_type"] = normalized["source_type"] or default_source_type
    return normalized


def row_score(row: dict[str, str]) -> int:
    try:
        return int(float(row.get("score", "") or 0))
    except ValueError:
        return 0


def dedupe(rows: list[dict[str, str]]) -> list[dict[str, str]]:
    by_key = {}
    for row in rows:
        key = (
            row.get("watch_name", ""),
            row.get("source_url", "") or row.get("content_hash", "") or row.get("topic_id", ""),
        )
        old = by_key.get(key)
        if old is None or row_score(row) > row_score(old):
            by_key[key] = row
    return list(by_key.values())


def write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)


def select_balanced(rows: list[dict[str, str]], max_total: int, per_item_limit: int) -> list[dict[str, str]]:
    source_bonus = {"exa_search": 5, "ultramarinus_txt_short": 0}
    grouped = defaultdict(list)
    for row in rows:
        grouped[row.get("watch_name", "")].append(row)

    selected = []
    for item_rows in grouped.values():
        item_rows.sort(
            key=lambda row: (
                -(row_score(row) + source_bonus.get(row.get("source_type", ""), 0)),
                row.get("source_type", ""),
                row.get("published_at", ""),
            )
        )
        selected.extend(item_rows[:per_item_limit])

    selected.sort(
        key=lambda row: (
            -(row_score(row) + source_bonus.get(row.get("source_type", ""), 0)),
            row.get("watch_name", ""),
            row.get("published_at", ""),
        )
    )
    return selected[:max_total] if max_total else selected


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--ultra", type=Path, default=ULTRA_CANDIDATES)
    parser.add_argument("--exa", type=Path, default=EXA_CANDIDATES)
    parser.add_argument("--output", type=Path, default=OUT_DIR / "llm_candidates_with_content.csv")
    parser.add_argument("--max-total", type=int, default=40)
    parser.add_argument("--per-item-limit", type=int, default=6)
    args = parser.parse_args()

    ultra = [normalize_row(row, "ultramarinus_txt_short") for row in read_csv(args.ultra)]
    exa = [normalize_row(row, "exa_search") for row in read_csv(args.exa)]
    rows = dedupe(ultra + exa)
    rows = select_balanced(rows, args.max_total, args.per_item_limit)
    write_csv(args.output, rows)
    print(f"ultra_rows={len(ultra)}")
    print(f"exa_rows={len(exa)}")
    print(f"merged_rows={len(rows)}")
    print(f"csv={args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
