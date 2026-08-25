"""In-memory context + conversation store.

Keyed by (scope, context_id). Higher version replaces; same/lower is stale.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional


VALID_SCOPES = {"category", "merchant", "customer", "trigger"}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def parse_dt(value: Any) -> Optional[datetime]:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if not isinstance(value, str):
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


@dataclass
class StoredContext:
    scope: str
    context_id: str
    version: int
    payload: dict[str, Any]
    delivered_at: str


@dataclass
class Conversation:
    conversation_id: str
    merchant_id: str
    customer_id: Optional[str] = None
    trigger_id: Optional[str] = None
    send_as: str = "vera"
    kind: str = ""
    suppression_key: str = ""
    turns: list[dict[str, Any]] = field(default_factory=list)
    last_body: str = ""
    last_cta: str = ""
    bodies_sent: list[str] = field(default_factory=list)
    auto_reply_count: int = 0
    hostile_count: int = 0
    unanswered: int = 0
    ended: bool = False
    ended_reason: str = ""
    waiting_until: Optional[datetime] = None
    original: dict[str, Any] = field(default_factory=dict)
    artifact_delivered: bool = False
    commit_seen: bool = False


class Store:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.contexts: dict[tuple[str, str], StoredContext] = {}
        self.conversations: dict[str, Conversation] = {}
        self.suppressions: set[str] = set()
        self.merchant_optout: dict[str, datetime] = {}
        self.merchant_auto_replies: dict[str, int] = {}
        self.tick_sent: dict[str, set[str]] = {}  # now_iso -> conversation_ids already used this tick
        self.merchant_bodies: dict[str, list[str]] = {}  # merchant_id -> bodies already sent
        self.started_at = utcnow()

    def uptime_seconds(self) -> int:
        return int((utcnow() - self.started_at).total_seconds())

    def counts(self) -> dict[str, int]:
        with self._lock:
            out = {"category": 0, "merchant": 0, "customer": 0, "trigger": 0}
            for (scope, _), _ctx in self.contexts.items():
                if scope in out:
                    out[scope] += 1
            return out

    def put(
        self,
        scope: str,
        context_id: str,
        version: int,
        payload: dict[str, Any],
        delivered_at: str,
    ) -> tuple[str, Optional[StoredContext]]:
        """Returns ('ok', stored) | ('noop', current) | ('stale', current) | ('bad_scope', None).

        Per the testing brief, (context_id, version) is idempotent: re-posting the same
        version is a no-op, and only a lower version is a stale-version conflict.
        """
        if scope not in VALID_SCOPES:
            return "bad_scope", None
        key = (scope, context_id)
        with self._lock:
            cur = self.contexts.get(key)
            if cur is not None:
                if version == cur.version:
                    return "noop", cur
                if version < cur.version:
                    return "stale", cur
            stored = StoredContext(
                scope=scope,
                context_id=context_id,
                version=version,
                payload=payload if isinstance(payload, dict) else {},
                delivered_at=delivered_at,
            )
            self.contexts[key] = stored
            return "ok", stored

    def get(self, scope: str, context_id: Optional[str]) -> Optional[dict[str, Any]]:
        if not context_id:
            return None
        with self._lock:
            stored = self.contexts.get((scope, context_id))
            return stored.payload if stored else None

    def get_version(self, scope: str, context_id: str) -> Optional[int]:
        with self._lock:
            stored = self.contexts.get((scope, context_id))
            return stored.version if stored else None

    def find_merchant(self, merchant_id: Optional[str]) -> Optional[dict[str, Any]]:
        if not merchant_id:
            return None
        payload = self.get("merchant", merchant_id)
        if payload:
            return payload
        with self._lock:
            for (scope, cid), stored in self.contexts.items():
                if scope != "merchant":
                    continue
                if stored.payload.get("merchant_id") == merchant_id or cid == merchant_id:
                    return stored.payload
        return None

    def find_customer(self, customer_id: Optional[str]) -> Optional[dict[str, Any]]:
        if not customer_id:
            return None
        payload = self.get("customer", customer_id)
        if payload:
            return payload
        with self._lock:
            for (scope, cid), stored in self.contexts.items():
                if scope != "customer":
                    continue
                if stored.payload.get("customer_id") == customer_id or cid == customer_id:
                    return stored.payload
        return None

    def find_trigger(self, trigger_id: Optional[str]) -> Optional[dict[str, Any]]:
        if not trigger_id:
            return None
        payload = self.get("trigger", trigger_id)
        if payload:
            return payload
        with self._lock:
            for (scope, cid), stored in self.contexts.items():
                if scope != "trigger":
                    continue
                if stored.payload.get("id") == trigger_id or cid == trigger_id:
                    return stored.payload
        return None

    def find_category(self, slug: Optional[str]) -> Optional[dict[str, Any]]:
        if not slug:
            return None
        payload = self.get("category", slug)
        if payload:
            return payload
        with self._lock:
            for (scope, cid), stored in self.contexts.items():
                if scope != "category":
                    continue
                if stored.payload.get("slug") == slug or cid == slug:
                    return stored.payload
        return None

    def all_triggers(self) -> list[tuple[str, dict[str, Any]]]:
        with self._lock:
            out = []
            for (scope, cid), stored in self.contexts.items():
                if scope == "trigger":
                    out.append((cid, stored.payload))
            return out

    def is_suppressed(self, key: Optional[str]) -> bool:
        if not key:
            return False
        with self._lock:
            return key in self.suppressions

    def suppress(self, key: Optional[str]) -> None:
        if not key:
            return
        with self._lock:
            self.suppressions.add(key)

    def is_opted_out(self, merchant_id: Optional[str], now: Optional[datetime] = None) -> bool:
        if not merchant_id:
            return False
        now = now or utcnow()
        with self._lock:
            until = self.merchant_optout.get(merchant_id)
            return until is not None and until > now

    def opt_out(self, merchant_id: Optional[str], days: int = 30) -> None:
        if not merchant_id:
            return
        from datetime import timedelta

        with self._lock:
            self.merchant_optout[merchant_id] = utcnow() + timedelta(days=days)

    def clear_opt_out(self, merchant_id: Optional[str]) -> None:
        if not merchant_id:
            return
        with self._lock:
            self.merchant_optout.pop(merchant_id, None)

    def reset_auto_replies(self, merchant_id: Optional[str]) -> None:
        if not merchant_id:
            return
        with self._lock:
            self.merchant_auto_replies.pop(merchant_id, None)

    def bump_auto_reply(self, merchant_id: Optional[str]) -> int:
        if not merchant_id:
            return 1
        with self._lock:
            n = self.merchant_auto_replies.get(merchant_id, 0) + 1
            self.merchant_auto_replies[merchant_id] = n
            return n

    def sent_to_merchant(self, merchant_id: Optional[str], body: str) -> bool:
        """Whether this merchant has already received this exact text."""
        if not merchant_id or not body:
            return False
        with self._lock:
            return body in self.merchant_bodies.get(merchant_id, ())

    def remember_body(self, merchant_id: Optional[str], body: str) -> None:
        if not merchant_id or not body:
            return
        with self._lock:
            self.merchant_bodies.setdefault(merchant_id, []).append(body)

    def auto_reply_count(self, merchant_id: Optional[str]) -> int:
        if not merchant_id:
            return 0
        with self._lock:
            return self.merchant_auto_replies.get(merchant_id, 0)

    def get_or_create_conversation(
        self,
        conversation_id: str,
        merchant_id: str,
        customer_id: Optional[str] = None,
    ) -> Conversation:
        with self._lock:
            conv = self.conversations.get(conversation_id)
            if conv is None:
                conv = Conversation(
                    conversation_id=conversation_id,
                    merchant_id=merchant_id,
                    customer_id=customer_id,
                )
                self.conversations[conversation_id] = conv
            return conv

    def get_conversation(self, conversation_id: str) -> Optional[Conversation]:
        with self._lock:
            return self.conversations.get(conversation_id)

    def save_conversation(self, conv: Conversation) -> None:
        with self._lock:
            self.conversations[conv.conversation_id] = conv

    def drop_conversations(self, merchant_id: str, customer_id: Optional[str], kind: str) -> None:
        """Forget prior threads so the playground can reopen the same scenario."""
        with self._lock:
            drop = [
                cid
                for cid, conv in self.conversations.items()
                if conv.merchant_id == merchant_id
                and conv.kind == kind
                and (conv.customer_id or None) == (customer_id or None)
            ]
            for cid in drop:
                self.conversations.pop(cid, None)

    def reset(self) -> None:
        with self._lock:
            self.contexts.clear()
            self.conversations.clear()
            self.suppressions.clear()
            self.merchant_optout.clear()
            self.merchant_auto_replies.clear()
            self.merchant_bodies.clear()
            self.tick_sent.clear()
            self.started_at = utcnow()
