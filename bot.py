"""magicpin AI Challenge — Vera merchant assistant.

Public API:
    compose(category, merchant, trigger, customer=None) -> dict

HTTP (uvicorn bot:app --host 0.0.0.0 --port 8080):
    GET  /v1/healthz
    GET  /v1/metadata
    POST /v1/context
    POST /v1/tick
    POST /v1/reply
    POST /v1/teardown
"""

from __future__ import annotations

import os
import re
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional

from dotenv import load_dotenv
from fastapi import FastAPI, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from vera.composer import compose as compose_contexts, has_consent
from vera.conversation import respond as respond_turn
from vera.llm import describe as llm_describe, groq_enabled
from vera.playground import PLAY_NOW, SUGGESTIONS, list_scenarios, start_scenario
from vera.store import Store, parse_dt, utcnow

load_dotenv()

START = time.time()
STORE = Store()
ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"
app = FastAPI(title="Vera Composer", version="1.0.0")
if STATIC.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC)), name="static")

TEAM_NAME = os.getenv("TEAM_NAME", "Vera Composer")
TEAM_MEMBERS = [s.strip() for s in os.getenv("TEAM_MEMBERS", "Akshay Pise").split(",") if s.strip()]
CONTACT_EMAIL = os.getenv("CONTACT_EMAIL", "akshay@example.com")
SUBMITTED_AT = os.getenv("SUBMITTED_AT", "2026-04-26T08:00:00Z")
MAX_ACTIONS = 20
# Judge drops any tick slower than 30s; leave headroom for the deterministic work.
TICK_POLISH_BUDGET_S = float(os.getenv("TICK_POLISH_BUDGET_S", "18"))
# Reference clock for the seed dataset; used only when the caller's clock is out of sync.
SCENARIO_NOW = os.getenv("SCENARIO_NOW", PLAY_NOW)


def compose(
    category: dict,
    merchant: dict,
    trigger: dict,
    customer: dict | None = None,
    now: datetime | str | None = None,
    polish: bool = True,
) -> dict:
    """Challenge-brief entry point. Deterministic given the same inputs."""
    return compose_contexts(category, merchant, trigger, customer, now=now, polish=polish)


# ---------------------------------------------------------------------------
# Request bodies
# ---------------------------------------------------------------------------

class CtxBody(BaseModel):
    scope: str
    context_id: str
    version: int
    payload: dict[str, Any]
    delivered_at: str = ""


class TickBody(BaseModel):
    now: str
    available_triggers: list[str] = Field(default_factory=list)


class PlayStartBody(BaseModel):
    trigger_id: str


class ReplyBody(BaseModel):
    conversation_id: str
    merchant_id: Optional[str] = None
    customer_id: Optional[str] = None
    from_role: str = "merchant"
    message: str
    received_at: str = ""
    turn_number: int = 1


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@app.get("/", response_class=HTMLResponse)
@app.get("/play", response_class=HTMLResponse)
async def root():
    page = STATIC / "play.html"
    if page.exists():
        return FileResponse(page)
    return HTMLResponse("<p>Playground missing. Restart after pulling static/play.html.</p>")


@app.get("/favicon.ico")
async def favicon():
    return Response(status_code=204)


@app.get("/json/version")
async def json_version():
    return {"status": "ok", "version": "1.0.0"}


@app.get("/v1/healthz")
async def healthz():
    return {
        "status": "ok",
        "uptime_seconds": int(time.time() - START),
        "contexts_loaded": STORE.counts(),
    }


@app.get("/v1/metadata")
async def metadata():
    return {
        "team_name": TEAM_NAME,
        "team_members": TEAM_MEMBERS,
        "model": llm_describe(),
        "approach": (
            "4-context fact sheet + kind-dispatch composer"
            + (" + Groq polish (temperature 0, facts-only)" if groq_enabled() else "")
            + "; generic fallback for injected triggers; FSM for auto-reply / intent / opt-out"
        ),
        "contact_email": CONTACT_EMAIL,
        "version": "1.0.0",
        "submitted_at": SUBMITTED_AT,
    }


@app.post("/v1/context")
async def push_context(body: CtxBody):
    delivered = body.delivered_at or (utcnow().isoformat().replace("+00:00", "Z"))
    status, stored = STORE.put(body.scope, body.context_id, body.version, body.payload, delivered)
    if status == "bad_scope":
        return JSONResponse(
            status_code=400,
            content={
                "accepted": False,
                "reason": "invalid_scope",
                "details": f"scope must be one of category|merchant|customer|trigger, got {body.scope!r}",
            },
        )
    if status == "stale":
        return JSONResponse(
            status_code=409,
            content={
                "accepted": False,
                "reason": "stale_version",
                "current_version": stored.version if stored else body.version,
            },
        )
    ack_id = f"ack_{_short_id(body.context_id)}_v{body.version}"
    if status == "noop":
        # Same version already held — idempotent replay, not a conflict.
        return {
            "accepted": True,
            "ack_id": ack_id,
            "stored_at": (stored.delivered_at if stored else delivered),
            "idempotent_replay": True,
        }
    return {
        "accepted": True,
        "ack_id": ack_id,
        "stored_at": utcnow().isoformat().replace("+00:00", "Z"),
    }


@app.post("/v1/tick")
async def tick(body: TickBody):
    now = parse_dt(body.now) or utcnow()
    actions: list[dict[str, Any]] = []
    used_convs: set[str] = set()
    used_merchants_kinds: set[tuple[str, str]] = set()

    trigger_ids = list(body.available_triggers or [])
    candidates: list[tuple[str, dict]] = []
    for tid in trigger_ids:
        payload = STORE.find_trigger(tid)
        if payload:
            candidates.append((tid, payload))

    # Clock-skew guard. Expiry is honored inside a coherent clock, but if the caller's
    # `now` sits past EVERY candidate's expiry the two clocks simply disagree — replaying
    # an April dataset in August should not silently return zero actions. Fall back to the
    # dataset's own reference clock instead of dropping the whole batch.
    if candidates:
        expiries = [parse_dt(trg.get("expires_at")) for _, trg in candidates]
        dated = [e for e in expiries if e]
        if dated and all(e < now for e in dated):
            fallback = max(dated) - timedelta(days=1)
            scenario = parse_dt(SCENARIO_NOW)
            now = scenario if scenario and scenario <= max(dated) else fallback

    # Rank: urgency desc, then id for stability
    def _urgency(item: tuple[str, dict]) -> tuple:
        _, trg = item
        return (-int(trg.get("urgency") or 0), trg.get("id") or "")

    candidates.sort(key=_urgency)

    # The judge drops a tick that takes longer than 30s. Each LLM polish costs a few
    # seconds, so once the budget is spent we keep composing from the deterministic
    # drafts — a slightly plainer message beats a dropped tick.
    deadline = time.monotonic() + TICK_POLISH_BUDGET_S

    # One merchant-facing message per merchant per tick. Two openers landing on the same
    # WhatsApp number five minutes apart reads as spam and splits the thread; the highest
    # urgency wins and the rest wait for a later tick. Customer-facing sends go to a
    # different recipient, so they are not capped by this.
    merchant_facing_sent: set[str] = set()

    for tid, trg in candidates:
        if len(actions) >= MAX_ACTIONS:
            break
        to_merchant = trg.get("scope") != "customer" and not trg.get("customer_id")
        if to_merchant and trg.get("merchant_id") in merchant_facing_sent:
            continue
        action = _action_for_trigger(tid, trg, now, polish=time.monotonic() < deadline)
        if not action:
            continue
        conv_id = action["conversation_id"]
        mid = action["merchant_id"]
        if conv_id in used_convs:
            continue
        pair = (mid, conv_id)
        if pair in used_merchants_kinds:
            continue
        used_convs.add(conv_id)
        used_merchants_kinds.add(pair)
        if to_merchant:
            merchant_facing_sent.add(mid)
        STORE.suppress(action.get("suppression_key"))
        actions.append(action)

    return {"actions": actions}


@app.post("/v1/reply")
async def reply(body: ReplyBody):
    result = respond_turn(
        STORE,
        conversation_id=body.conversation_id,
        merchant_id=body.merchant_id,
        customer_id=body.customer_id,
        message=body.message or "",
        turn_number=body.turn_number,
        from_role=body.from_role,
    )
    return result


@app.get("/v1/play/scenarios")
async def play_scenarios():
    return {"scenarios": list_scenarios(), "suggestions": SUGGESTIONS}


@app.post("/v1/play/start")
async def play_start(body: PlayStartBody):
    try:
        result = start_scenario(STORE, body.trigger_id, _action_for_trigger)
    except KeyError:
        return JSONResponse(status_code=404, content={"ok": False, "error": f"Unknown trigger {body.trigger_id}"})
    except RuntimeError as exc:
        return JSONResponse(status_code=409, content={"ok": False, "error": str(exc)})
    return {"ok": True, **result}


@app.post("/v1/teardown")
async def teardown():
    STORE.reset()
    return {"ok": True, "wiped": True}


# ---------------------------------------------------------------------------
# Tick helpers
# ---------------------------------------------------------------------------

# Payload pairs that pin down the scenario clock: an absolute date plus a countdown to it.
_DATE_COUNTDOWN_PAIRS = (
    ("date", "days_until"),
    ("wedding_date", "days_to_wedding"),
    ("event_date", "days_until"),
    ("deadline_iso", "days_until"),
)


def _coherent_now(trg: dict, now: datetime) -> datetime:
    """Keep derived date arithmetic consistent with the payload's own countdown.

    A payload carrying `date: 2026-10-31` and `days_until: 188` states its own
    reference date. If the caller's clock disagrees, trust the payload — otherwise
    the message would say "188 days out" and "flagged 124 days ago" in one breath.
    """
    payload = trg.get("payload") or {}
    for date_key, days_key in _DATE_COUNTDOWN_PAIRS:
        target = parse_dt(payload.get(date_key))
        days = payload.get(days_key)
        if target is None or days is None:
            continue
        try:
            implied = target - timedelta(days=float(days))
        except (TypeError, ValueError):
            continue
        if abs((implied - now).days) > 7:
            return implied
    return now


def _action_for_trigger(
    tid: str, trg: dict, now: datetime, polish: bool = True
) -> Optional[dict[str, Any]]:
    expires = parse_dt(trg.get("expires_at"))
    if expires and expires < now:
        return None

    suppression = trg.get("suppression_key") or ""
    if STORE.is_suppressed(suppression):
        return None

    merchant_id = trg.get("merchant_id")
    if STORE.is_opted_out(merchant_id, now):
        return None

    merchant = STORE.find_merchant(merchant_id)
    if not merchant:
        return None

    slug = merchant.get("category_slug") or (trg.get("payload") or {}).get("category")
    category = STORE.find_category(slug)
    if not category:
        return None

    customer_id = trg.get("customer_id")
    customer = STORE.find_customer(customer_id) if customer_id else None
    if (trg.get("scope") == "customer" or customer_id) and not customer:
        return None

    from vera.facts import build_facts

    now = _coherent_now(trg, now)
    facts = build_facts(category, merchant, trg, customer, now=now)
    if not has_consent(facts):
        return None

    # Don't open a second conversation for the same suppression key
    for conv in STORE.conversations.values():
        if conv.suppression_key == suppression and not conv.ended:
            return None

    composed = compose(category, merchant, trg, customer, now=now, polish=polish)
    # Two bare triggers can land on the same lead insight for the same merchant. Sending
    # that merchant identical text twice is the anti-repetition penalty, so hold the
    # second one back — a later tick with different data can still use the trigger.
    if STORE.sent_to_merchant(merchant_id, composed["body"]):
        return None
    kind = trg.get("kind") or "nudge"
    conv_id = _conversation_id(merchant_id, kind, tid, customer_id)

    conv = STORE.get_or_create_conversation(conv_id, merchant_id or "", customer_id)
    if conv.ended:
        return None
    if conv.bodies_sent:
        # Already opened this conversation on a prior tick
        return None

    conv.trigger_id = tid
    conv.send_as = composed.get("send_as") or "vera"
    conv.kind = kind
    conv.suppression_key = composed.get("suppression_key") or suppression
    conv.last_body = composed["body"]
    conv.last_cta = composed.get("cta") or "open_ended"
    conv.bodies_sent.append(composed["body"])
    conv.original = composed
    conv.turns.append({"from": "vera", "msg": composed["body"], "turn": 1})
    STORE.save_conversation(conv)
    STORE.remember_body(merchant_id, composed["body"])

    return {
        "conversation_id": conv_id,
        "merchant_id": merchant_id,
        "customer_id": customer_id,
        "send_as": composed["send_as"],
        "trigger_id": tid,
        "template_name": composed.get("template_name") or "vera_generic_v1",
        "template_params": composed.get("template_params") or [],
        "body": composed["body"],
        "cta": composed["cta"],
        "suppression_key": composed["suppression_key"],
        "rationale": composed["rationale"],
    }


def _conversation_id(
    merchant_id: Optional[str],
    kind: str,
    trigger_id: str,
    customer_id: Optional[str],
) -> str:
    mid = (merchant_id or "m").replace(" ", "")
    kid = re.sub(r"[^a-z0-9]+", "_", kind.lower()).strip("_")
    if customer_id:
        cid = customer_id.split("_")[0:3]
        # Playground trigger ids are unique per click; keep judge ids stable.
        if (trigger_id or "").startswith("play_"):
            return f"conv_{'_'.join(cid)}_{kid}_{trigger_id[-10:]}"
        return f"conv_{'_'.join(cid)}_{kid}"
    short = trigger_id[-12:] if trigger_id else "trg"
    return f"conv_{mid}_{kid}_{short}"


def _short_id(context_id: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_]+", "_", context_id)[:40]


if __name__ == "__main__":
    import uvicorn

    port = int(os.getenv("PORT", "8080"))
    uvicorn.run("bot:app", host="0.0.0.0", port=port, reload=False)
