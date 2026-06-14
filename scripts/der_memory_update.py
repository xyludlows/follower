import argparse
import csv
import json
import os
import re
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

from ultra_db import query_all_watchlist_items


ROOT = Path(__file__).resolve().parents[1]
WATCHLIST = ROOT / "watchlist_ultramarinus_seed.xlsx"
EXA_CANDIDATES = ROOT / "outputs" / "exa" / "exa_candidates_with_content.csv"
MEMORY_DIR = Path(
    os.environ.get("DER_MEMORY_DIR")
    or r"D:\obsidian\researchbase\Ob-researchbase\09_watchlist"
)
DEFAULT_MODEL = os.environ.get("DER_LLM_MODEL", "gpt-4.1-mini")


SYSTEM_PROMPT = """你是面向二级市场投研的记忆管理员。
你的任务是基于今日新获取的信息，更新公司记忆卡片。

规则：
1. 保持原有结构不变（当前基石认知、关键事件时间线、待验证假设、关注点演进）。
2. 关键事件时间线：在顶部追加今日新事件，保留历史事件（最多保留最近 20 条）。
3. 当前基石认知：如果新信息与现有认知一致，微调强化；如果矛盾，在认知中标注矛盾点并说明；如果没有变化，保持原样。
4. 待验证假设：已验证的保留但标记 [已验证]，新发现的未验证假设追加到列表底部。
5. 关注点演进：如果有新的关注方向，追加一行 {date}: {focus update}。
6. 不要输出 Markdown 代码块标记（```），只输出纯 markdown 正文。
7. 使用中文输出。
"""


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


def load_watchlist(path: Path) -> list[dict[str, Any]]:
    wb = load_workbook(path, read_only=True, data_only=True)
    ws = wb["companies"]
    headers = [cell.value for cell in ws[1]]
    items = []
    for values in ws.iter_rows(min_row=2, values_only=True):
        row = dict(zip(headers, values))
        name = str(row.get("公司简称") or "").strip()
        if not name:
            continue
        enabled = str(row.get("是否启用", "1")).strip() not in {"0", "False", "false", ""}
        if not enabled:
            continue
        aliases = []
        raw_aliases = str(row.get("别名") or "")
        for part in re.split(r"[;,，；、\n]+", raw_aliases):
            term = part.strip()
            if len(term) >= 2:
                aliases.append(term)
        items.append(
            {
                "name": name,
                "code": str(row.get("股票代码") or "").strip(),
                "aliases": aliases,
                "priority": str(row.get("优先级") or "").strip(),
                "baseline": str(row.get("基石认知") or "").strip(),
                "semantic_focus": str(row.get("语义关注点") or "").strip(),
                "product_terms": str(row.get("产品关键词") or "").strip(),
                "variables": str(row.get("核心变量") or "").strip(),
                "event_terms": str(row.get("事件关键词") or "").strip(),
                "customer_terms": str(row.get("客户关键词") or "").strip(),
            }
        )
    return items


def read_exa_results(path: Path) -> dict[str, list[dict[str, str]]]:
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    grouped: dict[str, list[dict[str, str]]] = {}
    for row in rows:
        name = row.get("watch_name", "").strip()
        if name:
            grouped.setdefault(name, []).append(row)
    return grouped


def read_memory_card(name: str) -> str:
    path = MEMORY_DIR / f"{name}.md"
    if path.exists():
        return path.read_text(encoding="utf-8", errors="ignore")
    return ""


def init_memory_card(name: str, baseline: str) -> str:
    today = datetime.now().strftime("%Y-%m-%d")
    return (
        f"# {name} 记忆卡片\n\n"
        f"## 当前基石认知（{today}）\n"
        f"{baseline}\n\n"
        "## 关键事件时间线\n\n"
        "## 待验证假设\n\n"
        "## 关注点演进\n"
    )


def build_update_prompt(
    existing_card: str,
    ultra_snippets: list[dict[str, Any]],
    exa_snippets: list[dict[str, str]],
) -> str:
    ultra_text = "\n\n".join(
        f"[{s.get('published_date')} | {s.get('source_type')}] {s.get('title')}\n{s.get('content')[:600]}"
        for s in ultra_snippets[:6]
    )
    exa_text = "\n\n".join(
        f"[{s.get('published_at')} | Exa] {s.get('source_title')}\n{s.get('content')[:600]}"
        for s in exa_snippets[:6]
    )
    return (
        "请基于以下信息更新公司记忆卡片。\n\n"
        "## 现有记忆卡片\n\n"
        f"{existing_card}\n\n"
        "## 今日 ultramarinus 片段\n\n"
        f"{ultra_text}\n\n"
        "## 今日 Exa 搜索结果\n\n"
        f"{exa_text}\n\n"
        "请输出完整更新后的记忆卡片 markdown 内容。"
    )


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


def call_llm(prompt: str, model: str) -> str:
    from openai import OpenAI

    config = resolve_llm_config(model)
    client_kwargs = {"api_key": config["api_key"]}
    if config["base_url"]:
        client_kwargs["base_url"] = config["base_url"]
    client = OpenAI(**client_kwargs)

    response = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ],
        temperature=0.3,
    )
    content = response.choices[0].message.content or ""
    # Strip markdown code fences if present
    content = content.strip()
    if content.startswith("```"):
        content = re.sub(r"^```(?:markdown)?\s*", "", content)
        content = re.sub(r"\s*```$", "", content)
    return content.strip()


def default_lookback_days() -> int:
    weekday = datetime.now().weekday()
    return 3 if weekday == 0 else 1


def main() -> int:
    load_dotenv(ROOT / ".env")
    # Re-resolve DEFAULT_MODEL after loading .env
    global DEFAULT_MODEL
    DEFAULT_MODEL = os.environ.get("DER_LLM_MODEL", DEFAULT_MODEL)
    parser = argparse.ArgumentParser()
    parser.add_argument("--lookback-days", type=int, default=0)
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--dry-run", action="store_true", help="Do not write memory cards, only print triggers.")
    parser.add_argument("--skip-ultra", action="store_true", help="Skip querying ultramarinus cloud DB; only use Exa results for triggers.")
    parser.add_argument("--sleep", type=float, default=0.2)
    args = parser.parse_args()

    lookback_days = args.lookback_days if args.lookback_days else default_lookback_days()
    MEMORY_DIR.mkdir(parents=True, exist_ok=True)

    items = load_watchlist(WATCHLIST)
    if not items:
        print("watchlist_empty")
        return 1

    # Determine date range
    end = date.today()
    start = end - timedelta(days=lookback_days)

    # Query cloud DB for all items
    if args.skip_ultra:
        print("skip_ultra=True")
        ultra_results = {}
        ultra_triggered = set()
    else:
        print(f"querying_ultra_db items={len(items)} start={start} end={end}")
        try:
            ultra_results = query_all_watchlist_items(
                items,
                start_date=start,
                end_date=end,
                limit_per_item=80,
            )
            ultra_triggered = set(ultra_results.keys())
        except Exception as exc:
            print(f"ultra_db_error={exc}")
            print("falling_back_to_exa_only")
            ultra_results = {}
            ultra_triggered = set()
        print(f"ultra_triggered={len(ultra_triggered)}")

    # Read Exa results
    exa_results = read_exa_results(EXA_CANDIDATES)
    exa_triggered = set(exa_results.keys())
    print(f"exa_triggered={len(exa_triggered)}")

    trigger_names = sorted(ultra_triggered | exa_triggered)
    print(f"total_triggers={len(trigger_names)}")

    if args.dry_run:
        for name in trigger_names:
            print(f"trigger={name}")
        return 0

    updated = 0
    errors = 0
    for name in trigger_names:
        item = next((i for i in items if i["name"] == name), None)
        if item is None:
            continue

        existing = read_memory_card(name)
        if not existing:
            existing = init_memory_card(name, item.get("baseline", ""))
            print(f"init_memory_card={name}")

        ultra_snippets = ultra_results.get(name, [])
        exa_snippets = exa_results.get(name, [])

        if not ultra_snippets and not exa_snippets:
            continue

        prompt = build_update_prompt(existing, ultra_snippets, exa_snippets)
        try:
            updated_card = call_llm(prompt, args.model)
            out_path = MEMORY_DIR / f"{name}.md"
            out_path.write_text(updated_card, encoding="utf-8")
            updated += 1
            print(f"updated={name} ultra={len(ultra_snippets)} exa={len(exa_snippets)}")
        except Exception as exc:
            errors += 1
            print(f"error={name} {exc}")
        time.sleep(args.sleep)

    print(f"done updated={updated} errors={errors}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
