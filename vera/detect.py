"""Auto-reply, opt-out, commit-intent, and off-topic detectors."""

from __future__ import annotations

import re
from typing import Optional

_AUTO = [
    r"thank you for contacting",
    r"thanks for (contacting|reaching out|getting in touch)",
    r"our team will (respond|get back|reach out|contact you)",
    r"we will (get back|respond|revert) shortly",
    r"aapki jaankari ke liye",
    r"aapki madad ke liye shukriya",
    r"hamari team tak pahuncha",
    r"automated assistant",
    r"this is an auto[- ]?(reply|response|message)",
    r"auto[- ]?reply",
    r"out of office",
    r"currently unavailable",
    r"we'll get back to you",
    r"we are currently closed",
    r"office hours are",
]

# Explicit withdrawal: the merchant is asking to not be contacted. "stop wasting my
# time" is excluded — that is frustration with this message, not a request to stop.
_OPT_OUT = [
    r"\bstop\b(?!\s+(?:wast|bother))",
    r"stop (?:messaging|texting|contacting|sending)",
    r"not interested",
    r"don'?t (message|text|contact|send)",
    r"do not (message|text|contact|send)",
    r"unsubscribe",
    r"\bspam\b",
    r"band karo",
    r"mat bhejo",
    r"leave me alone",
    r"remove me",
    r"opt[- ]?out",
]

# Abuse or frustration without a withdrawal request. The merchant is still talking, so
# the right move is to de-escalate and stay on-mission — not to close the thread.
_HOSTILE = [
    r"\buseless\b",
    r"wast(?:e|ing) (?:my )?time",
    r"bothering",
    r"\bnonsense\b",
    r"\brubbish\b",
    r"bakwas",
    r"\bfaltu\b",
    r"shut up",
    r"\bstupid\b",
    r"\bidiot\b",
    r"\brubbish\b",
]

_COMMIT = [
    r"\byes\b",
    r"\byeah\b",
    r"\byep\b",
    r"\bsure\b",
    r"ok(ay)?[,.\s]+let'?s do",
    r"let'?s do it",
    r"lets do it",
    r"go ahead",
    r"what'?s next",
    r"send (it|the|me|now)",
    r"please send",
    r"\bconfirm\b",
    r"\bhaan\b",
    r"\bhaa?n\b",
    r"kar do",
    r"kar dena",
    r"do it",
    r"proceed",
    r"go for it",
    r"sounds good",
    r"theek hai",
    r"thik hai",
    r"draft (it|the)",
]

_OFF_TOPIC = [
    r"\bgst\b",
    r"\bitr\b",
    r"income tax",
    r"\btds\b",
    r"chartered accountant",
    r"\bca filing\b",
    r"file my (gst|tax|itr)",
    r"accounting software",
    r"payroll",
    r"pf payment",
    r"udyam",
]

_QUESTION = [
    r"\?",
    r"\bhow (do|can|to|much|many|long)\b",
    r"\bwhat (is|are|would|should|does)\b",
    r"\bcan you\b",
    r"\bkya\b",
    r"\bkitna\b",
]


def _match_any(patterns: list[str], text: str) -> bool:
    for p in patterns:
        if re.search(p, text, flags=re.IGNORECASE):
            return True
    return False


def normalize(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip()).lower()


def is_auto_reply(message: str, previous: Optional[str] = None, repeat_count: int = 0) -> bool:
    text = normalize(message)
    if not text:
        return False
    if _match_any(_AUTO, text):
        return True
    # A canned auto-responder does not agree, refuse, or ask questions. Without this the
    # repetition heuristics below misread an impatient owner repeating "ok let's do it".
    if _match_any(_COMMIT, text) or _match_any(_OPT_OUT, text) or _match_any(_QUESTION, message or ""):
        return False
    if previous and normalize(previous) == text and len(text) > 20:
        return True
    if repeat_count >= 2:
        return True
    return False


def is_opt_out(message: str) -> bool:
    return _match_any(_OPT_OUT, normalize(message))


def is_hostile(message: str) -> bool:
    """Abuse with no withdrawal request. An explicit opt-out takes precedence."""
    text = normalize(message)
    if is_opt_out(text):
        return False
    return _match_any(_HOSTILE, text)


def is_commit(message: str) -> bool:
    text = normalize(message)
    if is_opt_out(text):
        return False
    return _match_any(_COMMIT, text)


def is_off_topic(message: str) -> bool:
    return _match_any(_OFF_TOPIC, normalize(message))


def looks_like_question(message: str) -> bool:
    return _match_any(_QUESTION, message or "")


def language_hint(message: str) -> str:
    """Crude per-turn language hint: 'hi', 'en', or 'mix'."""
    text = message or ""
    devanagari = len(re.findall(r"[\u0900-\u097F]", text))
    latin = len(re.findall(r"[A-Za-z]", text))
    hinglish_tokens = [
        "hai", "kya", "nahi", "nahin", "chahiye", "karo", "bhejo",
        "theek", "thik", "accha", "acha", "haan", "mat", "apna",
        "mujhe", "mera", "kitna", "kab",
    ]
    hi_latn = sum(1 for t in hinglish_tokens if re.search(rf"\b{t}\b", text, re.I))
    if devanagari > 8 or (devanagari > 0 and latin == 0):
        return "hi"
    if hi_latn >= 2 and latin > 0:
        return "mix"
    if hi_latn >= 1 and latin > 0:
        return "mix"
    return "en"
