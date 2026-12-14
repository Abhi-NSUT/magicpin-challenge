"""Multi-turn reply handling: classify the inbound message, then route.

Routes: auto_reply -> nudge once, wait, then end | opt_out -> end | abuse -> apologise once, then end |
commit -> action mode (no more qualifying) | later -> wait | off_topic -> decline + redirect |
decline -> end | question/engaged -> answer from facts and advance one step.
"""
from __future__ import annotations

import re

from . import drafts, fallback
from .facts import Facts, build_facts, humanize, merchant_language, num, numbers_in
from .llm import llm
from .store import Conversation, Store

AUTO_PATTERNS = [
    r"thank(s| you) for (contacting|reaching|your message|messaging)", r"our team will (respond|get back|contact|reply)",
    r"we will (get back|respond|reply)", r"will (respond|reply|get back) (to you )?(shortly|soon)", r"automated (assistant|message|reply|response)",
    r"this is an auto(mated)? (reply|message|response)", r"currently (unavailable|away|closed)", r"outside (our )?(business|working) hours",
    r"team tak pahuncha", r"jaankari ke liye (bahut|dhanyavaad)", r"aapki madad ke liye shukriya", r"hum jald hi (aapse )?sampark",
    r"for (urgent|immediate) (queries|assistance),? (please )?call",
]
OPT_OUT = [r"^\W*stop\W*$", r"\bstop (messag|text|send|contact|spamm|bother|this)", r"\bplease stop\b", r"\bstop it\b", r"unsubscribe", r"not interested", r"no interest", r"don'?t (message|text|contact|send)", r"do not (message|text|contact|send)",
           r"leave me alone", r"band karo", r"mat bhejo", r"nahi chahiye", r"remove (me|my number)", r"opt[- ]?out", r"\bblock (you|this|me|your)"]
ABUSE = [r"\bidiot", r"\bstupid", r"\bbakwas", r"shut up", r"\bf+u+c*k", r"\bspam\b", r"useless", r"bothering", r"pagal", r"\bscam\b",
         r"waste of (my )?time", r"irritat", r"nonsense", r"bloody"]
COMMIT = [r"\bbhej (do|de|dijiye|dena)\b", r"\bkar (lete|lo|dijiye|dena)\b", r"\bstart kar", r"\bchalo\b", r"\bbilkul\b", r"^\W*(looks|sounds) (fine|good|great|perfect)", r"\bperfect\b", r"\bapproved?\b", r"sahi hai", r"\bbadhiya\b", r"let'?s do it", r"lets do", r"go ahead", r"\bproceed\b", r"\bconfirm(ed)?\b", r"\bdo it\b", r"please do", r"sounds good",
          r"\bkar do\b", r"\bkardo\b", r"\bkaro\b", r"\bhaan\b", r"\bha+n ji\b", r"\bchalega\b", r"theek hai", r"\bjoin\b", r"judna",
          r"\byes\b", r"\byep\b", r"\bsure\b", r"\bok(ay)?\b", r"send (it|me|the)", r"\bstart\b", r"\bdone\b", r"what'?s next", r"whats next"]
LATER = [r"\blater\b", r"\bbusy\b", r"baad mein", r"in a meeting", r"not now", r"call me (tomorrow|later)", r"\bkal\b baat", r"abhi nahi",
         r"after (some ?time|an hour)", r"give me (some )?time"]
OFF_TOPIC = [r"\bgst\b", r"income tax", r"\bitr\b", r"\bloan\b", r"\bvisa\b", r"electricity bill", r"insurance claim", r"\bcibil\b",
             r"\bpassport\b", r"\baadhaar\b", r"\bpan card\b", r"\bcricket score\b", r"\bstock (tip|market)\b", r"\baccountant\b", r"\bca\b"]
THANKS = re.compile(r"^\s*((ok(ay)?|great|cool|perfect|super|nice|good|achha|accha)[\s,!.]*)?(thanks|thank you|thx|ty|shukriya|dhanyavaad|dhanyawad)( (so much|a lot|ji))?[\s!.🙏👍]*$", re.I)
SHOW = [r"what (would|will|does) (it|this|that|the [\w ]+?) look like", r"\bshow me\b", r"send (me )?(the )?draft", r"share (the )?draft",
        r"\bdikhao\b", r"kaisa dikhega", r"\bsee the draft\b"]
EFFORT = re.compile(r"\b(setup|time dena|how (much|long) time|kitna time|time lagega|roz manage|manage karne|take (a lot of |much )?(my )?time|time lagega|kitna time|effort|mehnat|busy|how long)\b", re.I)
AUTOQ = re.compile(r"(automatic|auto[- ]?publish|one by one|ek[- ]ek|ek saath|all at once|khud (click|bhej|karna)|myself|mere phone se|manually)", re.I)
WHENQ = re.compile(r"\b(kab tak|kab se|kab hoga|how soon|by when|when will)\b", re.I)
NOTIFYQ = re.compile(r"(kaise pata|pata kaise|notification|replies? aa|response aa|how (will|do) i know|track (it|the)|results? kab)", re.I)
ELSEQ = re.compile(r"(kuch aur karna|aur kuch|anything else|abhi ke liye ho gaya|is that all|bas itna)", re.I)
RATINGQ = re.compile(r"\b(rating|stars?)\b", re.I)
WHYQ = re.compile(r"^\s*(why|kyun|kyon)\b|\bwhy (should|would|skip|not)\b", re.I)
WHATDO = re.compile(r"(kaise (work|kaam) kar(ega|egi|ta)|how (would|will) (it|this) work|what (exactly )?(would|will|do|can) you (do|actually do)|how (does|will) (it|this|that) work|what happens (next|after|now)|then what|kya karoge|kya karna (hoga|padega)|aage kya)", re.I)
RECAP = re.compile(r"(what were you saying|what was (it|this|that) about|what (is|was) (the|your) (offer|point|idea)|remind me|kya keh rahe|kya bol rahe|kya baat thi|phir se batao)", re.I)
PERFQ = re.compile(r"\b(views|calls|ctr|performance|numbers|how am i doing|kaisa chal)\b", re.I)
DETAIL = re.compile(r"\b(abstract|exactly|details?|explain|more about|tell me more|what does it say|kya likha|samjhao|source|study|research)\b", re.I)
COST = re.compile(r"\b(cost|price|charges?|fees?|paid|pay|paisa|paise|kharcha|lagega kya|kitna (lagega|padega|hoga|dena)|kitne (ka|paise|rupay?e?))\b", re.I)
OBJECTION = re.compile(r"\b(usually|already (doing|do|have)|not sure|was working|were working|working for me|always full|don'?t think|doubt|pata nahi|zaroorat nahi)\b", re.I)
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
    if _any(LATER, t) and not ("?" in t or EFFORT.search(t) and re.search(r"\b(will|would|does|how|kitna)\b", t, re.I)):
        return "later"
    if THANKS.match(t) or (re.search(r"\b(thanks|thank (you|u)|shukriya|dhanyavaad)\b", t, re.I) and "?" not in t
                           and not _any(COMMIT, re.sub(r"(?i)\b(thanks|thank (you|u)|so much|badhiya|sahi hai|ok)\b", "", t))):
        return "thanks"
    if _any(SHOW, t):
        return "show"
    if _any(COMMIT, t) and not re.search(r"\b(not sure|unsure|don'?t know|pata nahi|hmm+|no|mat)\b", t, re.I):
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
        lab = classify(message, ms.seen_messages[norm])
        if not (conv.mode == "closed_by_merchant" and lab in ("question", "off_topic", "commit", "show", "engaged")):
            return {"action": "end", "rationale": "Conversation was already closed; not re-engaging."}
        conv.status, conv.mode, ms.opted_out = "open", "pitch", False  # merchant re-opened the thread themselves

    category, merchant, trigger, customer = _ctx(store, conv)
    sal = _salutation(merchant)
    default_hi = bool(category and merchant) and merchant_language(merchant, category) == "hinglish"
    recent = " ".join([t["body"] for t in conv.turns if t["from"] == from_role][-3:])
    hi = reply_language(message, reply_language(recent, default_hi))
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
        conv.mode = "closed_by_merchant"
        return _end(conv, "Merchant explicitly opted out / not interested; ending and suppressing further proactive sends.")
    if label == "abuse":
        conv.abuse_count += 1
        if conv.abuse_count >= 2:
            ms.opted_out = True
            conv.mode = "closed_by_merchant"
            return _end(conv, "Repeated frustration; ending politely and suppressing further sends.")
        return _send(conv, L("Sorry for the bother — I won't push. If you'd rather not hear from me, reply STOP and I'll stop right away.",
                             "Maaf kijiye, pareshaan karne ka iraada nahi tha. Agar messages nahi chahiye toh STOP likh dijiye, main turant band kar dungi."),
                     "binary_yes_no", "Merchant frustrated: apologise once, give a clear opt-out, no further pitch.")
    if label == "decline":
        return _end(conv, "Merchant declined the single ask; exiting gracefully rather than re-pitching.")
    if label == "later" and conv.mode == "done":
        return _end(conv, "Work is done and the merchant is signing off; closing the loop.")
    if label == "later":
        return _wait(conv, 3 * 3600, "Merchant asked for time / is busy; backing off 3 hours.")

    f = build_facts(category, merchant, trigger, customer) if merchant else None
    art = drafts.build_artifact(f) if f else drafts.Artifact("the profile update", "profile update", None, "it's done", "ho gaya")
    what = L(art.what_en, art.what_hi)

    # ------------------------------------------------------------ thanks / acknowledgement
    if label == "thanks":
        if conv.mode == "done":
            return _end(conv, "Merchant thanked after the work was done; closing the loop without another pitch.")
        return _wait(conv, 4 * 3600, "Merchant acknowledged without committing; giving space instead of re-pitching.")

    # ------------------------------------------------------------ off-topic
    if label == "off_topic":
        conv.offtopic_count += 1
        if conv.offtopic_count >= 2:
            return _wait(conv, 6 * 3600, "Second off-topic ask in a row; not forcing the thread — backing off.")
        tax = re.search(r"\b(gst|tax|itr|ca|accountant)\b", message, re.I)
        lead = L("That one's outside what I can help with — " + ("your CA is the right person for it. " if tax else "someone who handles that directly is better placed. "),
                 "Yeh mere scope ke bahar hai — " + ("iske liye aapke CA sahi rahenge. " if tax else "iske liye us kaam ke expert sahi rahenge. "))
        if conv.mode == "drafted":
            return _send(conv, lead + L(f"Back to {what}: the draft is ready — reply CONFIRM and I'll {art.verb} it.",
                                        f"Wapas {what} pe: draft ready hai — CONFIRM bolein toh {art.verb} kar doon."),
                         "binary_confirm_cancel", "Out-of-scope request declined; pointed back to the pending draft with one CONFIRM.")
        if conv.mode == "done":
            return _send(conv, lead + L(f"Your {art.what_en.removeprefix('the ').removeprefix('your ')} is already done, so nothing is pending from you.",
                                        f"Aapka {art.what_hi} ho chuka hai, aapki taraf se kuch pending nahi."),
                         "none", "Out-of-scope request declined; confirmed nothing pending.")
        return _send(conv, lead + L(f"Back to {what}: shall I go ahead? Reply YES.", f"Wapas {what} pe: aage badhun? YES reply kijiye."),
                     "binary_yes_no", "Out-of-scope request politely declined; redirected to the open thread with one binary ask.")

    # ------------------------------------------------------------ commit / show -> action mode
    if label == "commit" and conv.mode == "done" and "?" in message:
        label = "question"
    if label in ("commit", "show") and not (label == "show" and not art.draft):
        if conv.mode == "done":
            if not conv.acked:
                conv.acked = True
                return _send(conv, L("Already done ✅ — it's live. Nothing pending from your side.", "Ho chuka hai ✅ — live hai. Aapki taraf se kuch pending nahi."),
                             "none", "Merchant re-confirmed after execution; one short acknowledgement, no new ask.")
            return _end(conv, "Work already executed and acknowledged; closing without a new ask.")
        if label == "show" and conv.mode == "drafted":
            return _send(conv, L(f"That's the full draft above — happy to tweak anything. Reply CONFIRM and I'll {art.verb} it.",
                                 f"Upar wala hi poora draft hai — kuch badalna ho toh bataiye. CONFIRM bolein toh {art.verb} kar doon."),
                         "binary_confirm_cancel", "Merchant asked to see the draft again; pointed to it instead of repeating, one CONFIRM.")
        will_be_done = label == "commit" and (conv.mode == "drafted" or not art.draft)
        extra_parts = _answers(message, f, kind, conv, art, L, after_commit=True, done=will_be_done)
        if not extra_parts and "?" in message:
            extra_parts = [_honest(f, L)]
        extra = " ".join(extra_parts)
        extra = (" " + extra) if extra else ""
        if label == "commit" and (conv.mode == "drafted" or not art.draft):
            conv.mode = "done"
            return _send(conv, L(f"Done ✅ {art.done_en}.{extra} Nothing else needed from you.", f"Ho gaya ✅ {art.done_hi}.{extra} Aapko kuch aur karne ki zaroorat nahi."),
                         "none", "Merchant confirmed — executed immediately (answering their side question) and closed the loop, no new ask.")
        conv.mode = "drafted"
        return _send(conv, L(f"Here's the draft — {what}:\n{art.draft}\n{extra.strip() + chr(10) if extra else ''}Reply CONFIRM and I'll {art.verb} it today, or tell me what to change.",
                             f"Yeh raha draft — {what}:\n{art.draft}\n{extra.strip() + chr(10) if extra else ''}CONFIRM bolein toh aaj hi {art.verb} kar doon, ya bataiye kya badalna hai."),
                     "binary_confirm_cancel", "Merchant said yes — switched to action mode and handed over the finished artifact; one CONFIRM to publish.")

    # ------------------------------------------------------------ question / engaged
    if llm.enabled and merchant:
        res = await _llm_reply(conv, message, category, merchant, trigger, customer, hi)
        if res:
            return _send(conv, res["body"], res.get("cta", "open_ended"), res.get("rationale", "Answered from context and advanced one step."))
    if f and kind == "curious_ask_due" and label == "engaged" and conv.mode == "pitch" and len(message.split()) <= 12:
        conv.mode = "drafted"
        post = drafts.curious_post(f, _clean_answer(message))
        return _send(conv, L(f"Love it — here's a Google post from your answer:\n{post}\nReply CONFIRM and I'll publish it today.",
                             f"Badhiya — aapke jawab se Google post:\n{post}\nCONFIRM bolein toh aaj hi publish kar doon."),
                     "binary_confirm_cancel", "Merchant answered the curious ask; turned it straight into a ready post (reciprocity delivered).")
    if conv.mode == "drafted":
        nxt = L(f"Reply CONFIRM and I'll {art.verb} it.", f"CONFIRM bolein toh {art.verb} kar doon.")
        cta = "binary_confirm_cancel"
    elif conv.mode == "done":
        nxt, cta = "", "none"
    else:
        nxt = L(f"Want me to send you the draft of {what}?" if art.draft else f"Shall I go ahead with {what}? Reply YES.",
                f"{what} ka draft bhej doon?" if art.draft else f"{what} ke saath aage badhun? YES reply karein.")
        cta = "binary_yes_no"
    parts = _answers(message, f, kind, conv, art, L)
    if conv.mode == "drafted" and WHATDO.search(message):
        nxt = ""
    if not parts and f:
        if RECAP.search(message):
            opener = next((t["body"] for t in conv.turns if t["from"] == "bot"), "")
            sents = re.split(r"(?<=[.!?])\s+(?=[A-Z'\"])", opener)
            core = re.sub(r"^[^,]{1,30},\s*", "", " ".join(x for x in sents[:2] if "?" not in x).strip())
            parts = [L("Quick recap: ", "Short mein: ") + (core[0].upper() + core[1:] if core else "")]
        elif WHYQ.search(message) or OBJECTION.search(message) or label == "engaged":
            d = _detail(f, conv, full=bool(DETAIL.search(message)))
            parts = [d] if d else []
        elif label == "question":
            parts = [_honest(f, L)]
    ans = " ".join(x for x in parts if x)
    pre = L("Fair point — you know your business best. ", "Sahi baat — aap apna business sabse achha jaante hain. ") if OBJECTION.search(message) and ans else ""
    last_bot = next((t["body"] for t in reversed(conv.turns) if t["from"] == "bot"), "")
    if nxt and nxt[:25].lower() in last_bot.lower():
        nxt = L("Say the word and I'll share the draft." if art.draft and conv.mode == "pitch" else "", "Bolein toh draft bhej doon." if art.draft and conv.mode == "pitch" else "") \
            if conv.mode == "pitch" else ""
    if nxt:
        nxt = nxt[0].upper() + nxt[1:]
    body = f"{pre}{ans} {nxt}".strip()
    if not body:
        return _wait(conv, 4 * 3600, "Nothing new worth saying; giving the merchant space instead of filler.")
    return _send(conv, body, cta, "Answered the merchant's actual question from context (no invented facts) and kept one clear next step.")


def _answers(message: str, f, kind: str, conv: Conversation, art, L, after_commit: bool = False, done: bool = False) -> list[str]:
    """Answer every recognisable question in the message (merchants often bundle a yes with 1-2 questions)."""
    out: list[str] = []
    what = L(art.what_en, art.what_hi)
    if WHATDO.search(message) and not after_commit:
        if conv.mode == "drafted":
            out.append(L(f"Once you reply CONFIRM, I {art.verb} it — nothing else needed from you.", f"CONFIRM bolte hi main {art.verb} kar dungi — aapko kuch aur nahi karna."))
        elif conv.mode == "done":
            out.append(L("It's already done — nothing more needed from you.", "Yeh ho chuka hai — aapko kuch aur nahi karna."))
        else:
            out.append(L(f"Simple: I write {what} from your own details, show it to you here first, and nothing goes out until you reply CONFIRM.",
                         f"Simple hai: {what} main aapki details se likhungi, pehle yahin dikhaungi, aur aapke CONFIRM ke bina kuch nahi jayega."))
    done = done or conv.mode == "done"
    if WHENQ.search(message):
        out.append(L("It's already out." if done else "Today — the moment you reply CONFIRM.", "Ho chuka hai." if done else "Aaj hi — jaise hi aap CONFIRM bolenge."))
    if EFFORT.search(message) and done:
        out.append(L("It took none of your time — I handled the sending.", "Aapka koi time nahi laga — bhejne ka kaam maine sambhala."))
    elif EFFORT.search(message):
        out.append(L("Your time: almost none — I prepare it and handle the sending; you only read it and reply CONFIRM.",
                     "Aapka time: lagbhag zero — main taiyaar karke bhejne ka kaam bhi karungi; aapko bas padh ke CONFIRM bolna hai."))
    if AUTOQ.search(message) and done:
        out.append(L(f"No one-by-one sending from your phone — I {'sent' if art.verb == 'send' else 'published'} it in one go.",
                     f"Aapko phone se ek-ek ko nahi bhejna pada — maine ek saath {art.verb} kar diya."))
    elif AUTOQ.search(message):
        out.append(L(f"No one-by-one sending from your phone — once you CONFIRM, I {art.verb} it in one go.",
                     f"Aapko apne phone se ek-ek ko nahi bhejna — CONFIRM ke baad main ek saath {art.verb} kar dungi."))
    if COST.search(message):
        out.append(_cost_answer(f, kind, L))
    if NOTIFYQ.search(message):
        out.append(L("Any replies come back right here in this chat — I'll flag the ones that need you.",
                     "Jo bhi replies aayenge, isi chat mein aa jayenge — jinme aapki zaroorat hogi, woh main aapko bata dungi."))
    if ELSEQ.search(message):
        out.append(L("Nothing more for now — I'll message you only when something is worth your time.",
                     "Abhi ke liye bas itna hi — kuch kaam ka hoga tabhi message karungi."))
    if RATINGQ.search(message):
        out.append(L("I don't have your star rating in the data shared with me, so I won't quote one.",
                     "Aapki star rating mere data mein nahi hai, isliye main koi number nahi bolungi."))
    elif PERFQ.search(message) and f:
        pa = fallback.perf_anchor(f)
        if pa:
            out.append(pa[0].upper() + pa[1:].rstrip(".") + ".")
    if DETAIL.search(message) and f and not after_commit:
        d = _detail(f, conv, full=True)
        if d:
            out.append(d)
    return out


def _honest(f, L) -> str:
    d = (f.digest_item or {}) if f and f.kind in ("research_digest", "category_research_digest_release", "research_digest_release",
                                                  "regulation_change", "supply_alert", "cde_opportunity") else {}
    if d.get("title"):
        return L(f"What I have is the {d.get('source', 'digest')} item itself — \"{d['title']}\". Beyond that I don't have the detail, so I won't guess.",
                 f"Mere paas {d.get('source', 'digest')} ka item hai — \"{d['title']}\". Usse aage ki detail nahi hai, isliye guess nahi karungi.")
    return L("That detail isn't in what's shared with me, so I won't guess.", "Yeh detail mere paas nahi hai, isliye guess nahi karungi.")


def _clean_answer(msg: str) -> str:
    t = re.sub(r"^\s*(mostly|mainly|probably|definitely|i think|it'?s|its|this week|is hafte|zyada(tar)?)\s*[:,-]?\s*", "", msg.strip(), flags=re.I)
    t = re.sub(r"\s*(this week|is hafte|lately|these days)\s*[.!]*$", "", t, flags=re.I)
    return t or msg.strip()


def _cost_answer(f: Facts | None, kind: str, L) -> str:
    if f and kind == "renewal_due" and f.payload.get("renewal_amount"):
        plan = f.payload.get("plan") or f.sub.get("plan") or ""
        return L(f"The renewal is ₹{num(f.payload['renewal_amount'])} for your {plan} plan.", f"Renewal aapke {plan} plan ke liye ₹{num(f.payload['renewal_amount'])} hai.")
    return L("There's no extra charge for this — drafting and posting it is part of what I do on your profile.",
             "Iska koi extra charge nahi hai — draft aur post karna aapke profile ke kaam ka hissa hai.")


def _detail(f: Facts, conv: Conversation, full: bool = False) -> str:
    cands: list[str] = []
    d = f.digest_item
    if full and d and d.get("summary"):
        bits = [x for x in (d.get("source"), f"{num(d['trial_n'])}-patient trial" if d.get("trial_n") else None,
                            humanize(d["patient_segment"]) if d.get("patient_segment") else None) if x]
        return ((" · ".join(bits) + " — ") if bits else "") + d["summary"].strip().rstrip(".") + "." + \
            (f" Recommended action: {d['actionable'].strip().rstrip('.')}." if d.get("actionable") else "")
    if d and d.get("summary"):
        cands.append(d["summary"].strip().rstrip(".") + "." + (f" ({d['source']})" if d.get("source") else ""))
        if d.get("actionable"):
            cands.append("Recommended action: " + d["actionable"].strip().rstrip(".") + ".")
    sent = " ".join(conv.bot_bodies)
    for c in cands:
        if c[:60] not in sent:
            return c
    return ""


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
