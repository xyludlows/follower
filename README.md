# Follower / Daily Edge Radar

Daily Edge Radar (DER) reads local ultramarinus `txt_short` files, searches external web updates with Exa, ranks candidate signals with an OpenAI-compatible LLM, and renders an HTML research report.

## Setup

1. Copy `.env.example` to `.env`.
2. Fill API keys and model settings in `.env`.
3. Install dependencies:

```powershell
py -3 -m pip install -r requirements.txt
```

## Current Pipeline

```powershell
py -3 scripts\der_dry_run.py
py -3 scripts\der_exa_recall.py --fresh --results-per-item 5
py -3 scripts\der_merge_candidates.py --max-total 40 --per-item-limit 5
py -3 scripts\der_llm_rank.py --run
py -3 scripts\der_render_html.py
```

Outputs are written under `outputs/`.
