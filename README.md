# Vera Composer — magicpin AI Challenge

WhatsApp merchant assistant. Every outbound is `compose(category, merchant, trigger, customer?)`. Same engine for Vera→merchant and merchant→customer (`send_as`).

## Approach

1. **Fact sheet, then copy.** Pull only values in the four JSON payloads (plus dates derived from them). No invented prices, citations, competitor names, phone numbers, or headcounts.
2. **Kind dispatch, with fallbacks that refuse to bluff.** Known `trigger.kind` values have a handler (research digest, Saturday IPL judgment, seasonal gym dip, recall, refill, …). Guards catch the rest, which matters because 75 of the 100 dataset triggers carry a `{"placeholder": true}` payload. A bare payload, a category mismatch (refill reminder from a gym), or unsupportable specifics (no festival name, a "spike" over falling numbers) all compose from merchant state instead of asserting an event the context can't show. Merchant analytics never route to a customer.
3. **HTTP contract.** Stateful FastAPI: `POST /v1/context` (higher version replaces, same version is an idempotent no-op, lower is 409), `POST /v1/tick` (urgency-ranked, suppression, consent, expiry, ≤20 actions, one merchant-facing message per merchant per tick), `POST /v1/reply`, `GET /v1/healthz|metadata`, `POST /v1/teardown`. First outbound fills template params for the 24h window. No URLs in body. A tick spends at most 18s on LLM polish and composes the rest deterministically, so it never trips the 30s timeout.
4. **Conversation FSM** (`conversation_handlers.py` + `/v1/reply`). Auto-reply → one owner flag, wait, end. Commit ("ok let's do it") → action mode, no re-qualifying. Opt-out → end + 30-day suppression of proactive sends. Abuse without a withdrawal request → de-escalate to one line, stay on the trigger, offer STOP, leave after a second. Off-topic → decline and redirect. Closing for auto-replies or abuse is a backoff, so a genuine human message reopens the thread; an opt-out does not.
5. **Groq polish, not Groq-as-source-of-truth.** Deterministic draft first, then Groq rewrites wording at `temperature=0` using only that fact pack. Missing key or API failure → send the draft. Model on the free Developer plan: **`openai/gpt-oss-20b`** (1k RPD, real chat model, fast enough for the 30s judge budget).

## Decisions and tradeoffs

| Decision | Why | Cost |
|---|---|---|
| Fact sheet + kind handlers, not one mega-prompt | Stops fabrication; stays under 30s even with Groq down | Less literary variety on brand-new kinds |
| Draft first, LLM second | The judge injects unseen digest/perf mid-test; the draft already holds those facts and polish cannot add new ones | Two-step latency when Groq is up |
| `openai/gpt-oss-20b` on the free tier | 120b risks the timeout; Compound's 250 RPD can be burnt inside one judge window; guard models aren't chat models | Weaker Hindi mix than a larger model |
| Rules for auto-reply / commit / opt-out, LLM only on engaged turns | Control flow must be predictable and must never depend on an API being up | Engaged turns read more naturally than control-flow turns |
| Say less rather than guess | The rubric punishes invented numbers harder than a plainer message | Bare triggers get a merchant-state message instead of a dramatic one |
| Service+price over "% off", owner first name, one last-line CTA | Specificity, merchant fit, compulsion | Hindi-English is light-touch, not full translation |
| In-memory store | Allowed by the brief; no restart during the window | State dies with the process |

Social proof and "ask the merchant" fire wherever peer stats or a curious-ask kind exist — the two levers production Vera underuses.

## Additional context that would have helped most

1. A real per-merchant **slot calendar**. Recall copy can only use `payload.available_slots`, so past slots get dropped and the CTA degrades to "send a window".
2. A consented **affected-customer count** on supply recalls, instead of us declining to size the impact.
3. **Send provenance** on historical Vera turns, so a prior send is never repeated.
4. Confirmation that `dataset/generate_dataset.py` is the expander magicpin runs — `submission.jsonl` is built from its `test_pairs.json`, so `test_id`s only line up if the seed matches.
5. Trigger payloads for the generated triggers. 75 of 100 are `{"placeholder": true}`, so most messages are composed from merchant state rather than the event.

## Run

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
# .env: LLM_PROVIDER=groq  GROQ_API_KEY=...  LLM_MODEL=openai/gpt-oss-20b
uvicorn bot:app --host 0.0.0.0 --port 8080
python test_local.py                  # contract + conversation-flow tests, no LLM needed
python generate_submission.py         # rebuilds submission.jsonl from test_pairs.json
# optional scoring: BOT_URL=http://localhost:8080 python judge_simulator.py
```
