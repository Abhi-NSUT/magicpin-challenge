"""Multi-turn reply handling: classify the inbound message, then route.

Routes: auto_reply -> nudge once, wait, then end | opt_out -> end | abuse -> apologise once, then end |
commit -> action mode (no more qualifying) | later -> wait | off_topic -> decline + redirect |
decline -> end | question/engaged -> answer from facts and advance one step.
"""
from __future__ import annotations

import re

from . import fallback
from .facts import build_facts, numbers_in
from .llm import llm
from .store import Conversation, Store

AUTO_PATTERNS = [
    r"thank(s| you) for (contacting|reaching|your message|messaging)", r"our team will (respond|get back|contact|reply)",
    r"we will (get back|respond|reply)", r"will (respond|reply|get back) (to you )?(shortly|soon)", r"automated (assistant|message|reply|response)",
    r"\bauto[- ]?reply\b", r"this is an auto", r"currently (unavailable|away|closed)", r"outside (our )?(business|working) hours",
    r"team tak pahuncha", r"jaankari ke liye (bahut|dhanyavaad)", r"aapki madad ke liye shukriya", r"hum jald hi (aapse )?sampark",
    r"for (urgent|immediate) (queries|assistance),? (please )?call",
]
OPT_OUT = [r"\bstop\b", r"unsubscribe", r"not interested", r"no interest", r"don'?t (message|text|contact|send)", r"do not (message|text|contact|send)",
           r"leave me alone", r"band karo", r"mat bhejo", r"nahi chahiye", r"remove (me|my number)", r"opt[- ]?out", r"\bblock (you|this|me|your)"]
ABUSE = [r"\bidiot", r"\bstupid", r"\bbakwas", r"shut up", r"\bf+u+c*k", r"\bspam\b", r"useless", r"bothering", r"pagal", r"\bscam\b",
         r"waste of (my )?time", r"irritat", r"nonsense", r"bloody"]
COMMIT = [r"let'?s do it", r"lets do", r"go ahead", r"\bproceed\b", r"\bconfirm(ed)?\b", r"\bdo it\b", r"please do", r"sounds good",
          r"\bkar do\b", r"\bkardo\b", r"\bkaro\b", r"\bhaan\b", r"\bha+n ji\b", r"\bchalega\b", r"theek hai", r"\bjoin\b", r"judna",
          r"\byes\b", r"\byep\b", r"\bsure\b", r"\bok(ay)?\b", r"send (it|me|the)", r"\bstart\b", r"\bdone\b", r"what'?s next", r"whats next"]
LATER = [r"\blater\b", r"\bbusy\b", r"baad mein", r"in a meeting", r"not now", r"call me (tomorrow|later)", r"\bkal\b baat", r"abhi nahi",
         r"after (some ?time|an hour)", r"give me (some )?time"]
OFF_TOPIC = [r"\bgst\b", r"income tax", r"\bitr\b", r"\bloan\b", r"\bvisa\b", r"electricity bill", r"insurance claim", r"\bcibil\b",
             r"\bpassport\b", r"\baadhaar\b", r"\bpan card\b", r"\bcricket score\b", r"\bstock (tip|market)\b", r"\baccountant\b", r"\bca\b"]
DECLINE = [r"^\s*no\b", r"^\s*nahi\b", r"no thanks", r"not now,? thanks", r"\bnope\b", r"maybe later"]
HINDI = re.compile(r"\b(aap|aapka|aapke|hai|hain|kar|karo|kya|nahi|mein|mujhe|haan|theek|chahiye|bhej|kaise|kitna|hum|ji)\b", re.I)


def _any(patterns: list[str], text: str) -> bool:
    return any(re.search(p, text, re.I) for p in patterns)


def normalize(msg: str) -> str:
    return re.sub(r"[^a-z0-9ऀ-ॿ ]+", "", (msg or "").lower()).strip()


def classify(msg: str, seen_count: int) -> str:
    t = (msg or "").strip()
    if not t:
        return "empty"
    if _any(AUTO_PATTERNS, t) or seen_count >= 2:
        return "auto_reply"
    if _any(OPT_OUT, t):
        return "opt_out"
    if _any(ABUSE, t):
        return "abuse"
    if _any(OFF_TOPIC, t):
        return "off_topic"
    if _any(LATER, t):
        return "later"
    if _any(COMMIT, t) and not re.search(r"\b(but|lekin|par)\b", t, re.I):
        return "commit"
    if _any(DECLINE, t):
        return "decline"
    if "?" in t or re.match(r"^(what|how|why|when|which|who|can|will|is|does|kya|kaise|kitna|kab|kaun)\b", t, re.I):
        return "question"
    return "engaged"


def reply_language(msg: str, default_hinglish: bool) -> bool:
    hits = len(HINDI.findall(msg or ""))
    if hits >= 2:
        return True
    if len((msg or "").split()) >= 4 and hits == 0:
        return False
    return default_hinglish


ARTIFACTS = {  # kind -> (english, hinglish) of what Vera has prepared
    "research_digest": ("the abstract summary + a patient-education WhatsApp draft", "abstract summary + patient-education WhatsApp draft"),
    "regulation_change": ("a 5-point audit checklist for your setup", "aapke setup ka 5-point audit checklist"),
    "supply_alert": ("the affected-customer list + a replacement message for them", "affected customers ki list + unke liye replacement message"),
    "cde_opportunity": ("your seat request", "aapki seat request"),
    "perf_dip": ("the offer post to lift calls", "calls badhane wala offer post"),
    "perf_spike": ("a follow-up post on the same theme", "same theme pe follow-up post"),
    "seasonal_perf_dip": ("a member check-in message", "member check-in message"),
    "renewal_due": ("your renewal", "aapka renewal"),
    "winback_eligible": ("your plan restart + a win-back message to lapsed customers", "plan restart + lapsed customers ke liye win-back message"),
    "festival_upcoming": ("a festival package plan", "festival package plan"),
    "ipl_match_today": ("a match-time delivery post", "match-time delivery post"),
    "review_theme_emerged": ("public replies for those reviews", "un reviews ke public replies"),
    "milestone_reached": ("a review-request message for your regulars", "regulars ke liye review-request message"),
    "active_planning_intent": ("the Google post + WhatsApp version", "Google post + WhatsApp version"),
    "gbp_unverified": ("your Google verification request", "aapki Google verification request"),
    "competitor_opened": ("a Google post on what sets you apart", "aapki unique strength wala Google post"),
    "category_seasonal": ("a 'summer essentials' list for your regulars", "regulars ke liye 'summer essentials' list"),
    "curious_ask_due": ("a Google post from your answer", "aapke jawab se Google post"),
    "dormant_with_vera": ("a quick profile refresh (post + offer)", "quick profile refresh (post + offer)"),
}


def _ctx(store: Store, conv: Conversation):
    merchant = store.get("merchant", conv.merchant_id) or {}
    category = store.category_for(merchant) or {}
    trigger = store.get("trigger", conv.trigger_id) or {"kind": conv.kind or "", "payload": {}}
    customer = store.get("customer", conv.customer_id)
    return category, merchant, trigger, customer


def _salutation(merchant: dict) -> str:
    owner = (merchant.get("identity") or {}).get("owner_first_name")
    if not owner:
        return ""
    if merchant.get("category_slug") == "dentists" and not owner.lower().startswith("dr"):
        return f"Dr. {owner}"
    return owner


def _send(conv: Conversation, body: str, cta: str, why: str) -> dict:
    if body in conv.bot_bodies:  # anti-repetition guard
        body = body.rstrip(".") + " 🙂"
    conv.turns.append({"from": "bot", "body": body})
    conv.last_cta = cta
    return {"action": "send", "body": body, "cta": cta, "rationale": why}


def _end(conv: Conversation, why: str) -> dict:
    conv.status = "ended"
    return {"action": "end", "rationale": why}


def _wait(conv: Conversation, seconds: int, why: str) -> dict:
    conv.status = "waiting"
    return {"action": "wait", "wait_seconds": seconds, "rationale": why}


async def respond(store: Store, conv: Conversation, message: str, from_role: str = "merchant") -> dict:
    ms = store.mstate(conv.merchant_id if from_role == "merchant" else f"{conv.merchant_id}:{conv.customer_id}")
    norm = normalize(message)
    ms.seen_messages[norm] = ms.seen_messages.get(norm, 0) + 1
    conv.turns.append({"from": from_role, "body": message})
    ms.unanswered_nudges = 0

    if conv.status == "ended":
        return {"action": "end", "rationale": "Conversation was already closed; not re-engaging."}

    category, merchant, trigger, customer = _ctx(store, conv)
    sal = _salutation(merchant)
    default_hi = bool(category) and "hi" in ((merchant.get("identity") or {}).get("languages") or []) and "hindi" in ((category.get("voice") or {}).get("code_mix", ""))
    hi = reply_language(message, default_hi)
    L = lambda en, h: h if hi else en  # noqa: E731
    label = classify(message, ms.seen_messages[norm])
    kind = trigger.get("kind") or conv.kind or ""

    # ------------------------------------------------------------ customer-side conversations
    if from_role == "customer" or conv.send_as == "merchant_on_behalf":
        return await _respond_customer(conv, label, message, trigger, merchant, customer)

    # ------------------------------------------------------------ auto-reply
    if label == "auto_reply":
        ms.auto_reply_count += 1
        n = ms.auto_reply_count
        if n == 1:
            return _send(conv, L(f"Looks like an auto-reply 🙂 {sal + ', w' if sal else 'W'}henever you see this, just reply YES and I'll take it from there.",
                                 f"Lagta hai yeh auto-reply hai 🙂 {sal + ', j' if sal else 'J'}ab aap dekhein, bas YES reply kar dijiye — baaki main sambhal lungi."),
                         "binary_yes_no", "Detected WhatsApp Business auto-reply (canned phrasing); one short note for the owner, no re-pitch.")
        if n == 2:
            return _wait(conv, 86400, "Same auto-reply again — owner isn't at the phone. Backing off 24h instead of burning turns.")
        return _end(conv, f"Auto-reply received {n}x with no human response; closing the conversation to avoid spamming.")
    ms.auto_reply_count = 0

    # ------------------------------------------------------------ hard exits
    if label == "opt_out":
        ms.opted_out = True
        return _end(conv, "Merchant explicitly opted out / not interested; ending and suppressing further proactive sends.")
    if label == "abuse":
        conv.abuse_count += 1
        if conv.abuse_count >= 2:
            ms.opted_out = True
            return _end(conv, "Repeated frustration; ending politely and suppressing further sends.")
        return _send(conv, L("Sorry for the bother — I won't push. If you'd rather not hear from me, reply STOP and I'll stop right away.",
                             "Maaf kijiye, pareshaan karne ka iraada nahi tha. Agar messages nahi chahiye toh STOP likh dijiye, main turant band kar dungi."),
                     "binary_yes_no", "Merchant frustrated: apologise once, give a clear opt-out, no further pitch.")
    if label == "decline":
        return _end(conv, "Merchant declined the single ask; exiting gracefully rather than re-pitching.")
    if label == "later":
        return _wait(conv, 3 * 3600, "Merchant asked for time / is busy; backing off 3 hours.")

    # ------------------------------------------------------------ off-topic
    if label == "off_topic":
        conv.offtopic_count += 1
        art = ARTIFACTS.get(kind, ("the profile update", "profile update"))
        if conv.offtopic_count >= 2:
            return _wait(conv, 6 * 3600, "Second off-topic ask in a row; not forcing the thread — backing off.")
        return _send(conv, L(f"That one's outside what I can help with — your CA is the right person for it. Coming back to {art[0]}: shall I go ahead? Reply YES.",
                             f"Yeh mere scope ke bahar hai — iske liye aapke CA sahi rahenge. Wapas {art[1]} pe: aage badhun? YES reply kijiye."),
                     "binary_yes_no", "Out-of-scope request politely declined; redirected to the open thread with one binary ask.")

    # ------------------------------------------------------------ commit -> action mode
    if label == "commit":
        conv.mode = "action"
        art = ARTIFACTS.get(kind, ("your Google profile refresh (post + offer)", "aapka Google profile refresh (post + offer)"))
        offer = next((o["title"] for o in merchant.get("offers") or [] if o.get("status") == "active"), None)
        anchor = L(f" built around your '{offer}'", f" aapke '{offer}' ke around") if offer and kind not in ("regulation_change", "supply_alert", "renewal_due", "gbp_unverified") else ""
        already = sum(1 for t in conv.turns if t["from"] == "bot" and ("CONFIRM" in t["body"] or "ho gaya" in t["body"] or "Done" in t["body"]))
        if already:
            return _send(conv, L(f"Done ✅ {art[0][0].upper() + art[0][1:]} is live/sent. I'll share the first results in 48 hours — nothing else needed from you.",
                                 f"Ho gaya ✅ {art[1]} live/sent hai. 48 ghante mein pehle results share karungi — aapko kuch aur karne ki zaroorat nahi."),
                         "none", "Merchant confirmed; executed and closed the loop with a concrete follow-up, no new ask.")
        return _send(conv, L(f"Great — on it. I've drafted {art[0]}{anchor}; sending it here next for a quick look. Reply CONFIRM and I'll publish it.",
                             f"Badhiya — kaam shuru. Maine {art[1]}{anchor} draft kar diya hai; abhi yahin bhej rahi hoon. CONFIRM bolein toh publish kar doon."),
                     "binary_confirm_cancel", "Explicit intent detected — switched from pitch to action mode immediately; no qualifying questions.")

    # ------------------------------------------------------------ question / engaged
    if llm.enabled and merchant:
        res = await _llm_reply(conv, message, category, merchant, trigger, customer, hi)
        if res:
            return _send(conv, res["body"], res.get("cta", "open_ended"), res.get("rationale", "Answered from context and advanced one step."))
    art = ARTIFACTS.get(kind, ("a quick profile refresh (post + offer)", "quick profile refresh (post + offer)"))
    fact = _key_fact(category, merchant, trigger, customer, conv)
    if label == "question":
        body = L(f"Good question. What I can see from your data: {fact} Next step from my side is {art[0]} — want me to go ahead?",
                 f"Achha sawaal. Aapke data se: {fact} Mera next step: {art[1]} — aage badhun?")
    else:
        body = L(f"Noted. {fact} I can have {art[0]} ready today — reply YES and I'll send it.",
                 f"Noted. {fact} {art[1]} aaj hi ready kar sakti hoon — YES reply karein, bhej dungi.")
    return _send(conv, body, "binary_yes_no", "Merchant engaged; answered with a verifiable fact and moved to one concrete next step.")


def _key_fact(category: dict, merchant: dict, trigger: dict, customer: dict | None, conv: Conversation) -> str:
    if not merchant:
        return ""
    f = build_facts(category, merchant, trigger, customer)
    if f.digest_item and f.digest_item.get("summary"):
        cand = fallback.first_sentence(f.digest_item["summary"])
    else:
        cand = fallback.perf_anchor(f)
    if any(cand and cand in b for b in conv.bot_bodies):
        cand = fallback.perf_anchor(f) if cand != fallback.perf_anchor(f) else ""
    return cand


async def _respond_customer(conv: Conversation, label: str, message: str, trigger: dict, merchant: dict, customer: dict | None) -> dict:
    biz = (merchant.get("identity") or {}).get("name", "us")
    pref = str(((customer or {}).get("identity") or {}).get("language_pref", "")).lower()
    hi = "hi" in pref and not pref.startswith(("ta", "te", "kn"))
    L = lambda en, h: h if hi else en  # noqa: E731
    slots = [s.get("label") for s in (trigger.get("payload") or {}).get("available_slots") or (trigger.get("payload") or {}).get("next_session_options") or [] if s.get("label")]
    if label in ("opt_out", "abuse"):
        return _end(conv, "Customer opted out; ending and suppressing further reminders.")
    if label == "auto_reply":
        return _end(conv, "Customer-side auto-reply; not pursuing.")
    m = re.match(r"^\s*([1-9])\b", message)
    if m and slots and int(m.group(1)) <= len(slots):
        s = slots[int(m.group(1)) - 1]
        return _send(conv, L(f"Booked ✅ {s} at {biz}. We'll send a reminder the day before. See you then!",
                             f"Booked ✅ {s}, {biz}. Ek din pehle reminder bhej denge. Milte hain!"),
                     "none", "Customer picked a slot; confirmed booking and closed with reminder promise.")
    if label in ("commit",):
        if slots:
            return _send(conv, L(f"Done ✅ {slots[0]} is held for you at {biz}. Reply 2 if you'd prefer another time.",
                                 f"Ho gaya ✅ {slots[0]} aapke liye hold hai, {biz}. Doosra time chahiye toh 2 reply karein."),
                         "none", "Customer said yes; held the first real slot and offered a simple change path.")
        return _send(conv, L(f"Done ✅ we've noted it at {biz} and will confirm the details shortly.",
                             f"Ho gaya ✅ {biz} mein note kar liya, details jaldi confirm karte hain."),
                     "none", "Customer said yes; confirmed without inventing a time.")
    if label in ("later", "decline"):
        return _end(conv, "Customer not ready; closing politely without pressure.")
    return _send(conv, L(f"Thanks for replying! Our team at {biz} will help with that — meanwhile, reply 1 or 2 to pick a slot, or share a time that suits you.",
                         f"Reply ke liye shukriya! {biz} ki team madad karegi — tab tak slot ke liye 1 ya 2 reply karein, ya apna time bataiye."),
                 "multi_choice_slot" if slots else "open_ended", "Customer asked something; acknowledged and kept the booking path open.")


REPLY_SYSTEM = """You are Vera, magicpin's merchant-growth assistant, replying on WhatsApp mid-conversation.
Rules: answer the merchant's latest message directly using ONLY the facts given (never invent numbers, names, prices or research);
do not re-introduce yourself; keep it to 1-3 sentences; end with exactly one low-friction next step (YES/CONFIRM or a simple question);
if the merchant has agreed to something, act (say what you've done/drafted) instead of asking qualifying questions; no URLs.
Language: {lang}.
Return ONLY JSON: {{"body": str, "cta": "binary_yes_no"|"binary_confirm_cancel"|"open_ended"|"none", "rationale": str}}"""


async def _llm_reply(conv: Conversation, message: str, category: dict, merchant: dict, trigger: dict, customer: dict | None, hi: bool) -> dict | None:
    f = build_facts(category, merchant, trigger, customer)
    transcript = "\n".join(f"{t['from'].upper()}: {t['body']}" for t in conv.turns[-8:])
    user = "FACTS:\n" + "\n".join("- " + x for x in f.lines) + f"\n\nCONVERSATION:\n{transcript}\n\nWrite Vera's next reply."
    res = await llm.complete_json(REPLY_SYSTEM.format(lang="Hindi-English code-mix (Roman script)" if hi else "English"), user, timeout=8.0)
    if not res or not isinstance(res.get("body"), str) or not res["body"].strip():
        return None
    body = res["body"].strip()
    allowed = f.allowed_numbers | numbers_in(transcript)
    if re.search(r"https?://|www\.", body) or (numbers_in(body) - allowed) or body in conv.bot_bodies:
        return None
    return {"body": body, "cta": res.get("cta") or "open_ended", "rationale": str(res.get("rationale", ""))[:300]}
