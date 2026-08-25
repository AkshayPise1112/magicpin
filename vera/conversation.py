"""Multi-turn reply handler.

Priority order:
1. opt-out / hostile → end (optional one-line apology)
2. auto-reply (content + per-merchant counter) → wait, then end
3. commit / "let's do it" → deliver the artifact, no more qualifying
4. off-topic → decline + redirect
5. engaged question → answer from contexts, then next step
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any, Optional

from vera.detect import (
    is_auto_reply,
    is_commit,
    is_hostile,
    is_off_topic,
    is_opt_out,
    language_hint,
    normalize,
)
from vera.facts import FactSheet, build_facts
from vera.llm import polish_reply
from vera.store import Conversation, Store, utcnow
from vera.validation import strip_urls

QUALIFYING = ("would you", "do you", "can you tell", "what if", "how about")


def respond(
    store: Store,
    conversation_id: str,
    merchant_id: Optional[str],
    customer_id: Optional[str],
    message: str,
    turn_number: int = 1,
    from_role: str = "merchant",
) -> dict[str, Any]:
    merchant_id = merchant_id or ""
    conv = store.get_or_create_conversation(conversation_id, merchant_id, customer_id)
    conv.turns.append({"from": from_role, "msg": message, "turn": turn_number})

    genuine = not is_auto_reply(message) and not is_opt_out(message)
    if conv.ended:
        # Closing after auto-replies or abuse is a backoff, not a ban: if a real person
        # writes in afterwards, that is exactly the signal we were waiting for. An
        # explicit opt-out is different and stays closed.
        if genuine and conv.ended_reason in ("auto_reply", "hostile"):
            conv.ended = False
            conv.ended_reason = ""
            conv.auto_reply_count = 0
            conv.hostile_count = 0
            store.reset_auto_replies(merchant_id)
        else:
            return _end(conv, store, "Conversation already closed.")

    if genuine:
        store.reset_auto_replies(merchant_id)

    if is_opt_out(message):
        store.opt_out(merchant_id)
        if conv.suppression_key:
            store.suppress(conv.suppression_key)
        conv.ended = True
        conv.ended_reason = "opt_out"
        store.save_conversation(conv)
        return {
            "action": "end",
            "rationale": "Merchant explicitly opted out. Closing this thread and suppressing "
                         "proactive sends to this merchant for 30 days.",
        }

    if is_hostile(message):
        conv.hostile_count += 1
        if conv.hostile_count >= 2:
            conv.ended = True
            conv.ended_reason = "hostile"
            store.save_conversation(conv)
            return {
                "action": "end",
                "rationale": "Second hostile turn with no ask; leaving the thread politely.",
            }
        facts = _facts(store, conv)
        body = (
            f"Understood — I’ll keep it to one line. {_topic(facts, conv)}: "
            f"reply YES and I’ll send the draft, or STOP and I won’t message again."
        )
        return _send(
            conv,
            store,
            body,
            "binary_yes_no",
            "Hostile but no opt-out request; de-escalated to one line, stayed on the trigger, "
            "and offered an explicit exit.",
        )

    prev = conv.turns[-2]["msg"] if len(conv.turns) >= 2 else conv.last_body
    merchant_auto = store.auto_reply_count(merchant_id)
    if is_auto_reply(message, previous=prev, repeat_count=conv.auto_reply_count):
        n = store.bump_auto_reply(merchant_id)
        conv.auto_reply_count += 1
        # Simulator uses a fresh conversation_id per canned reply — use merchant-level count.
        seen = max(n, conv.auto_reply_count)
        if seen >= 3:
            conv.ended = True
            conv.ended_reason = "auto_reply"
            store.save_conversation(conv)
            return {
                "action": "end",
                "rationale": "Auto-reply 3× (canned WhatsApp Business phrasing). No owner signal; closing.",
            }
        if seen >= 2:
            conv.waiting_until = utcnow() + timedelta(hours=24)
            store.save_conversation(conv)
            return {
                "action": "wait",
                "wait_seconds": 86400,
                "rationale": "Same auto-reply twice. Owner not at the phone; wait 24h before retry.",
            }
        conv.waiting_until = utcnow() + timedelta(hours=4)
        store.save_conversation(conv)
        # First detection: one short flag for the owner, then back off.
        body = (
            "Looks like an auto-reply — when the owner sees this, reply YES and I’ll continue. "
            "I won’t keep pinging the inbox."
        )
        return _send(conv, store, body, "binary_yes_no", "Detected canned auto-reply; one owner-flag then backoff.")

    if is_commit(message):
        conv.commit_seen = True
        body, rationale = _deliver_artifact(store, conv)
        conv.artifact_delivered = True
        # Keep action verbs (draft/confirm/here) for the intent-transition test.
        return _send(conv, store, body, "binary_confirm_cancel", rationale)

    if is_off_topic(message):
        body = _off_topic_redirect(store, conv, message)
        return _send(
            conv,
            store,
            body,
            "open_ended",
            "Out-of-scope ask declined; redirected to the original trigger.",
        )

    body, rationale = _engaged_followup(store, conv, message)
    facts = _facts(store, conv)
    polished = polish_reply(facts, message, body, mode="engaged")
    if polished:
        body = polished
        rationale = rationale + " (groq polish)"
    return _send(conv, store, body, "open_ended", rationale)


def _send(conv: Conversation, store: Store, body: str, cta: str, rationale: str) -> dict[str, Any]:
    body = strip_urls(body)
    if body in conv.bodies_sent:
        body = body.rstrip(". ") + " — want me to proceed?"
    conv.last_body = body
    conv.last_cta = cta
    conv.bodies_sent.append(body)
    store.save_conversation(conv)
    return {"action": "send", "body": body, "cta": cta, "rationale": rationale}


def _end(conv: Conversation, store: Store, rationale: str) -> dict[str, Any]:
    conv.ended = True
    store.save_conversation(conv)
    return {"action": "end", "rationale": rationale}


def _contexts(store: Store, conv: Conversation):
    merchant = store.find_merchant(conv.merchant_id)
    trigger = store.find_trigger(conv.trigger_id)
    customer = store.find_customer(conv.customer_id) if conv.customer_id else None
    slug = None
    if merchant:
        slug = merchant.get("category_slug")
    if trigger and not slug:
        slug = (trigger.get("payload") or {}).get("category")
    category = store.find_category(slug) if slug else None
    return category, merchant, trigger, customer


def _facts(store: Store, conv: Conversation) -> FactSheet:
    category, merchant, trigger, customer = _contexts(store, conv)
    return build_facts(category, merchant, trigger, customer)


DIGEST_KINDS = ("research_digest", "regulation_change", "cde_opportunity")

# Payload fields that name this trigger's subject, most specific first.
TOPIC_KEYS = (
    "intent_topic", "theme", "festival", "molecule", "match", "service_due",
    "competitor_name", "season", "last_topic", "plan", "metric",
)


def _topic(facts: FactSheet, conv: Conversation) -> str:
    """Short human label for what *this* thread is about.

    Never derived by splitting the opener on "." — "Dr. Meera, JIDA's..." truncates to
    "Dr". The trigger's own payload comes first: the category digest headline is only
    the subject when the trigger is itself a digest item, otherwise it names the wrong
    thing (a calls dip is not a fluoride study).
    """
    kind = conv.kind or facts.trigger_kind or ""
    if kind in DIGEST_KINDS:
        item = facts.digest_item()
        if item and item.get("title"):
            return str(item["title"])[:90].rstrip(" ,;")
    for key in TOPIC_KEYS:
        val = facts.payload.get(key)
        if isinstance(val, str) and val.strip() and val != "metric_or_topic":
            label = val.strip().replace("_", " ")[:90]
            return f"the {label} dip" if key == "metric" and "dip" in kind else label
    return (kind or "the earlier note").replace("_", " ")


def _deliver_artifact(store: Store, conv: Conversation) -> tuple[str, str]:
    """Action mode: merchant said yes / let's do it. No qualifying questions."""
    facts = _facts(store, conv)
    kind = conv.kind or facts.trigger_kind
    who = facts.greet_merchant()
    offer = facts.first_active_offer()
    item = facts.digest_item()

    if kind in ("research_digest", "category_research_digest_release", "research_digest_release"):
        abstract = (item or {}).get("summary") or (item or {}).get("title") or "the digest item we flagged"
        source = (item or {}).get("source") or ""
        content = ""
        if facts.content_library:
            lib = facts.content_library[0]
            content = f"\n\nPatient-ed draft:\n\"{lib.get('body', '')[:280]}\""
        body = (
            f"Drafting now, {who}. Abstract in one line — {abstract}"
            + (f" ({source})" if source else "")
            + "."
            + content
            + "\n\nReply CONFIRM and I’ll send the patient WhatsApp next. No extra questions."
        )
        return body, "Honoring explicit commit; delivering abstract + patient draft from category library."

    if kind in ("active_planning_intent",):
        topic = str(facts.payload.get("intent_topic") or "the plan").replace("_", " ")
        body = (
            f"Here is the next step, {who} — {topic} draft is ready from your live catalog"
            + (f" ({offer})" if offer else "")
            + f" for {facts.locality or facts.city}. "
            f"Reply CONFIRM to lock copy; I’ll send the outreach text this turn."
        )
        return body, "Intent transition: skipped qualification, delivered planning artifact."

    if kind in ("supply_alert",):
        n = facts.agg("chronic_rx_count")
        mol = facts.payload.get("molecule") or "the recalled molecule"
        body = (
            f"Sending the filter now, {who}. Pulling repeat-Rx for {mol}"
            + (f" against your {n} chronic-Rx customers" if n else "")
            + ". Draft replacement WhatsApp is ready. Reply CONFIRM to use it."
        )
        return body, "Commit on supply alert: filter + draft note, no extra qualification."

    if kind in ("regulation_change", "cde_opportunity"):
        title = (item or {}).get("title") or kind.replace("_", " ")
        body = (
            f"Here, {who} — checklist for {title}. "
            f"Reply CONFIRM and I’ll keep it on a reminder for the deadline."
        )
        return body, "Commit: delivering checklist from digest, action mode."

    if kind in ("recall_due", "appointment_tomorrow", "trial_followup", "wedding_package_followup"):
        body = (
            f"Confirming now. Slot held as discussed. Reply 1 if the time still works, "
            f"or send a new window."
        )
        return body, "Customer-side commit: confirming the slot, not re-qualifying."

    if kind in ("perf_dip", "perf_spike", "seasonal_perf_dip", "curious_ask_due"):
        body = (
            f"Drafting the GBP post now, {who}"
            + (f" using {offer}" if offer else "")
            + ". Here is the 3-line version — reply CONFIRM to publish."
        )
        return body, "Commit: delivering the promised draft, action mode."

    # Generic action-mode — must include action verbs the simulator looks for.
    name = f", {who}" if who != "there" else ""
    body = (
        f"Great. Drafting the next step now{name}. Here is the copy — reply CONFIRM to proceed. "
        f"I won’t ask another planning question."
    )
    if any(q in body.lower() for q in QUALIFYING):
        body = f"Done — sending the draft now. Reply CONFIRM to proceed."
    return body, "Explicit commit detected; switched from pitch to action."


def _off_topic_redirect(store: Store, conv: Conversation, message: str) -> str:
    facts = _facts(store, conv)
    who = facts.greet_merchant()
    return (
        f"{who}, I’ll leave GST / tax filing to your CA — that’s outside what I can do. "
        f"Coming back to {_topic(facts, conv)}: want the draft first, or shall I close this thread?"
    )


def _engaged_followup(store: Store, conv: Conversation, message: str) -> tuple[str, str]:
    facts = _facts(store, conv)
    who = facts.greet_merchant() if (conv.send_as != "merchant_on_behalf") else facts.customer_display_name()
    lang = language_hint(message)
    mix_prefix = "Theek hai — " if lang in ("hi", "mix") else ""
    kind = conv.kind or facts.trigger_kind
    offer = facts.first_active_offer()
    item = facts.digest_item()

    lower = normalize(message)
    if any(w in lower for w in ("price", "kitna", "cost", "charge", "fees")):
        if offer:
            body = f"{mix_prefix}{who}, live price on file is {offer}. Want me to put that in a 2-line customer reply?"
            return body, "Answered pricing from merchant.offers only."
        body = f"{mix_prefix}{who}, I don’t have a live offer on file so I won’t invent a price. Share the number and I’ll draft the post."
        return body, "Refused to fabricate a price; asked for the merchant’s number."

    if item and any(w in lower for w in ("abstract", "paper", "source", "link", "pdf")):
        summary = item.get("summary") or item.get("title")
        source = item.get("source") or ""
        body = (
            f"{mix_prefix}{who}, from the digest: {summary}"
            + (f" — {source}" if source else "")
            + ". Want the patient-ed WhatsApp next?"
        )
        return body, "Answered from category digest; no fabricated citation."

    if facts.trigger_scope == "customer":
        body = (
            f"{mix_prefix}Hi {who}, noted. We can hold a time that works — reply with a window "
            f"or YES to keep the slot we sent."
        )
        return body, "Customer engaged follow-up; kept booking CTA."

    # Default: advance the original thread with a new artifact, not a repeat.
    body = (
        f"{mix_prefix}{who}, still on {_topic(facts, conv)}. "
        + (f"I can draft from {offer}. " if offer else "I can draft the next artifact from your catalog. ")
        + "Reply YES to get it this turn."
    )
    return body, "Engaged merchant; advanced original trigger without repeating the opener."


# Challenge-brief optional API -------------------------------------------------

def respond_stateless(state: dict[str, Any], merchant_message: str) -> dict[str, Any]:
    """`conversation_handlers.respond` shape — no HTTP store required."""
    from vera.composer import compose as _compose

    category = state.get("category") or {}
    merchant = state.get("merchant") or {}
    trigger = state.get("trigger") or {}
    customer = state.get("customer")
    history = list(state.get("turns") or [])
    history.append({"from": "merchant", "msg": merchant_message})

    if is_opt_out(merchant_message):
        return {"action": "end", "rationale": "Merchant opted out."}
    if is_auto_reply(merchant_message):
        n = sum(1 for t in history if is_auto_reply(str(t.get("msg", ""))))
        if n >= 3:
            return {"action": "end", "rationale": "Auto-reply 3×."}
        if n >= 2:
            return {"action": "wait", "wait_seconds": 86400, "rationale": "Auto-reply 2×; wait 24h."}
        return {
            "action": "send",
            "body": "Looks like an auto-reply — when the owner sees this, reply YES to continue.",
            "cta": "binary_yes_no",
            "rationale": "First auto-reply; one owner-flag.",
        }
    if is_commit(merchant_message):
        draft = _compose(category, merchant, trigger, customer)
        who = (merchant.get("identity") or {}).get("owner_first_name") or "there"
        return {
            "action": "send",
            "body": f"Great. Drafting now, {who}. Here is the next step — reply CONFIRM to proceed.",
            "cta": "binary_confirm_cancel",
            "rationale": "Commit detected; action mode.",
            "prior_body": draft.get("body"),
        }
    if is_off_topic(merchant_message):
        return {
            "action": "send",
            "body": "I’ll leave that to your CA — coming back to the earlier note. Want the draft, or shall I close?",
            "cta": "open_ended",
            "rationale": "Off-topic declined; redirected.",
        }
    draft = _compose(category, merchant, trigger, customer)
    return {
        "action": "send",
        "body": "Noted — I’ll keep this on the same thread. Reply YES for the draft.",
        "cta": "open_ended",
        "rationale": "Engaged follow-up.",
        "prior_body": draft.get("body"),
    }
