"""Optional multi-turn handler (challenge brief §7.4).

respond(state, merchant_message) -> {"action": "send"|"wait"|"end", ...}

`state` is a dict: {"conversation_id", "merchant_id", "customer_id"?, "trigger_id"?, "from_role"?,
"turns"?: [{"from": "bot"|"merchant"|"customer", "body": str}], and optionally the raw contexts
"category", "merchant", "trigger", "customer"}. The HTTP service uses the same logic via /v1/reply.
"""
from __future__ import annotations

import asyncio

from vera.conversation import respond as _respond
from vera.store import Store

_store = Store()


def respond(state: dict, merchant_message: str) -> dict:
    for scope in ("category", "merchant", "customer", "trigger"):
        ctx = state.get(scope)
        if isinstance(ctx, dict):
            cid = ctx.get("slug") if scope == "category" else ctx.get(f"{scope}_id") or ctx.get("id")
            if cid:
                _store.put_context(scope, cid, 10**9, ctx)
    conv = _store.conversation(state.get("conversation_id", "conv_local"), state.get("merchant_id"), state.get("customer_id"))
    conv.trigger_id = state.get("trigger_id") or (state.get("trigger") or {}).get("id") or conv.trigger_id
    conv.kind = (state.get("trigger") or {}).get("kind") or conv.kind
    if not conv.turns and state.get("turns"):
        conv.turns = list(state["turns"])
    return asyncio.run(_respond(_store, conv, merchant_message, state.get("from_role", "merchant")))
