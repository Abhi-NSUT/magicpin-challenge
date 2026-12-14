"""In-memory state: versioned contexts, conversations, suppression, per-merchant flags."""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

SCOPES = ("category", "merchant", "customer", "trigger")


def parse_ts(s: str | None) -> datetime:
    if not s:
        return datetime.now(timezone.utc)
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return datetime.now(timezone.utc)


@dataclass
class Conversation:
    id: str
    merchant_id: str | None
    customer_id: str | None = None
    trigger_id: str | None = None
    kind: str | None = None
    send_as: str = "vera"
    started_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    turns: list[dict] = field(default_factory=list)          # {"from": "bot"|"merchant"|"customer", "body": str}
    status: str = "open"                                      # open | waiting | ended
    last_cta: str | None = None
    acked: bool = False                                      # re-confirmation after execution acknowledged once
    mode: str = "pitch"                                       # pitch | action
    abuse_count: int = 0
    offtopic_count: int = 0

    @property
    def bot_bodies(self) -> list[str]:
        return [t["body"] for t in self.turns if t["from"] == "bot"]

    @property
    def has_reply(self) -> bool:
        return any(t["from"] != "bot" for t in self.turns)


@dataclass
class MerchantState:
    auto_reply_count: int = 0
    seen_messages: dict[str, int] = field(default_factory=dict)  # normalized text -> count
    opted_out: bool = False
    unanswered_nudges: int = 0


class Store:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.started = time.time()
        self.reset()

    def reset(self) -> None:
        with getattr(self, "lock", threading.RLock()):
            self.contexts: dict[tuple[str, str], dict[str, Any]] = {}
            self.conversations: dict[str, Conversation] = {}
            self.sent_suppression: set[str] = set()
            self.merchants: dict[str, MerchantState] = {}

    # ------------------------------------------------------------ contexts
    def put_context(self, scope: str, cid: str, version: int, payload: dict) -> tuple[bool, int | None]:
        with self.lock:
            cur = self.contexts.get((scope, cid))
            if cur and cur["version"] == version and cur["payload"] == payload:
                return True, None  # idempotent re-post of the same version: no-op
            if cur and cur["version"] >= version:
                return False, cur["version"]
            self.contexts[(scope, cid)] = {"version": version, "payload": payload}
            return True, None

    def get(self, scope: str, cid: str | None) -> dict | None:
        if not cid:
            return None
        c = self.contexts.get((scope, cid))
        return c["payload"] if c else None

    def counts(self) -> dict[str, int]:
        out = {s: 0 for s in SCOPES}
        for (scope, _) in list(self.contexts):
            out[scope] = out.get(scope, 0) + 1
        return out

    def category_for(self, merchant: dict | None) -> dict | None:
        if not merchant:
            return None
        return self.get("category", merchant.get("category_slug"))

    # ------------------------------------------------------------ merchants / conversations
    def mstate(self, merchant_id: str | None) -> MerchantState:
        key = merchant_id or "_unknown"
        with self.lock:
            return self.merchants.setdefault(key, MerchantState())

    def conversation(self, conv_id: str, merchant_id: str | None = None, customer_id: str | None = None) -> Conversation:
        with self.lock:
            c = self.conversations.get(conv_id)
            if c is None:
                c = Conversation(id=conv_id, merchant_id=merchant_id, customer_id=customer_id,
                                 send_as="merchant_on_behalf" if customer_id else "vera")
                self.conversations[conv_id] = c
            return c

    def open_unanswered(self, merchant_id: str, customer_id: str | None) -> list[Conversation]:
        return [c for c in self.conversations.values()
                if c.merchant_id == merchant_id and c.customer_id == customer_id
                and c.status != "ended" and not c.has_reply]


store = Store()
