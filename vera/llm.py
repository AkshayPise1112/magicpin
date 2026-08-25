"""Groq LLM client (OpenAI-compatible).

Used to polish WhatsApp copy. The fact sheet is the only allowed source of
numbers, names, and citations. On any failure the caller keeps the
deterministic draft.

Env:
    GROQ_API_KEY
    LLM_PROVIDER   groq
    LLM_MODEL      default openai/gpt-oss-20b
    LLM_TIMEOUT    seconds, default 8
"""

from __future__ import annotations

import json
import os
import re
from typing import Any, Optional
from urllib import error as urlerror
from urllib import request as urlrequest

from dotenv import load_dotenv

from vera.facts import FactSheet, pct

load_dotenv()

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
DEFAULT_MODEL = "openai/gpt-oss-20b"

SYSTEM_COMPOSE = """You rewrite WhatsApp messages for Vera, magicpin's merchant assistant in India.

Rules:
- Use ONLY facts in the user JSON. Never invent prices, dates, citations, competitor names, phone numbers, or headcounts.
- No URLs.
- One primary CTA, last sentence.
- Match category voice (dentists=peer clinical, salons=warm practical, restaurants=fellow operator, gyms=coach, pharmacies=precise).
- Honor language: hi / hi-en mix → light Hindi-English; otherwise English.
- Prefer service+price ("Haircut @ ₹99") over generic "% off".
- Owner first name when present. Customer-facing: send_as is merchant_on_behalf.
- Keep it concise (2–6 short sentences). No "I hope you're well" preamble.
- Do not copy famous sample messages verbatim.

Return ONLY JSON:
{"body": "...", "cta": "open_ended|binary_yes_no|multi_choice_slot|none", "rationale": "one sentence"}
"""

SYSTEM_REPLY = """You write the next WhatsApp turn for Vera.

Rules:
- Use ONLY provided facts. Do not invent data.
- No URLs. No qualifying questions if the merchant already committed.
- Stay on the original trigger. Politely decline GST/tax/off-topic and redirect.
- Match language of the merchant's last message when it is Hindi or mix.
- Return ONLY JSON: {"body": "...", "cta": "open_ended|binary_yes_no|binary_confirm_cancel|none", "rationale": "one sentence"}
"""


def groq_enabled() -> bool:
    if not _api_key():
        return False
    provider = (os.getenv("LLM_PROVIDER") or "groq").strip().lower()
    return provider not in ("none", "off", "false", "deterministic")


def _api_key() -> str:
    return (os.getenv("GROQ_API_KEY") or "").strip()


def model_name() -> str:
    return (os.getenv("LLM_MODEL") or os.getenv("GROQ_MODEL") or DEFAULT_MODEL).strip()


def describe() -> str:
    if not groq_enabled():
        return "deterministic-fact-composer_v1"
    return f"groq/{model_name()} + fact-composer"


def fact_pack(facts: FactSheet) -> dict[str, Any]:
    item = facts.digest_item() or {}
    return {
        "category": facts.category_slug,
        "tone": facts.tone,
        "taboos": facts.taboos[:8],
        "peer_ctr": pct(facts.peer_ctr) if facts.peer_ctr is not None else None,
        "digest_item": {
            "title": item.get("title"),
            "source": item.get("source"),
            "summary": item.get("summary"),
            "trial_n": item.get("trial_n"),
        } if item else None,
        "merchant": {
            "id": facts.merchant_id,
            "name": facts.biz_name,
            "owner": facts.owner,
            "city": facts.city,
            "locality": facts.locality,
            "verified": facts.verified,
            "languages": facts.languages,
            "plan": facts.plan,
            "sub_status": facts.sub_status,
            "days_remaining": facts.days_remaining,
            "views": facts.views,
            "calls": facts.calls,
            "ctr": pct(facts.ctr) if facts.ctr is not None else None,
            "views_pct": facts.views_pct,
            "calls_pct": facts.calls_pct,
            "active_offers": facts.active_offers,
            "signals": facts.signals,
            "aggregates": facts.aggregates,
        },
        "trigger": {
            "kind": facts.trigger_kind,
            "scope": facts.trigger_scope,
            "urgency": facts.urgency,
            "payload": facts.payload,
            "suppression_key": facts.suppression_key,
        },
        "customer": None if not facts.customer_id else {
            "name": facts.customer_name,
            "language_pref": facts.language_pref,
            "state": facts.cust_state,
            "last_visit": facts.last_visit,
            "visits_total": facts.visits_total,
            "services": facts.services[:8],
            "preferred_slots": facts.preferred_slots,
            "consent_scope": facts.consent_scope,
        },
        "hinglish": facts.wants_hinglish(),
        "greet": facts.greet_customer() if facts.trigger_scope == "customer" else facts.greet_merchant(),
    }


def complete(prompt: str, system: str, timeout: Optional[float] = None) -> Optional[str]:
    key = _api_key()
    if not key:
        return None
    timeout = timeout if timeout is not None else float(os.getenv("LLM_TIMEOUT") or "8")
    body = json.dumps({
        "model": model_name(),
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0,
        "max_tokens": 700,
        "response_format": {"type": "json_object"},
    }).encode("utf-8")
    req = urlrequest.Request(
        GROQ_URL,
        data=body,
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            # Cloudflare (error 1010) blocks Python-urllib's default User-Agent.
            "User-Agent": "vera-composer/1.0",
        },
        method="POST",
    )
    try:
        with urlrequest.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return data["choices"][0]["message"]["content"]
    except (urlerror.URLError, urlerror.HTTPError, TimeoutError, KeyError, json.JSONDecodeError, IndexError) as exc:
        print(f"[vera.llm] Groq call failed: {exc}")
        return None


def _parse_json(text: str) -> Optional[dict[str, Any]]:
    if not text:
        return None
    match = re.search(r"\{[\s\S]*\}", text)
    if not match:
        return None
    try:
        data = json.loads(match.group())
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict) or not str(data.get("body") or "").strip():
        return None
    return data


def polish_compose(facts: FactSheet, draft: dict[str, Any]) -> Optional[dict[str, Any]]:
    if not groq_enabled():
        return None
    prompt = json.dumps({
        "facts": fact_pack(facts),
        "deterministic_draft": {
            "body": draft.get("body"),
            "cta": draft.get("cta"),
            "send_as": draft.get("send_as"),
            "rationale": draft.get("rationale"),
        },
        "instruction": "Rewrite the draft so it sounds like a sharp WhatsApp from Vera. Keep every number/name/source from facts or the draft. You may drop a sentence but must not add new facts.",
    }, ensure_ascii=False)
    raw = complete(prompt, SYSTEM_COMPOSE)
    parsed = _parse_json(raw or "")
    if not parsed:
        return None
    cta = parsed.get("cta") or draft.get("cta") or "open_ended"
    if cta not in ("open_ended", "binary_yes_no", "binary_confirm_cancel", "multi_choice_slot", "none"):
        cta = draft.get("cta") or "open_ended"
    return {
        "body": str(parsed["body"]).strip(),
        "cta": cta,
        "rationale": str(parsed.get("rationale") or draft.get("rationale") or "").strip(),
        "llm": model_name(),
    }


def polish_reply(facts: FactSheet, merchant_message: str, draft_body: str, mode: str) -> Optional[str]:
    if not groq_enabled():
        return None
    prompt = json.dumps({
        "facts": fact_pack(facts),
        "mode": mode,
        "merchant_message": merchant_message,
        "draft": draft_body,
        "instruction": "Rewrite the draft as the next WhatsApp turn. Keep facts. Do not invent.",
    }, ensure_ascii=False)
    raw = complete(prompt, SYSTEM_REPLY)
    parsed = _parse_json(raw or "")
    if not parsed:
        return None
    return str(parsed["body"]).strip() or None
