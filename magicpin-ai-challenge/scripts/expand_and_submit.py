#!/usr/bin/env python3
"""Expand the seed dataset and write submission.jsonl for the 30 canonical test pairs.

    python scripts/expand_and_submit.py            # uses LLM_PROVIDER / LLM_API_KEY if set, else templates
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from vera.composer import compose  # noqa: E402

DATA = ROOT / "dataset"
EXP = DATA / "expanded"


def main() -> None:
    if not (EXP / "test_pairs.json").exists():
        subprocess.run([sys.executable, str(DATA / "generate_dataset.py"), "--seed-dir", str(DATA), "--out", str(EXP)], check=True)
    pairs = json.loads((EXP / "test_pairs.json").read_text())["pairs"]
    out_path = ROOT / "submission.jsonl"
    with out_path.open("w", encoding="utf-8") as fh:
        for p in pairs:
            trg = json.loads((EXP / "triggers" / f"{p['trigger_id']}.json").read_text())
            mer = json.loads((EXP / "merchants" / f"{p['merchant_id']}.json").read_text())
            cat = json.loads((EXP / "categories" / f"{mer['category_slug']}.json").read_text())
            cus = json.loads((EXP / "customers" / f"{p['customer_id']}.json").read_text()) if p.get("customer_id") else None
            msg = compose(cat, mer, trg, cus)
            row = {"test_id": p["test_id"], "body": msg["body"], "cta": msg["cta"], "send_as": msg["send_as"],
                   "suppression_key": msg["suppression_key"], "rationale": msg["rationale"]}
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            print(f"{p['test_id']} [{trg['kind']}] {msg['body'][:110]}")
    print(f"\nwrote {out_path} ({len(pairs)} rows)")


if __name__ == "__main__":
    main()
