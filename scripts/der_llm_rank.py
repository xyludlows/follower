import argparse
import csv
import json
import os
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from openpyxl import load_workbook


ROOT = Path(__file__).resolve().parents[1]
WATCHLIST = ROOT / "watchlist_ultramarinus_seed.xlsx"
COMBINED_CANDIDATES = ROOT / "outputs" / "combined" / "llm_candidates_with_content.csv"
DRY_RUN_CANDIDATES = ROOT / "outputs" / "dry_run" / "llm_candidates_with_content.csv"
CANDIDATES = COMBINED_CANDIDATES if COMBINED_CANDIDATES.exists() else DRY_RUN_CANDIDATES
OUT_DIR = ROOT / "outputs" / "llm_rank"
DEFAULT_MODEL = os.environ.get("DER_LLM_MODEL", "gpt-4.1-mini")
MEMORY_DIR = Path(
    os.environ.get("DER_MEMORY_DIR")
    or r"D:\obsidian\researchbase\Ob-researchbase\09_watchlist"
)


SYSTEM_PROMPT = """你是面向二级市场投研的 Daily Edge Radar 精排器。
你的任务不是写新闻摘要，而是判断“新信息是否相对该标的的基石认知构成边际变化”。

判断原则：
1. 只输出高置信 P0/P1；如果只是行业泛泛信息、普通复述、没有新增差异、无法传导到标的，必须 FILTER。
2. P0：当天必须看，可能影响盈利预期、估值逻辑、供需格局、政策约束、订单/价格/产能，或直接挑战/强化核心投资假设。
3. P1：值得跟进，但证据强度、影响幅度或传导链条仍需验证。
4. 必须显式说明：此前认知是什么、新信息是什么、差异是什么。
5. 如果原文没有直接提及公司，但通过产品/客户/竞品/产业变量传导，也可以给 P1；但必须说明传导链条，否则 FILTER。
6. 不要被“强烈推荐”“目标市值”等情绪性语言影响，优先看事实、数据、订单、价格、政策、产能和客户变化。

只返回一个 JSON 对象，不要返回 Markdown。

记忆上下文说明：
- baseline_view 来自动态更新的记忆卡片，比 watchlist 静态字段更能反映当前认知。
- memory_recent_events 是最近几条关键事件，用于帮助你判断"边际变化"。
- 请优先以 memory_recent_events 和 baseline_view 为锚点，判断新信息是否构成真正的边际变化，而不是孤立地看待每条信息。"""


JSON_INSTRUCTIONS = {
    "priority": "P0 | P1 | FILTER",
    "direction": "positive | negative | neutral | mixed | verify",
    "relevance": "high | medium | low",
    "marginality": "high | medium | low | none",
    "evidence_strength": "strong | medium | weak",
    "previous_view": "基于基石认知提炼的此前认知，一句话",
    "new_info": "原文中真正新增或被强调的信息，一句话",
    "delta": "新信息相对此前认知的差异，一句话；若无差异说明无差异",
    "impact_variables": ["受影响的核心变量"],
    "transmission_chain": "若非直接公司信息，说明传导链条；直接信息也可简述",
    "why_relevant": "为什么和该标的相关",
    "suggested_action": "建议动作，例如纳入P0复核/跟踪公告/查价格/过滤",
    "filter_reason": "若 priority=FILTER，写过滤原因；否则为空字符串",
    "confidence": 0.0,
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


def load_watchlist(path: Path) -> dict[str, dict[str, Any]]:
    wb = load_workbook(path, read_only=True, data_only=True)
    ws = wb["companies"]
    headers = [cell.value for cell in ws[1]]
    items = {}
    for values in ws.iter_rows(min_row=2, values_only=True):
        row = dict(zip(headers, values))
        name = str(row.get("公司简称") or "").strip()
        if name:
            items[name] = row
    return items


def read_candidates(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def read_memory_context(name: str) -> dict[str, str]:
    path = MEMORY_DIR / f"{name}.md"
    if not path.exists():
        return {"baseline": "", "recent_events": ""}
    text = path.read_text(encoding="utf-8", errors="ignore")
    baseline_match = re.search(
        r"##\s*当前基石认知[（(].*?[）)]?\s*\n(.*?)(?=\n##|\Z)",
        text,
        re.DOTALL,
    )
    baseline = baseline_match.group(1).strip() if baseline_match else ""
    events = []
    in_timeline = False
    for line in text.splitlines():
        if "关键事件时间线" in line:
            in_timeline = True
            continue
        if in_timeline and line.startswith("##"):
            break
        if in_timeline and line.strip().startswith("-"):
            events.append(line.strip())
            if len(events) >= 3:
                break
    return {"baseline": baseline, "recent_events": "\n".join(events)}


def trim_content(text: str, limit: int = 1800) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= limit:
        return text
    return text[:limit] + "..."


def build_user_payload(candidate: dict[str, str], watch: dict[str, Any]) -> dict[str, Any]:
    memory = read_memory_context(candidate.get("watch_name", ""))
    baseline = memory["baseline"] or (watch.get("基石认知") or "")
    return {
        "task": "判断候选信息是否构成该 watch item 的 P0/P1 边际变化",
        "json_schema": JSON_INSTRUCTIONS,
        "watch_item": {
            "name": candidate.get("watch_name", ""),
            "stock_code": candidate.get("stock_code", ""),
            "priority": candidate.get("priority", ""),
            "industry": f"{watch.get('一级行业') or ''}/{watch.get('二级行业') or ''}".strip("/"),
            "core_variables": watch.get("核心变量") or "",
            "event_keywords": watch.get("事件关键词") or "",
            "product_keywords": watch.get("产品关键词") or "",
            "customer_keywords": watch.get("客户关键词") or "",
            "competitors": watch.get("竞争对手") or "",
            "semantic_focus": watch.get("语义关注点") or "",
            "baseline_view": baseline,
            "memory_recent_events": memory["recent_events"],
        },
        "recall_signal": {
            "source_type": candidate.get("source_type", ""),
            "source_url": candidate.get("source_url", ""),
            "source_title": candidate.get("source_title", ""),
            "source_domain": candidate.get("source_domain", ""),
            "search_query": candidate.get("search_query", ""),
            "topic_id": candidate.get("topic_id", ""),
            "published_at": candidate.get("published_at", ""),
            "match_type": candidate.get("match_type", ""),
            "recall_score": candidate.get("score", ""),
            "name_hits": candidate.get("name_hits", ""),
            "product_hits": candidate.get("product_hits", ""),
            "variable_hits": candidate.get("variable_hits", ""),
            "event_hits": candidate.get("event_hits", ""),
            "customer_hits": candidate.get("customer_hits", ""),
            "competitor_hits": candidate.get("competitor_hits", ""),
            "first_line": candidate.get("first_line", ""),
        },
        "source_text": trim_content(candidate.get("content", "")),
    }


def jsonl_record(idx: int, candidate: dict[str, str], watch: dict[str, Any]) -> dict[str, Any]:
    payload = build_user_payload(candidate, watch)
    model_key = re.sub(r"[^A-Za-z0-9_.-]+", "_", DEFAULT_MODEL)
    return {
        "id": (
            f"{model_key}_{idx:04d}_{candidate.get('watch_name')}_"
            f"{candidate.get('source_type') or 'unknown'}_"
            f"{candidate.get('topic_id')}_{candidate.get('content_hash')}"
        ),
        "model": DEFAULT_MODEL,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ],
        "metadata": {
            "watch_name": candidate.get("watch_name", ""),
            "source_type": candidate.get("source_type", ""),
            "source_url": candidate.get("source_url", ""),
            "source_title": candidate.get("source_title", ""),
            "source_domain": candidate.get("source_domain", ""),
            "topic_id": candidate.get("topic_id", ""),
            "published_at": candidate.get("published_at", ""),
            "content_hash": candidate.get("content_hash", ""),
        },
    }


def write_prompt_jsonl(records: list[dict[str, Any]], path: Path) -> None:
    with path.open("w", encoding="utf-8") as f:
        for record in records:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")


def read_existing_results(path: Path, valid_ids: set[str] | None = None) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    results_by_id: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    skipped = 0
    with path.open("r", encoding="utf-8") as f:
        for line_no, line in enumerate(f, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                skipped += 1
                print(f"skip_malformed_result_line={line_no}")
                continue
            item_id = str(item.get("id") or "")
            if not item_id:
                skipped += 1
                print(f"skip_result_without_id_line={line_no}")
                continue
            if valid_ids is not None and item_id not in valid_ids:
                skipped += 1
                continue
            if item_id not in results_by_id:
                order.append(item_id)
            results_by_id[item_id] = item
    results = [results_by_id[item_id] for item_id in order]
    if skipped or len(results) != sum(1 for _ in path.open("r", encoding="utf-8")):
        with path.open("w", encoding="utf-8") as f:
            for item in results:
                f.write(json.dumps(item, ensure_ascii=False) + "\n")
    return results


def parse_json_response(text: str) -> dict[str, Any]:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    return json.loads(text)


def resolve_llm_config(model: str) -> dict[str, str | None]:
    base_url = os.environ.get("DER_LLM_BASE_URL") or os.environ.get("OPENAI_BASE_URL")
    provider = "openai-compatible"

    if not base_url:
        if os.environ.get("OPENROUTER_API_KEY") or "/" in model:
            base_url = "https://openrouter.ai/api/v1"
            provider = "openrouter"
        elif os.environ.get("DEEPSEEK_API_KEY") or model.startswith("deepseek"):
            base_url = "https://api.deepseek.com"
            provider = "deepseek"
        elif os.environ.get("MOONSHOT_API_KEY") or os.environ.get("KIMI_API_KEY") or model.startswith("kimi"):
            base_url = "https://api.moonshot.cn/v1"
            provider = "moonshot"
        elif os.environ.get("OPENAI_API_KEY"):
            provider = "openai"

    provider_key_order = {
        "openrouter": ["OPENROUTER_API_KEY", "DER_LLM_API_KEY", "OPENAI_API_KEY"],
        "deepseek": ["DEEPSEEK_API_KEY", "DER_LLM_API_KEY", "OPENAI_API_KEY"],
        "moonshot": ["MOONSHOT_API_KEY", "KIMI_API_KEY", "DER_LLM_API_KEY", "OPENAI_API_KEY"],
        "openai": ["OPENAI_API_KEY", "DER_LLM_API_KEY"],
    }
    api_key = None
    for key_name in provider_key_order.get(provider, ["DER_LLM_API_KEY", "OPENAI_API_KEY"]):
        if os.environ.get(key_name):
            api_key = os.environ[key_name]
            break

    return {"api_key": api_key, "base_url": base_url, "provider": provider}


def wants_json_mode(model: str, base_url: str | None) -> bool:
    if os.environ.get("DER_LLM_JSON_MODE"):
        return os.environ["DER_LLM_JSON_MODE"].strip().lower() in {"1", "true", "yes", "on"}
    if base_url and any(host in base_url for host in ["openrouter.ai", "deepseek.com", "moonshot.cn"]):
        return False
    if model.startswith(("deepseek", "kimi")) or "/" in model:
        return False
    return True


def resolve_temperature(model: str) -> float:
    if os.environ.get("DER_LLM_TEMPERATURE"):
        return float(os.environ["DER_LLM_TEMPERATURE"])
    return 0.2


def call_openai(records: list[dict[str, Any]], out_jsonl: Path, sleep_seconds: float = 0.2) -> list[dict[str, Any]]:
    from openai import OpenAI

    config = resolve_llm_config(records[0]["model"] if records else DEFAULT_MODEL)
    client_kwargs = {"api_key": config["api_key"]}
    if config["base_url"]:
        client_kwargs["base_url"] = config["base_url"]
    client = OpenAI(**client_kwargs)
    model = records[0]["model"] if records else DEFAULT_MODEL
    use_json_mode = wants_json_mode(model, config["base_url"])
    temperature = resolve_temperature(model)
    current_ids = {record["id"] for record in records}
    results = read_existing_results(out_jsonl, current_ids)
    completed_ids = {item.get("id") for item in results}
    pending_records = [record for record in records if record["id"] not in completed_ids]
    print(f"completed={len(completed_ids)}")
    print(f"pending={len(pending_records)}")

    with out_jsonl.open("a", encoding="utf-8") as f:
        for record in pending_records:
            request = {
                "model": record["model"],
                "messages": record["messages"],
                "temperature": temperature,
            }
            if use_json_mode:
                request["response_format"] = {"type": "json_object"}
            response = client.chat.completions.create(**request)
            content = response.choices[0].message.content or "{}"
            parsed = parse_json_response(content)
            item = {
                "id": record["id"],
                "metadata": record["metadata"],
                "result": parsed,
                "raw": content,
            }
            results.append(item)
            f.write(json.dumps(item, ensure_ascii=False) + "\n")
            f.flush()
            time.sleep(sleep_seconds)
    return results


def flatten_results(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = []
    for item in results:
        result = item.get("result", {})
        metadata = item.get("metadata", {})
        rows.append(
            {
                "watch_name": metadata.get("watch_name", ""),
                "source_type": metadata.get("source_type", ""),
                "source_url": metadata.get("source_url", ""),
                "source_title": metadata.get("source_title", ""),
                "source_domain": metadata.get("source_domain", ""),
                "topic_id": metadata.get("topic_id", ""),
                "published_at": metadata.get("published_at", ""),
                "priority": result.get("priority", ""),
                "direction": result.get("direction", ""),
                "relevance": result.get("relevance", ""),
                "marginality": result.get("marginality", ""),
                "evidence_strength": result.get("evidence_strength", ""),
                "confidence": result.get("confidence", ""),
                "previous_view": result.get("previous_view", ""),
                "new_info": result.get("new_info", ""),
                "delta": result.get("delta", ""),
                "impact_variables": "; ".join(result.get("impact_variables", []) or []),
                "transmission_chain": result.get("transmission_chain", ""),
                "why_relevant": result.get("why_relevant", ""),
                "suggested_action": result.get("suggested_action", ""),
                "filter_reason": result.get("filter_reason", ""),
            }
        )
    return rows


def write_results_csv(rows: list[dict[str, Any]], path: Path) -> None:
    fields = [
        "watch_name",
        "source_type",
        "source_url",
        "source_title",
        "source_domain",
        "topic_id",
        "published_at",
        "priority",
        "direction",
        "relevance",
        "marginality",
        "evidence_strength",
        "confidence",
        "previous_view",
        "new_info",
        "delta",
        "impact_variables",
        "transmission_chain",
        "why_relevant",
        "suggested_action",
        "filter_reason",
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def write_markdown(rows: list[dict[str, Any]], path: Path) -> None:
    priority_order = {"P0": 0, "P1": 1, "FILTER": 2}
    rows = sorted(rows, key=lambda r: (priority_order.get(str(r.get("priority")), 9), r.get("watch_name", "")))
    lines = [
        "# DER LLM rank report",
        "",
        f"- generated_at: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"- rows: {len(rows)}",
        "",
    ]
    for priority in ["P0", "P1", "FILTER"]:
        section = [row for row in rows if row.get("priority") == priority]
        lines.extend([f"## {priority}", ""])
        if not section:
            lines.append("- none")
            lines.append("")
            continue
        for row in section:
            lines.append(f"### {row['watch_name']} / topic {row['topic_id']}")
            lines.append(f"- direction: {row['direction']}")
            lines.append(f"- evidence_strength: {row['evidence_strength']} / confidence: {row['confidence']}")
            lines.append(f"- previous_view: {row['previous_view']}")
            lines.append(f"- new_info: {row['new_info']}")
            lines.append(f"- delta: {row['delta']}")
            lines.append(f"- impact_variables: {row['impact_variables']}")
            lines.append(f"- action: {row['suggested_action']}")
            if priority == "FILTER":
                lines.append(f"- filter_reason: {row['filter_reason']}")
            lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    global DEFAULT_MODEL

    load_dotenv(ROOT / ".env")
    DEFAULT_MODEL = os.environ.get("DER_LLM_MODEL", DEFAULT_MODEL)

    parser = argparse.ArgumentParser()
    parser.add_argument("--run", action="store_true", help="Call OpenAI API. Without this, only prompts are generated.")
    parser.add_argument("--finalize-only", action="store_true", help="Only clean and render existing raw results; do not call API.")
    parser.add_argument("--limit", type=int, default=0, help="Optional max number of candidates.")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    args = parser.parse_args()

    DEFAULT_MODEL = args.model

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    watchlist = load_watchlist(WATCHLIST)
    candidates = read_candidates(CANDIDATES)
    if args.limit:
        candidates = candidates[: args.limit]

    records = []
    for idx, candidate in enumerate(candidates, start=1):
        watch = watchlist.get(candidate.get("watch_name", ""), {})
        records.append(jsonl_record(idx, candidate, watch))

    prompt_path = OUT_DIR / "rank_prompts.jsonl"
    write_prompt_jsonl(records, prompt_path)

    print(f"model={DEFAULT_MODEL}")
    print(f"candidates={len(records)}")
    print(f"prompts={prompt_path}")

    raw_path = OUT_DIR / "rank_results_raw.jsonl"

    if args.finalize_only:
        current_ids = {record["id"] for record in records}
        results = read_existing_results(raw_path, current_ids)
        rows = flatten_results(results)
        csv_path = OUT_DIR / "rank_results.csv"
        md_path = OUT_DIR / "rank_report.md"
        write_results_csv(rows, csv_path)
        write_markdown(rows, md_path)
        print(f"existing_results={len(results)}")
        print(f"csv={csv_path}")
        print(f"report={md_path}")
        return 0

    if not args.run:
        print("mode=offline_prompt_only")
        return 0

    llm_config = resolve_llm_config(DEFAULT_MODEL)
    print(f"provider={llm_config['provider']}")
    print(f"base_url={'set' if llm_config['base_url'] else 'default'}")

    if not llm_config["api_key"]:
        print("LLM API key is not set; generated prompts only.")
        print("Set DER_LLM_API_KEY, or one of OPENAI_API_KEY / OPENROUTER_API_KEY / DEEPSEEK_API_KEY / MOONSHOT_API_KEY / KIMI_API_KEY.")
        return 2

    results = call_openai(records, raw_path)
    rows = flatten_results(results)
    csv_path = OUT_DIR / "rank_results.csv"
    md_path = OUT_DIR / "rank_report.md"
    write_results_csv(rows, csv_path)
    write_markdown(rows, md_path)
    print(f"raw_results={raw_path}")
    print(f"csv={csv_path}")
    print(f"report={md_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
