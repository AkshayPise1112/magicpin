"""Seed-dataset playground helpers for the WhatsApp scenario UI."""

from __future__ import annotations

import copy
import json
import time
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

KIND_LABELS = {
    "research_digest": "Research digest",
    "regulation_change": "Compliance / regulation",
    "recall_due": "Patient recall",
    "perf_dip": "Performance dip",
    "perf_spike": "Performance spike",
    "seasonal_perf_dip": "Seasonal acquisition dip",
    "renewal_due": "Subscription renewal",
    "festival_upcoming": "Festival campaign",
    "curious_ask_due": "Curious ask",
    "ipl_match_today": "IPL match day",
    "review_theme_emerged": "Review theme",
    "milestone_reached": "Milestone",
    "supply_alert": "Supply / recall alert",
    "chronic_refill_due": "Chronic refill",
    "customer_lapsed_hard": "Lapsed customer winback",
    "customer_lapsed_soft": "Soft lapse winback",
    "wedding_package_followup": "Bridal follow-up",
    "trial_followup": "Trial follow-up",
    "appointment_tomorrow": "Appointment reminder",
    "cde_opportunity": "CDE / webinar",
    "competitor_opened": "Competitor opened nearby",
    "gbp_unverified": "GBP unverified",
    "dormant_with_vera": "Dormant merchant",
    "winback_eligible": "Merchant winback",
    "active_planning_intent": "Planning / drafting",
    "category_seasonal": "Seasonal demand shift",
}

CATEGORY_LABELS = {
    "dentists": "Dentists",
    "salons": "Salons",
    "restaurants": "Restaurants",
    "gyms": "Gyms",
    "pharmacies": "Pharmacies",
}

# Judge clock — many seed triggers expire in Apr/May 2026.
PLAY_NOW = "2026-04-26T10:35:00Z"

ROOT = Path(__file__).resolve().parent.parent
DATASET = ROOT / "dataset"


@lru_cache(maxsize=1)
def load_dataset() -> dict[str, Any]:
    categories: dict[str, dict] = {}
    for path in sorted((DATASET / "categories").glob("*.json")):
        data = json.loads(path.read_text())
        categories[data["slug"]] = data
    merchants = {
        m["merchant_id"]: m
        for m in json.loads((DATASET / "merchants_seed.json").read_text())["merchants"]
    }
    customers = {
        c["customer_id"]: c
        for c in json.loads((DATASET / "customers_seed.json").read_text())["customers"]
    }
    triggers = json.loads((DATASET / "triggers_seed.json").read_text())["triggers"]
    return {
        "categories": categories,
        "merchants": merchants,
        "customers": customers,
        "triggers": {t["id"]: t for t in triggers},
        "trigger_list": triggers,
    }


def _next_version(store, scope: str, context_id: str) -> int:
    return (store.get_version(scope, context_id) or 0) + 1


def _put(store, scope: str, context_id: str, payload: dict) -> None:
    version = _next_version(store, scope, context_id)
    status, _ = store.put(scope, context_id, version, payload, PLAY_NOW)
    if status != "ok":
        raise RuntimeError(f"Failed to store {scope}:{context_id} ({status})")


def scenario_card(trg: dict, merchant: dict, customer: Optional[dict]) -> dict[str, Any]:
    ident = merchant.get("identity") or {}
    cust_ident = (customer or {}).get("identity") or {}
    kind = trg.get("kind") or ""
    scope = trg.get("scope") or "merchant"
    return {
        "id": trg["id"],
        "kind": kind,
        "kind_label": KIND_LABELS.get(kind, kind.replace("_", " ").title()),
        "scope": scope,
        "source": trg.get("source") or "",
        "urgency": int(trg.get("urgency") or 0),
        "category": merchant.get("category_slug") or "",
        "category_label": CATEGORY_LABELS.get(merchant.get("category_slug") or "", merchant.get("category_slug") or ""),
        "merchant_id": trg.get("merchant_id"),
        "merchant_name": ident.get("name") or trg.get("merchant_id"),
        "owner": ident.get("owner_first_name") or "",
        "city": ident.get("city") or "",
        "locality": ident.get("locality") or "",
        "customer_id": trg.get("customer_id"),
        "customer_name": cust_ident.get("name") if customer else None,
        "send_as": "merchant_on_behalf" if scope == "customer" else "vera",
        "summary": _summary(trg, ident, cust_ident),
    }


def _summary(trg: dict, ident: dict, cust_ident: dict) -> str:
    kind = trg.get("kind") or ""
    payload = trg.get("payload") or {}
    biz = ident.get("name") or "merchant"
    if kind == "research_digest":
        return f"Weekly research landed for {biz}."
    if kind == "regulation_change":
        return f"Compliance change for {biz} — deadline in the digest."
    if kind == "recall_due":
        return f"Remind {(cust_ident.get('name') or 'the patient')} about a due cleaning."
    if kind == "perf_dip":
        return f"Calls dropped {int(abs(float(payload.get('delta_pct') or 0)) * 100)}% this week."
    if kind == "renewal_due":
        return f"Pro plan renews in {payload.get('days_remaining')} days."
    if kind == "festival_upcoming":
        return f"{payload.get('festival')} is coming — campaign idea for {biz}."
    if kind == "wedding_package_followup":
        return f"Bridal trial follow-up with {(cust_ident.get('name') or 'the client')}."
    if kind == "curious_ask_due":
        return f"Ask {ident.get('owner_first_name') or 'the owner'} what is selling this week."
    if kind == "winback_eligible":
        return f"{biz} lapsed — win them back with a concrete offer."
    if kind == "ipl_match_today":
        return f"{payload.get('match')} tonight near {payload.get('venue')}."
    if kind == "review_theme_emerged":
        return f"Reviews keep mentioning “{payload.get('theme')}”."
    if kind == "milestone_reached":
        return f"Reviews at {payload.get('value_now')} — close to {payload.get('milestone_value')}."
    if kind == "active_planning_intent":
        return str(payload.get("intent_topic") or "Planning the next offer.").replace("_", " ")
    if kind == "seasonal_perf_dip":
        return "Expected post-resolution dip — coach, don’t panic."
    if kind == "customer_lapsed_hard":
        return f"Win back {(cust_ident.get('name') or 'the member')} after {payload.get('days_since_last_visit')} days."
    if kind == "trial_followup":
        return f"Trial follow-up with {(cust_ident.get('name') or 'the guest')}."
    if kind == "supply_alert":
        return f"Atorvastatin batch recall — {payload.get('manufacturer')}."
    if kind == "chronic_refill_due":
        return f"Refill due for {(cust_ident.get('name') or 'the patient')}."
    if kind == "category_seasonal":
        return "Summer shelf mix: ORS, sunscreen, antifungal."
    if kind == "gbp_unverified":
        return "Google profile is unverified — ~30% visibility left on the table."
    if kind == "cde_opportunity":
        return "IDA webinar — 2 CDE credits, free for members."
    if kind == "competitor_opened":
        return f"{payload.get('competitor_name')} opened {payload.get('distance_km')} km away."
    if kind == "perf_spike":
        return "Calls jumped — lock in the kids-yoga momentum."
    if kind == "dormant_with_vera":
        return f"No owner reply in {payload.get('days_since_last_merchant_message')} days."
    return kind.replace("_", " ")


def list_scenarios() -> list[dict[str, Any]]:
    ds = load_dataset()
    out = []
    for trg in ds["trigger_list"]:
        merchant = ds["merchants"][trg["merchant_id"]]
        customer = ds["customers"].get(trg["customer_id"]) if trg.get("customer_id") else None
        out.append(scenario_card(trg, merchant, customer))
    return out


def start_scenario(store, trigger_id: str, make_action, tick_now: str = PLAY_NOW) -> dict[str, Any]:
    ds = load_dataset()
    trg = ds["triggers"].get(trigger_id)
    if not trg:
        raise KeyError(trigger_id)
    merchant = ds["merchants"][trg["merchant_id"]]
    category = ds["categories"][merchant["category_slug"]]
    customer = ds["customers"].get(trg["customer_id"]) if trg.get("customer_id") else None

    store.clear_opt_out(merchant["merchant_id"])
    store.reset_auto_replies(merchant["merchant_id"])
    store.drop_conversations(
        merchant["merchant_id"],
        customer["customer_id"] if customer else None,
        trg.get("kind") or "",
    )

    _put(store, "category", category["slug"], category)
    _put(store, "merchant", merchant["merchant_id"], merchant)
    if customer:
        _put(store, "customer", customer["customer_id"], customer)

    play_trg = copy.deepcopy(trg)
    nonce = str(int(time.time() * 1000))
    play_id = f"play_{trg['id']}_{nonce}"
    play_trg["id"] = play_id
    play_trg["suppression_key"] = f"play:{trg.get('suppression_key')}:{nonce}"
    _put(store, "trigger", play_id, play_trg)

    from vera.store import parse_dt

    now = parse_dt(tick_now)
    action = make_action(play_id, play_trg, now)
    if not action:
        raise RuntimeError(
            "Tick produced no action. Check consent, expiry, or merchant opt-out."
        )
    card = scenario_card(trg, merchant, customer)
    card["play_trigger_id"] = play_id
    return {"scenario": card, "action": action}


SUGGESTIONS = [
    {"label": "Yes, do it", "text": "Ok lets do it. Whats next?"},
    {"label": "Auto-reply", "text": "Thank you for contacting us! Our team will respond shortly."},
    {"label": "Stop / opt-out", "text": "Stop messaging me. This is useless spam."},
    {"label": "GST / off-topic", "text": "Can you also file my GST return this week?"},
    {"label": "Haan, bhej do", "text": "Haan, bhej do."},
    {"label": "What will you send?", "text": "Show me the exact WhatsApp you will send."},
]
