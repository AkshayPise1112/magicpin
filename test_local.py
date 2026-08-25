#!/usr/bin/env python3
"""Local contract tests — no LLM required."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from bot import STORE, app, compose  # noqa: E402


def load_dataset():
    ds = ROOT / "dataset"
    categories = {}
    for f in (ds / "categories").glob("*.json"):
        data = json.loads(f.read_text())
        categories[data["slug"]] = data
    merchants = {m["merchant_id"]: m for m in json.loads((ds / "merchants_seed.json").read_text())["merchants"]}
    customers = {c["customer_id"]: c for c in json.loads((ds / "customers_seed.json").read_text())["customers"]}
    triggers = json.loads((ds / "triggers_seed.json").read_text())["triggers"]
    return categories, merchants, customers, triggers


def test_compose_seed_triggers():
    categories, merchants, customers, triggers = load_dataset()
    for trg in triggers:
        merchant = merchants[trg["merchant_id"]]
        category = categories[merchant["category_slug"]]
        customer = customers.get(trg["customer_id"]) if trg.get("customer_id") else None
        msg = compose(category, merchant, trg, customer)
        assert msg["body"], trg["id"]
        assert "http://" not in msg["body"].lower() and "https://" not in msg["body"].lower()
        assert msg["cta"]
        assert msg["send_as"] in ("vera", "merchant_on_behalf")
        if trg["scope"] == "customer":
            assert msg["send_as"] == "merchant_on_behalf", trg["id"]
        else:
            assert msg["send_as"] == "vera", trg["id"]
        assert msg["suppression_key"]
        assert msg["rationale"]
        print(f"  OK compose {trg['id']} ({len(msg['body'])} chars)")


def test_http_contract():
    STORE.reset()
    c = TestClient(app)
    h = c.get("/v1/healthz")
    assert h.status_code == 200 and h.json()["status"] == "ok"
    m = c.get("/v1/metadata")
    assert m.status_code == 200 and m.json()["team_name"]

    categories, merchants, customers, triggers = load_dataset()
    for slug, cat in categories.items():
        r = c.post("/v1/context", json={
            "scope": "category", "context_id": slug, "version": 1,
            "payload": cat, "delivered_at": "2026-04-26T09:45:00Z",
        })
        assert r.status_code == 200 and r.json()["accepted"] is True, slug

    # Re-posting the same version is a no-op, not a conflict (testing brief §2.1).
    r = c.post("/v1/context", json={
        "scope": "category", "context_id": "dentists", "version": 1,
        "payload": categories["dentists"], "delivered_at": "2026-04-26T09:45:00Z",
    })
    assert r.status_code == 200 and r.json()["accepted"] is True

    # A higher version replaces; going backwards is the stale-version conflict.
    r = c.post("/v1/context", json={
        "scope": "category", "context_id": "dentists", "version": 2,
        "payload": categories["dentists"], "delivered_at": "2026-04-26T09:46:00Z",
    })
    assert r.status_code == 200 and r.json()["accepted"] is True
    r = c.post("/v1/context", json={
        "scope": "category", "context_id": "dentists", "version": 1,
        "payload": categories["dentists"], "delivered_at": "2026-04-26T09:47:00Z",
    })
    assert r.status_code == 409 and r.json()["reason"] == "stale_version"
    assert r.json()["current_version"] == 2

    for mid, merch in merchants.items():
        r = c.post("/v1/context", json={
            "scope": "merchant", "context_id": mid, "version": 1,
            "payload": merch, "delivered_at": "2026-04-26T09:45:00Z",
        })
        assert r.status_code == 200, mid
    for cid, cust in customers.items():
        r = c.post("/v1/context", json={
            "scope": "customer", "context_id": cid, "version": 1,
            "payload": cust, "delivered_at": "2026-04-26T09:45:00Z",
        })
        assert r.status_code == 200, cid

    trg = next(t for t in triggers if t["id"] == "trg_001_research_digest_dentists")
    r = c.post("/v1/context", json={
        "scope": "trigger", "context_id": trg["id"], "version": 1,
        "payload": trg, "delivered_at": "2026-04-26T10:32:00Z",
    })
    assert r.status_code == 200

    tick = c.post("/v1/tick", json={
        "now": "2026-04-26T10:35:00Z",
        "available_triggers": [trg["id"]],
    })
    assert tick.status_code == 200
    actions = tick.json()["actions"]
    assert len(actions) == 1
    act = actions[0]
    for key in ("conversation_id", "merchant_id", "send_as", "trigger_id", "body", "cta", "suppression_key", "rationale", "template_name"):
        assert act.get(key), key
    assert "JIDA" in act["body"] or "fluoride" in act["body"].lower() or "digest" in act["body"].lower()
    print(f"  OK tick body: {act['body'][:120]}...")

    # second tick same trigger should suppress
    tick2 = c.post("/v1/tick", json={
        "now": "2026-04-26T10:40:00Z",
        "available_triggers": [trg["id"]],
    })
    assert tick2.json()["actions"] == []
    print("  OK suppression")

    # auto-reply hell (split conversation ids, like the simulator)
    STORE.reset()
    auto = "Thank you for contacting Dr. Meera's Dental Clinic! Our team will respond shortly."
    actions_seen = []
    for i in range(1, 5):
        r = c.post("/v1/reply", json={
            "conversation_id": f"conv_auto_{i}",
            "merchant_id": "m_001_drmeera_dentist_delhi",
            "from_role": "merchant",
            "message": auto,
            "received_at": "2026-04-26T10:42:00Z",
            "turn_number": i + 1,
        })
        assert r.status_code == 200
        actions_seen.append(r.json()["action"])
    assert "end" in actions_seen, actions_seen
    print(f"  OK auto-reply actions={actions_seen}")

    r = c.post("/v1/reply", json={
        "conversation_id": "conv_intent_1",
        "merchant_id": "m_001_drmeera_dentist_delhi",
        "from_role": "merchant",
        "message": "Ok lets do it. Whats next?",
        "received_at": "2026-04-26T10:42:00Z",
        "turn_number": 2,
    })
    data = r.json()
    assert data["action"] == "send"
    body = data["body"].lower()
    assert any(w in body for w in ("draft", "sending", "here", "confirm", "proceed", "next"))
    assert not any(w in body for w in ("would you", "do you", "can you tell", "what if", "how about"))
    print(f"  OK intent: {data['body'][:100]}")

    r = c.post("/v1/reply", json={
        "conversation_id": "conv_hostile",
        "merchant_id": "m_001_drmeera_dentist_delhi",
        "from_role": "merchant",
        "message": "Stop messaging me. This is useless spam.",
        "received_at": "2026-04-26T10:42:00Z",
        "turn_number": 2,
    })
    assert r.json()["action"] == "end"
    print("  OK explicit opt-out → end")

    # Abuse without a withdrawal request: stay on-mission, offer an exit, don't close.
    for turn, expected in ((2, "send"), (3, "end")):
        r = c.post("/v1/reply", json={
            "conversation_id": "conv_abuse",
            "merchant_id": "m_001_drmeera_dentist_delhi",
            "from_role": "merchant",
            "message": "this is useless, stop wasting my time",
            "received_at": "2026-04-26T10:44:00Z",
            "turn_number": turn,
        })
        data = r.json()
        assert data["action"] == expected, (turn, data)
        if expected == "send":
            assert "STOP" in data["body"]
    print("  OK abuse → de-escalate then exit")

    # An off-topic ask is declined and redirected, never treated as a reason to stop.
    r = c.post("/v1/reply", json={
        "conversation_id": "conv_offtopic",
        "merchant_id": "m_001_drmeera_dentist_delhi",
        "from_role": "merchant",
        "message": "can you also help me file my GST?",
        "received_at": "2026-04-26T10:46:00Z",
        "turn_number": 2,
    })
    data = r.json()
    assert data["action"] == "send" and "GST" in data["body"]
    print("  OK off-topic → decline + redirect")

    counts = c.get("/v1/healthz").json()["contexts_loaded"]
    print(f"  healthz after reset+replies: {counts}")


if __name__ == "__main__":
    print("compose seeds")
    test_compose_seed_triggers()
    print("http contract")
    test_http_contract()
    print("ALL PASSED")
