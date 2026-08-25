#!/usr/bin/env python3
"""Generate submission.jsonl for the 30 canonical (merchant, trigger) test pairs.

The pairs come from `test_pairs.json`, written by `dataset/generate_dataset.py`. That
expander is seeded, so the set produced here is the same one the judge scores against —
which matters because the judge compares submissions line-for-line by `test_id`.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from bot import compose  # noqa: E402

COMPOSE_AT = "2026-04-26T10:35:00Z"


def load_json(path: Path):
    return json.loads(path.read_text())


def expanded_dataset(ds: Path) -> Path:
    """Path to the expanded dataset, running the seeded expander if it isn't there."""
    out = ds / "expanded"
    if not (out / "test_pairs.json").exists():
        subprocess.run(
            [sys.executable, "generate_dataset.py", "--out", str(out)],
            cwd=ds,
            check=True,
            capture_output=True,
        )
    return out


def main() -> None:
    ds = expanded_dataset(ROOT / "dataset")

    categories = {d["slug"]: d for d in (load_json(f) for f in (ds / "categories").glob("*.json"))}
    merchants = {d["merchant_id"]: d for d in (load_json(f) for f in (ds / "merchants").glob("*.json"))}
    customers = {d["customer_id"]: d for d in (load_json(f) for f in (ds / "customers").glob("*.json"))}
    triggers = {d["id"]: d for d in (load_json(f) for f in (ds / "triggers").glob("*.json"))}
    pairs = load_json(ds / "test_pairs.json")["pairs"]

    rows = []
    for pair in pairs:
        merchant = merchants[pair["merchant_id"]]
        trigger = triggers[pair["trigger_id"]]
        category = categories[merchant["category_slug"]]
        customer = customers.get(pair["customer_id"]) if pair.get("customer_id") else None
        msg = compose(category, merchant, trigger, customer, now=COMPOSE_AT)
        rows.append({
            "test_id": pair["test_id"],
            "trigger_id": pair["trigger_id"],
            "merchant_id": pair["merchant_id"],
            "customer_id": pair.get("customer_id"),
            "body": msg["body"],
            "cta": msg["cta"],
            "send_as": msg["send_as"],
            "suppression_key": msg["suppression_key"],
            "rationale": msg["rationale"],
        })

    out = ROOT / "submission.jsonl"
    with out.open("w") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    dupes = len(rows) - len({r["body"] for r in rows})
    print(f"Wrote {len(rows)} lines to {out} ({dupes} duplicate bodies)")


if __name__ == "__main__":
    main()
