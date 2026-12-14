"""FastAPI app exposing the judge contract: /v1/context, /v1/tick, /v1/reply, /v1/healthz, /v1/metadata, /v1/teardown."""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import time
from datetime import datetime, timezone
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from . import conversation as convo
from .composer import compose_async
from .llm import llm
from .store import SCOPES, parse_ts, store

log = logging.getLogger("vera")
logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))

app = FastAPI(title="Vera bot", version="1.0.0")

TICK_BUDGET_S = float(os.getenv("TICK_BUDGET_S", "9"))
MAX_ACTIONS = 20
# festivals further out than this are not worth a proactive send yet
FESTIVAL_HORIZON_DAYS = 60


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


# ------------------------------------------------------------------ health + metadata
@app.api_route("/", methods=["GET", "HEAD"])
async def root():
    return {"service": "Vera merchant engagement bot", "status": "ok",
            "endpoints": ["GET /v1/healthz", "GET /v1/metadata", "POST /v1/context", "POST /v1/tick", "POST /v1/reply", "POST /v1/teardown"]}


# HEAD is accepted too: uptime monitors (e.g. UptimeRobot free) probe with HEAD requests
@app.api_route("/v1/healthz", methods=["GET", "HEAD"])
async def healthz():
    return {"status": "ok", "uptime_seconds": int(time.time() - store.started), "contexts_loaded": store.counts()}


@app.get("/v1/metadata")
async def metadata():
    return {
        "team_name": os.getenv("TEAM_NAME", "Vera Plus"),
        "team_members": [m.strip() for m in os.getenv("TEAM_MEMBERS", "Abhijeet").split(",")],
        "model": llm.describe(),
        "approach": "fact-sheet grounded composer: per-trigger-kind playbooks + deterministic fact-only templates, optional LLM rewrite "
                    "gated by a fabrication/taboo/language validator; rule-first multi-turn state machine (auto-reply, intent, opt-out, off-topic)",
        "contact_email": os.getenv("CONTACT_EMAIL", ""),
        "version": "1.0.0",
        "submitted_at": os.getenv("SUBMITTED_AT", "2026-12-14T00:00:00Z"),
    }


# ------------------------------------------------------------------ context
@app.post("/v1/context")
async def push_context(request: Request):
    try:
        body = await request.json()
    except Exception:
        return JSONResponse(status_code=400, content={"accepted": False, "reason": "invalid_json", "details": "body is not JSON"})
    scope, cid, version, payload = body.get("scope"), body.get("context_id"), body.get("version"), body.get("payload")
    if scope not in SCOPES:
        return JSONResponse(status_code=400, content={"accepted": False, "reason": "invalid_scope", "details": f"scope must be one of {SCOPES}"})
    if not isinstance(cid, str) or not cid or not isinstance(payload, dict):
        return JSONResponse(status_code=400, content={"accepted": False, "reason": "invalid_payload", "details": "context_id (str) and payload (object) required"})
    try:
        version = int(version)
    except (TypeError, ValueError):
        return JSONResponse(status_code=400, content={"accepted": False, "reason": "invalid_version", "details": "version must be an integer"})
    ok, current = store.put_context(scope, cid, version, payload)
    if not ok:
        return JSONResponse(status_code=409, content={"accepted": False, "reason": "stale_version", "current_version": current})
    return {"accepted": True, "ack_id": f"ack_{cid}_v{version}", "stored_at": now_iso()}


@app.post("/v1/teardown")
async def teardown():
    store.reset()
    return {"ok": True, "wiped_at": now_iso()}


# ------------------------------------------------------------------ tick
def _skip_reason(trg: dict, merchant: dict | None, category: dict | None, customer: dict | None) -> str | None:
    if not merchant or not category:
        return "missing merchant/category context"
    if store.mstate(merchant["merchant_id"]).opted_out:
        return "merchant opted out"
    sk = trg.get("suppression_key")
    if sk and sk in store.sent_suppression:
        return "already sent (suppression_key)"
    if trg.get("scope") == "customer":
        if not customer:
            return "customer context not loaded"
        consent = customer.get("consent") or {}
        prefs = customer.get("preferences") or {}
        if not consent.get("scope") or prefs.get("reminder_opt_in") is False:
            return "customer has no outreach consent"
    pl = trg.get("payload") or {}
    if trg.get("kind") == "festival_upcoming":
        rel = pl.get("category_relevance")
        if rel and merchant.get("category_slug") not in rel:
            return "festival not relevant to this category"
    open_convs = store.open_unanswered(merchant["merchant_id"], trg.get("customer_id") if trg.get("scope") == "customer" else None)
    if open_convs and int(trg.get("urgency") or 0) < 4:
        return "recipient already has an unanswered open conversation (anti-spam)"
    return None


def _conv_id(trg: dict) -> str:
    mid = (trg.get("merchant_id") or "m")[:24]
    who = f"_{trg['customer_id'][:16]}" if trg.get("customer_id") else ""
    h = hashlib.sha1((trg.get("suppression_key") or trg.get("id", "")).encode()).hexdigest()[:6]
    return f"conv_{mid}{who}_{trg.get('kind', 'x')}_{h}"


@app.post("/v1/tick")
async def tick(request: Request):
    try:
        body = await request.json()
    except Exception:
        body = {}
    now = parse_ts(body.get("now"))
    ids = body.get("available_triggers") or []

    candidates = []
    for tid in ids:
        trg = store.get("trigger", tid)
        if not trg:
            continue
        merchant = store.get("merchant", trg.get("merchant_id"))
        category = store.category_for(merchant)
        customer = store.get("customer", trg.get("customer_id"))
        reason = _skip_reason(trg, merchant, category, customer)
        if reason:
            log.info("tick skip %s: %s", tid, reason)
            continue
        candidates.append((tid, trg, merchant, category, customer))

    # rank: urgency desc, then soonest expiry; one action per recipient per tick
    candidates.sort(key=lambda c: (-int(c[1].get("urgency") or 0), str(c[1].get("expires_at") or "")))
    chosen, recipients = [], set()
    for c in candidates:
        rk = (c[1].get("merchant_id"), c[1].get("customer_id") if c[1].get("scope") == "customer" else None)
        if rk in recipients:
            continue
        recipients.add(rk)
        chosen.append(c)
        if len(chosen) >= MAX_ACTIONS:
            break

    async def one(tid, trg, merchant, category, customer):
        cust = customer if trg.get("scope") == "customer" else None
        conv_id = _conv_id(trg)
        prev = store.conversations[conv_id].bot_bodies if conv_id in store.conversations else None
        msg = await compose_async(category, merchant, trg, cust, today=now.date(), previous_bodies=prev, budget_s=TICK_BUDGET_S - 1)
        return tid, trg, conv_id, msg

    started = time.time()
    try:
        results = await asyncio.wait_for(asyncio.gather(*(one(*c) for c in chosen), return_exceptions=True), timeout=TICK_BUDGET_S + 3)
    except asyncio.TimeoutError:
        results = []
    actions: list[dict[str, Any]] = []
    for r in results:
        if isinstance(r, Exception):
            log.exception("compose failed", exc_info=r)
            continue
        tid, trg, conv_id, msg = r
        conv = store.conversation(conv_id, trg.get("merchant_id"), trg.get("customer_id") if trg.get("scope") == "customer" else None)
        conv.trigger_id, conv.kind, conv.send_as = tid, trg.get("kind"), msg["send_as"]
        conv.started_at = now
        conv.turns.append({"from": "bot", "body": msg["body"]})
        conv.last_cta = msg["cta"]
        store.sent_suppression.add(msg["suppression_key"])
        actions.append({
            "conversation_id": conv_id,
            "merchant_id": trg.get("merchant_id"),
            "customer_id": conv.customer_id,
            "send_as": msg["send_as"],
            "trigger_id": tid,
            "template_name": msg["template_name"],
            "template_params": msg["template_params"],
            "body": msg["body"],
            "cta": msg["cta"],
            "suppression_key": msg["suppression_key"],
            "rationale": msg["rationale"],
        })
    log.info("tick: %d available, %d candidates, %d actions in %.2fs", len(ids), len(candidates), len(actions), time.time() - started)
    return {"actions": actions}


# ------------------------------------------------------------------ reply
@app.post("/v1/reply")
async def reply(request: Request):
    try:
        body = await request.json()
    except Exception:
        return JSONResponse(status_code=400, content={"error": "invalid_json"})
    conv_id = body.get("conversation_id") or f"conv_adhoc_{body.get('merchant_id', 'unknown')}"
    conv = store.conversation(conv_id, body.get("merchant_id"), body.get("customer_id"))
    if not conv.merchant_id and body.get("merchant_id"):
        conv.merchant_id = body["merchant_id"]
    try:
        return await asyncio.wait_for(
            convo.respond(store, conv, str(body.get("message") or ""), body.get("from_role") or "merchant"), timeout=12)
    except asyncio.TimeoutError:
        return {"action": "wait", "wait_seconds": 600, "rationale": "Internal timeout composing reply; backing off briefly."}
