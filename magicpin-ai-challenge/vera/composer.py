"""compose(category, merchant, trigger, customer) -> message dict.

Pipeline: facts -> deterministic draft (always) -> optional LLM rewrite ->
validator -> one repair retry -> fall back to the deterministic draft.
"""
from __future__ import annotations

import asyncio
import json
from datetime import date

from . import fallback
from .facts import Facts, build_facts
from .llm import llm
from .playbooks import guidance
from .validator import VALID_CTAS, validate

SYSTEM = """You write WhatsApp messages for Vera, magicpin's merchant-growth assistant in India.
You get a FACT SHEET and must write ONE message. Hard rules:
1. Use ONLY facts from the fact sheet. Every number, date, name, price, source and offer must appear there. Never invent competitors, research, offers, slots or statistics.
2. Merchant-facing: open by addressing the owner exactly as given (e.g. "Dr. Meera," / "Suresh,"). No preamble, no "I hope you're well", no self-introduction.
   Customer-facing (send_as merchant_on_behalf): greet the customer by name, speak as the merchant's business.
3. Say WHY NOW in the first sentence — the trigger is the reason for the message.
4. Voice must match the category (dentists = clinical peer; salons = warm practical; restaurants = fellow operator; gyms = coach; pharmacies = precise, trustworthy). Avoid the category's taboo words. No hype, no ALL CAPS, no "AMAZING".
5. Prefer service+price ("Haircut @ ₹99") over percentage discounts.
6. Exactly ONE call to action and it must be the LAST sentence. Binary YES/CONFIRM for actions; an open question for curiosity asks; numbered slot choice allowed for customer bookings.
7. Language: if the language is hinglish, write natural Hindi-English code-mix in Roman script (e.g. "Aapke 124 high-risk patients ke liye relevant hai"). If hindi_roman, mostly Hindi in Roman script. Otherwise English.
   Keep professional/category terms in English (e.g. IOPA, caries, recall interval, covers, AOV, PT sessions, schedule H) — Hindi only for the connecting phrases, so the message still sounds like an expert peer.
10. Decision quality: pick the ONE signal that should drive this message (usually the trigger's), plus at most ONE supporting fact. Do not list every number you have.
11. Social proof is welcome but ONLY from the peer benchmark line (e.g. "similar dentists nearby average 3% CTR"); never invent counts of other merchants.
9. Use 1-2 terms from the category vocabulary and match the category's tone examples. Gyms: coach-like and energising, not transactional.
8. No URLs. Keep it under ~450 characters, 2-4 sentences. Use judgment: if the trigger is weak or mistimed, say so honestly and suggest the smarter move.
Return ONLY JSON: {"body": str, "cta": one of ["binary_yes_no","binary_confirm_cancel","open_ended","multi_choice_slot","none"], "rationale": str (1-2 sentences: which facts + which engagement lever and why)}"""


def _user_prompt(f: Facts, draft: dict, errors: list[str] | None = None) -> str:
    customer_facing = fallback.is_customer_facing(f)
    lang = f.cust_lang if customer_facing else f.lang
    parts = [
        "FACT SHEET:", *[f"- {line}" for line in f.lines],
        "",
        f"AUDIENCE: {'customer (send_as=merchant_on_behalf)' if customer_facing else 'merchant owner (send_as=vera)'}; write in: {lang}.",
        f"TABOO WORDS: {f.taboos}",
        f"PLAYBOOK for '{f.kind}': {guidance(f.kind)}",
        "",
        "A safe baseline draft (factually correct; beat it on specificity, voice and pull — do not copy it verbatim):",
        json.dumps({"body": draft["body"], "cta": draft["cta"]}, ensure_ascii=False),
    ]
    if errors:
        parts += ["", "Your previous attempt was REJECTED for: " + "; ".join(errors) + ". Fix these."]
    return "\n".join(parts)


async def compose_async(category: dict, merchant: dict, trigger: dict, customer: dict | None = None,
                        today: date | None = None, previous_bodies: list[str] | None = None,
                        budget_s: float = 9.0) -> dict:
    f = build_facts(category, merchant, trigger, customer, today=today)
    draft = fallback.build(f)
    out = dict(draft)
    out["rationale"] = draft["rationale"]
    out["composer"] = "template"

    if llm.enabled:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + budget_s
        errors: list[str] | None = None
        for _attempt in range(2):
            remaining = deadline - loop.time()
            if remaining < 2.0:
                break
            res = await llm.complete_json(SYSTEM, _user_prompt(f, draft, errors), timeout=min(remaining, 8.0))
            if not res or not isinstance(res.get("body"), str):
                errors = ["response was not valid JSON with a body"]
                continue
            cand = {"body": res["body"].strip(), "cta": res.get("cta") if res.get("cta") in VALID_CTAS else draft["cta"]}
            errors = validate(cand, f, previous_bodies)
            if not errors:
                out.update(cand)
                out["rationale"] = str(res.get("rationale") or draft["rationale"])[:400]
                out["composer"] = "llm"
                out["template_params"] = draft["template_params"][:1] + [cand["body"]]
                break

    if previous_bodies and out["body"] in previous_bodies:
        out["body"] = out["body"] + (" (Follow-up)" if not f.hinglish else " (Follow-up)")
    out["suppression_key"] = trigger.get("suppression_key") or f"{trigger.get('kind')}:{merchant.get('merchant_id')}"
    return out


def compose(category: dict, merchant: dict, trigger: dict, customer: dict | None = None) -> dict:
    """Sync entry point required by the challenge (bot.compose)."""
    res = asyncio.run(compose_async(category, merchant, trigger, customer))
    return {k: res[k] for k in ("body", "cta", "send_as", "suppression_key", "rationale")} | {
        "template_name": res["template_name"], "template_params": res["template_params"]}
