"""Post-compose guards: no URLs, no empty body, no category taboos, no verbatim repeats."""

from __future__ import annotations

import re
from typing import Any, Optional

from vera.facts import FactSheet

_URL_RE = re.compile(r"https?://\S+|www\.\S+", re.I)
# Values that mean "we had no data here". Reaching a merchant's chat as literal text is
# worse than not sending the clause at all, so the sentence carrying one gets dropped.
_LEAK_RE = re.compile(r"\bNone\b|\bnull\b|\bnan\b|\{\{\d+\}\}|placeholder|metric_or_topic")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")
_MULTI_CTA_RE = re.compile(
    r"(reply\s+yes.+\b(no|stop|maybe)\b)|(reply\s+\d.+\breply\s+\d)",
    re.I,
)


def strip_urls(text: str) -> str:
    cleaned = _URL_RE.sub("", text or "")
    return re.sub(r"\s{2,}", " ", cleaned).strip()


def contains_taboo(body: str, facts: FactSheet) -> Optional[str]:
    lower = (body or "").lower()
    for taboo in facts.taboos:
        token = str(taboo).split("(")[0].strip().lower()
        if token and len(token) >= 4 and token in lower:
            return token
    return None


def validate_message(msg: dict[str, Any], facts: FactSheet, previous_bodies: Optional[list[str]] = None) -> dict[str, Any]:
    body = strip_urls(str(msg.get("body") or "")).strip()
    if not body:
        body = _fallback_body(facts)

    taboo = contains_taboo(body, facts)
    if taboo:
        body = re.sub(re.escape(taboo), "", body, flags=re.IGNORECASE)
        body = re.sub(r"\s{2,}", " ", body).strip()

    if _LEAK_RE.search(body):
        body = _drop_leaky_sentences(body) or _fallback_body(facts)

    previous_bodies = previous_bodies or []
    if body in previous_bodies:
        body = body.rstrip(".") + " — shall I go ahead?"

    cta = msg.get("cta") or "open_ended"
    if facts.trigger_scope == "customer" and facts.trigger_kind in (
        "recall_due",
        "appointment_tomorrow",
        "trial_followup",
        "wedding_package_followup",
    ):
        if cta == "open_ended":
            cta = "multi_choice_slot"

    send_as = msg.get("send_as") or (
        "merchant_on_behalf" if facts.trigger_scope == "customer" else "vera"
    )
    if facts.trigger_scope == "customer":
        send_as = "merchant_on_behalf"
    else:
        send_as = "vera"

    out = dict(msg)
    out["body"] = body
    out["cta"] = cta
    out["send_as"] = send_as
    out["suppression_key"] = out.get("suppression_key") or facts.suppression_key
    out["rationale"] = (out.get("rationale") or "Composed from category + merchant + trigger.").strip()
    return out


def _drop_leaky_sentences(body: str) -> str:
    """Remove sentences carrying an unresolved value, keeping the rest of the message."""
    kept = [s for s in _SENTENCE_SPLIT.split(body) if not _LEAK_RE.search(s)]
    # A message that has lost its closing ask is not worth sending as-is.
    if not kept or not any("?" in s for s in kept):
        return ""
    return re.sub(r"\s{2,}", " ", " ".join(kept)).strip()


def _fallback_body(facts: FactSheet) -> str:
    who = facts.greet_merchant()
    offer = facts.first_active_offer()
    bit = f" Your live offer ({offer}) is ready to lean on." if offer else ""
    return (
        f"{who}, flagging this because of a {facts.trigger_kind.replace('_', ' ')} "
        f"on {facts.biz_name or 'your listing'}.{bit} Want me to draft the next step?"
    )
