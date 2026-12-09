"""Summarize logs/llm_usage.jsonl by model and task (for cost reporting).

    python scripts/llm_usage_report.py
    python scripts/llm_usage_report.py --input-price 0.40 --output-price 1.60   # USD per 1M tokens

Prices are not hard-coded: check the provider's current pricing page and pass them in.
"""
import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.llm import usage_log_path  # noqa: E402

p = argparse.ArgumentParser()
p.add_argument('--input-price', type=float, help='USD per 1M input tokens')
p.add_argument('--output-price', type=float, help='USD per 1M output tokens')
a = p.parse_args()
path = usage_log_path()
if not path.exists():
    raise SystemExit(f'No usage log yet at {path}')
rows = defaultdict(lambda: {'requests': 0, 'failed': 0, 'input_tokens': 0, 'output_tokens': 0, 'total_tokens': 0, 'latency_ms': 0})
for line in path.read_text(encoding='utf-8').splitlines():
    e = json.loads(line)
    r = rows[(e.get('source', '?'), e.get('model', '?'), e['task'])]
    r['requests'] += 1
    r['failed'] += 0 if e.get('ok') else 1
    r['latency_ms'] += e.get('latency_ms', 0)
    for k in ('input_tokens', 'output_tokens', 'total_tokens'):
        r[k] += e.get(k, 0)
print(f'{"source":8} {"model":28} {"task":9} {"req":>4} {"fail":>4} {"in_tok":>8} {"out_tok":>8} {"avg_ms":>7}' +
      ('  est_usd' if a.input_price is not None and a.output_price is not None else ''))
for (src, model, task), r in sorted(rows.items()):
    line = (f'{src:8} {model[:28]:28} {task:9} {r["requests"]:>4} {r["failed"]:>4} {r["input_tokens"]:>8} '
            f'{r["output_tokens"]:>8} {r["latency_ms"] // max(r["requests"], 1):>7}')
    if a.input_price is not None and a.output_price is not None:
        line += f'  {(r["input_tokens"] * a.input_price + r["output_tokens"] * a.output_price) / 1e6:.5f}'
    print(line)
