"""Optional multi-turn handler (challenge brief §7.4)."""

from __future__ import annotations

from typing import Any

from vera.conversation import respond_stateless


def respond(state: dict[str, Any], merchant_message: str) -> dict:
    """Given conversation state + the merchant's latest message, produce the reply."""
    return respond_stateless(state, merchant_message)
