# Project Context — magicpin AI Challenge (Vera)

Single working document for this submission. Synthesized from:

- `challenge-brief.md` — what to build, 4-context framework, rubric
- `challenge-testing-brief.md` — HTTP contract, judge harness, scoring
- `engagement-design.md` — original Vera composition design
- `engagement-research.md` — how production Vera loads merchant/customer data
- `examples/case-studies.md` — 10 gold-standard compositions (shape, not copy)
- `examples/api-call-examples.md` — exact request/response examples
- `dataset/` — seed JSON for 5 categories, 10 merchants, 15 customers, 25 triggers
- `judge_simulator.py` — local harness used during development

---

## 1. What we are building

An AI merchant assistant that does what **Vera** does on WhatsApp — engage and assist Indian merchants (and, when scoped, their customers) — but better.

magicpin is a local-commerce platform (~100k merchants). Vera talks to 6k–10k merchants/day over WhatsApp: GBP help, campaigns, pricing/offers, and answering customers on the merchant's behalf.

**Composition contract (the product):**

```
compose(category, merchant, trigger, customer?) →
  { body, cta, send_as, suppression_key, rationale }
```

**Serving contract (how the judge tests us):** a stateful HTTP bot exposing 5 endpoints. The judge pushes context over time, ticks simulated time, and plays the merchant/customer in multi-turn conversations.

---

## 2. Production Vera — what already exists vs. what is new

Two paths share vera-mcp + merchant-support-mcp + Redis:

| Path | Agent | Load pattern |
|---|---|---|
| Merchant-facing | `VeraMerchantAgent` | Per-turn prefetch: Redis `vera:merchant_ctx:{id}` (30 min) → snapshot + behavioral profile |
| Customer-facing | `CustomerIncomingAgent` | `vera_get_customer_info_pack` (business + reviews + photos + offers); no Redis |

**Already exists (adapter, not new fetch):** most of `MerchantContext` (`_merchant_snapshot`, `_behavioral_profile`, `_session_scenario`); half of `CustomerContext` (phone + conversation continuity).

**Does not exist (greenfield — this is the challenge):**

- `CategoryContext` (voice, catalog, peer stats, digest)
- `TriggerContext` as a normalized event
- `CustomerContext.relationship` (visit-history aggregation)
- `EngagementComposer` (shared, versioned)

Operational notes from research (inform design, not code we own):

- Aryan `get_merchant_v2` is the sync bottleneck for category/locality
- 30-min Redis cache misses 100% on daily engagement crons
- No prompt-version provenance today — every send should record version + context hash

---

## 3. The 4-context framework

Every outbound message is `compose(category, merchant, trigger, customer?)`. Variation lives in the contexts, not hardcoded prompts.

### 3.1 CategoryContext — slow, shared per vertical

How we talk to *this kind* of business. Weekly digest; monthly voice/catalog.

Fields: `slug`, `offer_catalog` (prefer **service+price** `"Haircut @ ₹99"` over `"10% off"`), `voice` (tone, allowed vocab, taboos), `peer_stats`, `digest` (source-cited), `patient_content_library`, `seasonal_beats`, `trend_signals`.

Five verticals in the dataset:

| Slug | Voice | Taboos |
|---|---|---|
| `dentists` | peer_clinical | "guaranteed", "cure", "miracle" |
| `salons` | warm_practical | "guaranteed glow", "permanent results" |
| `restaurants` | fellow_operator | "best food in city", "viral guarantee" |
| `gyms` | coach_to_operator | "guaranteed weight loss", "shred in 7 days" |
| `pharmacies` | trustworthy_precise | "miracle cure", "100% safe" |

### 3.2 MerchantContext — this specific business

Daily perf; real-time conversation history.

Fields: `merchant_id`, `identity` (name, city, locality, verified, languages, **owner_first_name**), `subscription`, `performance` (views/calls/CTR + 7d deltas), `offers`, `conversation_history`, `customer_aggregate`, `signals`, `review_themes`.

Running example — Dr. Meera's Dental Clinic (`m_001_drmeera_dentist_delhi`): Lajpat Nagar Delhi, CTR 0.021 vs peer 0.030, offer `Dental Cleaning @ ₹299`, 78 lapsed patients, signals `stale_posts:22d`, `ctr_below_peer_median`, `high_risk_adult_cohort`.

### 3.3 TriggerContext — why *now*

Every message has exactly one trigger.

Fields: `id`, `scope` (`merchant` | `customer`), `kind`, `source` (`external` | `internal`), `payload`, `urgency` (1–5), `suppression_key`, `expires_at`, plus `merchant_id` / `customer_id` in the test payloads.

**External kinds:** `festival_upcoming`, `weather_heatwave`, `local_news_event`, `research_digest`, `regulation_change`, `competitor_opened`, `category_trend_movement`, `ipl_match_today`, `supply_alert`, `category_seasonal`, `cde_opportunity`.

**Internal kinds:** `perf_spike`, `perf_dip`, `seasonal_perf_dip`, `milestone_reached`, `dormant_with_vera`, `customer_lapsed_soft` / `customer_lapsed_hard`, `appointment_tomorrow`, `review_theme_emerged`, `scheduled_recurring` / `curious_ask_due`, `recall_due`, `renewal_due`, `winback_eligible`, `active_planning_intent`, `wedding_package_followup`, `trial_followup`, `chronic_refill_due`, `gbp_unverified`.

### 3.4 CustomerContext — only for customer-scoped sends

Fields: `customer_id`, `merchant_id`, `identity` (name, language_pref, age_band), `relationship` (visits, services, LTV), `state` (`new` | `active` | `lapsed_soft` | `lapsed_hard` | `churned`), `preferences`, `consent` (opt-in timestamp + scope).

If consent scope does not cover the trigger kind, **do not send**.

---

## 4. Composer output + constraints

```python
{
  "body": str,                 # WhatsApp message
  "cta": str,                  # binary YES/STOP, open_ended, multi_choice_slot, none
  "send_as": str,              # "vera" | "merchant_on_behalf"
  "suppression_key": str,
  "rationale": str,
  # HTTP tick also requires:
  "conversation_id": str,
  "merchant_id": str,
  "customer_id": str | None,
  "trigger_id": str,
  "template_name": str,        # first outbound in 24h session window
  "template_params": list[str]
}
```

**Hard constraints:**

1. First outbound in a 24h session uses a pre-approved template (`{{1}}/{{2}}/…`). Subsequent free-form OK.
2. Single primary CTA. Binary for action triggers; none/open-ended OK for pure info.
3. **Do not fabricate.** Numbers, dates, citations, competitor names, prices, slots — only from contexts. Derived values (e.g. months since last visit) are allowed if computed from dates in context.
4. Specificity over generic discounts. Service+price from catalog.
5. Voice match per category. Hindi-English mix when language pref says so.
6. No URLs in body (testing brief Example F.4: Meta would reject; −3 per URL).
7. No long preambles, no re-introducing after first message, no verbatim repeats in the same conversation.
8. Must complete in **< 30s**. Deterministic given same inputs (LLM temperature=0).

**Compulsion levers (use ≥1):** specificity/verifiability, loss aversion, social proof, effort externalization, curiosity, reciprocity, asking the merchant, single binary CTA.

Production Vera underuses **social proof** and **asking the merchant**.

---

## 5. HTTP API the judge calls

Base: `https://<host>/v1/*`. JSON UTF-8. Stateful (in-memory OK; no restart during test).

| Endpoint | Role | Latency |
|---|---|---|
| `GET /v1/healthz` | Liveness + `contexts_loaded` counts | 2s |
| `GET /v1/metadata` | Team / model / approach | 2s |
| `POST /v1/context` | Push/replace a context by `(scope, context_id, version)` | 5s |
| `POST /v1/tick` | Wake-up; bot may emit up to 20 proactive `actions[]` | 10–30s |
| `POST /v1/reply` | Merchant/customer reply → `{action: send\|wait\|end, ...}` | 10–30s |
| `POST /v1/teardown` | Optional; wipe state after test | — |

**`/v1/context` versioning:** higher `version` replaces atomically. Same or lower version → **409** `{accepted: false, reason: "stale_version", current_version}`. Invalid scope → **400**.

**`/v1/tick`:** `available_triggers` is a hint. Empty `actions` is valid (restraint rewarded). New `conversation_id` for new threads; never reuse a conv id on tick (use `/v1/reply` to continue). One action per `(merchant_id, conversation_id)` per tick.

**`/v1/reply` actions:**

- `send` — next message (`body`, `cta`, `rationale`)
- `wait` — `{wait_seconds, rationale}`
- `end` — graceful exit (`rationale`)

---

## 6. Judge lifecycle

1. **Warmup (−15 min):** healthz + metadata; push 5 categories + 50 merchants + 200 customers + 0 triggers; recount healthz.
2. **Test window (60 simulated min, 5-min ticks):** push incremental contexts → tick → for each action, sub-LLM plays merchant/customer → `/v1/reply` up to 5 turns.
3. **Adaptive injection (the twist):** new digest items (version bump), updated performance, 15 new triggers, 5 mid-test customer+recall pairs. Bots that incorporate new context score higher; bots that hallucinate score lowest.
4. **Replay (top 10):** auto-reply hell (same canned text 4×), intent transition ("ok let's do it" → action not qualification), hostile/off-topic.
5. **Score:** 5 dimensions × 0–10 = 50; + adaptation bonus; + replay; − operational penalties (timeouts, healthz, malformed, empty body, verbatim repeat).

---

## 7. Scoring rubric (0–10 each, total 50)

| Dimension | Judge looks for |
|---|---|
| **Specificity** | Verifiable fact from contexts (number, date, headline, source, peer stat). Penalty for generic "10% off" / "increase sales". |
| **Category fit** | Voice, vocabulary, offer format. Dentists = clinical-peer, not retail-promo. |
| **Merchant fit** | This merchant's numbers, offers, history, **owner first name**, language pref. |
| **Trigger relevance** | Why *now* is obvious. Not a generic profile nudge. |
| **Engagement compulsion** | Would a real merchant reply? ≥1 lever + clear last-line CTA. |

**Anti-patterns (penalized):** generic % off when service+price exists; multiple CTAs; buried CTA; promo hype in clinical verticals; hallucinated citations/competitors; long preambles; re-introducing; ignoring language; verbatim repeats; copying case-study body text (similarity check).

**Open extra-credit:** auto-reply vs real reply; intent-handoff (yes → action immediately); 24h cadence planning; per-turn language detection; knowing when to stop (not-interested or 3 unanswered).

---

## 8. Gold-standard *shape* (do not copy wording)

Patterns that score 9–10:

1. Source citation when claiming research/compliance.
2. Numbers from contexts (or computed from them), never invented.
3. Owner first name when present.
4. One low-friction next step as the last sentence.
5. Customer-facing: honor language + relationship state.
6. Domain vocab used correctly (`covers`, `fluoride varnish`, `sub-potency`, `ad spend`).
7. **Judgment, not templating** — e.g. Saturday IPL → *don't* push a match-night dine-in promo (covers −12% in restaurant digest).
8. Rationale matches the actual message.
9. Meaningful `conversation_id` (`conv_priya_recall_2026_11`).

**Case-study traps (do not copy invented facts):**

- "22 of 240 chronic-Rx customers" — 240 is in Apollo aggregate; **22 is not**. Offer to filter the list instead.
- "complimentary fluoride" — not in Meera's active offer. Use `Dental Cleaning @ ₹299` only.
- "₹1,420 (₹240 saved)" and a fake phone number — not in Sharma refill payload.
- Invented HIIT class Tue/Thu 6:30pm for Rashmi — not in PowerHouse offers. Use real offer `3 FREE Trial Classes` + weekday-evening preference.

---

## 9. Dataset (same for every participant)

```
dataset/
  categories/{dentists,salons,restaurants,gyms,pharmacies}.json   # full CategoryContexts
  merchants_seed.json   # 10 merchants (2/category) — generator expands to 50
  customers_seed.json   # 15 customers — expands to 200
  triggers_seed.json    # 25 triggers — expands to 100
  generate_dataset.py   # deterministic seed 20260426 → expanded/ + test_pairs.json (30)
```

Judge will also push **unseen** contexts mid-test. Composer must be data-driven, not hardcoded to the 25 seeds.

Seed merchants worth knowing: Meera (dentist Delhi), Bharat (dentist Mumbai, renewal+dip), Studio11 Lakshmi (salon Hyd), Glamour Anjali (salon Pune, expired), SK Pizza Suresh (Delhi, IPL+BOGO), Mylari Suresh (BLR thali), PowerHouse Karthik (HSR gym, seasonal dip), Zen Yoga Padma (Chennai), Apollo Ramesh (Jaipur pharmacy), Sunrise Vikas (Lucknow, unverified GBP).

---

## 10. Multi-turn behavior the judge will probe

**Auto-reply:** canned "Thank you for contacting… Our team will respond shortly." Same text 3+ times = auto-reply. Try once (or wait), then exit. `judge_simulator.py` sends the same canned text on **different** `conversation_id`s (`conv_auto_1` … `conv_auto_4`) — detect from **message content**, and track per merchant across conversations.

**Intent transition:** "Ok, let's do it. What's next?" → deliver the artifact / next action. Do **not** ask another qualifying question. Keywords that must appear in action-mode: draft / sending / here / confirm / proceed / next. Avoid: "would you", "do you", "can you tell", "what if", "how about".

**Hostile / opt-out:** "Stop messaging me. This is useless spam." → `end` (optional one-line apology). Suppress that merchant.

**Off-topic:** GST filing etc. → politely decline, redirect to original trigger.

**Knowing when to stop:** explicit not-interested; 3 unanswered nudges; auto-reply 3×.

---

## 11. Deliverables

Required:

1. `bot.py` — `compose(category, merchant, trigger, customer) -> dict` **and** the FastAPI app (`uvicorn bot:app --host 0.0.0.0 --port 8080`).
2. `submission.jsonl` — 30 lines, one per canonical test pair.
3. `README.md` — ≤1 page: approach, tradeoffs, missing context that would have helped.

Optional (tiebreaker): `conversation_handlers.py` → `respond(state, merchant_message)`.

Local check: `python judge_simulator.py` against `BOT_URL=http://localhost:8080`.

---

## 12. Implementation decisions for this submission

1. **Deterministic fact-driven composer as primary.** Extracts a fact sheet from the 4 contexts; dispatches by `trigger.kind`; generic fallback for unknown/injected kinds. No invented numbers.
2. **Optional LLM polish** only if `LLM_API_KEY` is set — temperature 0, facts-only prompt, hard timeout, fall back to deterministic. Default path works with zero API cost and is replay-stable.
3. **Kind-specific judgment** where category digest supports it (Saturday IPL → skip dine-in promo; April gym dip → reframe as seasonal, save ad spend).
4. **Conversation FSM** in `/v1/reply`: auto-reply / opt-out / commit / off-topic / engaged follow-up. Merchant-level auto-reply counter so simulator's split conversation ids still detect the pattern.
5. **Suppression + consent + expiry** gates on tick. Skip customer sends without matching consent scope. Cap 20 actions. One new conversation per merchant+trigger.
6. **Template params** always filled on first outbound (24h session window). No URLs. Post-compose validation strips taboos/repeats.

---

## 13. Ethics / privacy

Synthetic dataset, no real PII. Do not scrape magicpin/Google. Do not send merchant/customer payloads to non-LLM external APIs. Wipe state on teardown.
