"""Verbose per-message scoring against the same LLM judge, with written reasons.

Usage:
    python score_detail.py                       # every trigger the bot acts on
    python score_detail.py trg_013 trg_016       # only these

Uses judge_simulator's client + scorer so the numbers are directly comparable.
"""

from __future__ import annotations

import os
import sys

import judge_simulator as J


def main() -> int:
    wanted = tuple(sys.argv[1:])
    bot_url = os.getenv("BOT_URL", J.BOT_URL)

    llm = J.create_provider()
    dataset = J.DatasetLoader(J.Path(__file__).resolve().parent / "dataset")
    if not dataset.load():
        print("dataset load failed")
        return 1

    client = J.BotClient(bot_url)
    scorer = J.LLMScorer(llm, dataset)

    # Wipe prior state so suppression from an earlier run doesn't hide messages.
    client._request("POST", "/v1/teardown", 10, {})

    for cat_slug, cat in dataset.categories.items():
        client.push_context("category", cat_slug, 1, cat)
    for mid, merchant in dataset.merchants.items():
        client.push_context("merchant", mid, 1, merchant)
    for cid, customer in dataset.customers.items():
        client.push_context("customer", cid, 1, customer)
    for tid, trigger in dataset.triggers.items():
        client.push_context("trigger", tid, 1, trigger)

    tids = list(dataset.triggers.keys())
    actions = []
    for i in range(0, len(tids), 5):
        data, err, _ = client.tick(tids[i:i + 5])
        if err:
            print(f"tick failed: {err}")
            continue
        actions.extend(data.get("actions", []))

    totals = []
    for action in actions:
        tid = action.get("trigger_id", "")
        if wanted and not tid.startswith(wanted):
            continue
        trigger = dataset.triggers.get(tid, {})
        merchant = dataset.merchants.get(action.get("merchant_id", ""), {})
        customer = dataset.customers.get(action.get("customer_id")) if action.get("customer_id") else None
        category = dataset.categories.get(merchant.get("category_slug", ""), {})

        score = scorer.score(action, category, merchant, trigger, customer)
        totals.append((score.total, tid))

        print("=" * 78)
        print(f"{tid}  TOTAL {score.total}/50")
        print(f"body: {action.get('body','')}")
        for label, value, reason in (
            ("specificity", score.specificity, score.specificity_reason),
            ("category_fit", score.category_fit, score.category_fit_reason),
            ("merchant_fit", score.merchant_fit, score.merchant_fit_reason),
            ("decision", score.decision_quality, score.decision_quality_reason),
            ("engagement", score.engagement_compulsion, score.engagement_reason),
        ):
            print(f"  {label:13} {value:2}/10  {reason}")
        if score.penalties:
            print(f"  PENALTIES    -{score.penalties}  {'; '.join(score.penalty_reasons)}")
        print()

    if totals:
        print(f"scored {len(totals)} messages, average {sum(t for t, _ in totals) / len(totals):.1f}/50")
        for total, tid in sorted(totals):
            print(f"  {total:2}  {tid}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
