"""Post-generation checks. Returns a list of problems (empty == valid)."""
from __future__ import annotations

import re

from .facts import Facts, numbers_in

URL_RE = re.compile(r"(https?://|www\.)\S+|\b\S+\.(com|in|org|net|io|ly)\b/?\S*", re.I)
PREAMBLE_RE = re.compile(r"^(i hope|hope you|i am reaching|i'm reaching|greetings|dear sir|dear madam)", re.I)
HINDI_MARKERS = re.compile(r"\b(aap|aapka|aapke|aapki|hai|hain|kar|karein|doon|kya|nahi|mein|ke liye|bolein|ji|se|toh)\b", re.I)
VALID_CTAS = {"binary_yes_no", "binary_confirm_cancel", "open_ended", "multi_choice_slot", "none"}


def _derived_ok(n: str, allowed: set[str]) -> bool:
    """Allow simple, honest derivations: differences/sums of two allowed numbers, x100 / /100."""
    try:
        v = float(n)
    except ValueError:
        return True
    vals = []
    for a in allowed:
        try:
            vals.append(float(a))
        except ValueError:
            pass
    for a in vals:
        if abs(a * 100 - v) < 0.051 or abs(a / 100 - v) < 1e-9:
            return True
    small = [a for a in vals if a < 100000]
    for i, a in enumerate(small):
        for b in small[i:]:
            if abs(abs(a - b) - v) < 1e-6 or abs(a + b - v) < 1e-6:
                return True
    return False


def validate(msg: dict, f: Facts, previous_bodies: list[str] | None = None) -> list[str]:
    errs: list[str] = []
    body = (msg.get("body") or "").strip()
    if not body:
        return ["empty body"]
    if URL_RE.search(body):
        errs.append("contains a URL — URLs are not allowed")
    low = body.lower()
    for t in f.taboos:
        word = t.split("(")[0].strip().lower()
        if word and word in low:
            errs.append(f"uses taboo phrase '{word}'")
    if PREAMBLE_RE.search(body):
        errs.append("starts with a generic preamble")
    unknown = [n for n in numbers_in(body) if n not in f.allowed_numbers and not _derived_ok(n, f.allowed_numbers)]
    if unknown:
        errs.append(f"numbers not found in the facts (possible fabrication): {sorted(unknown)[:6]}")
    if msg.get("cta") not in VALID_CTAS:
        errs.append(f"cta must be one of {sorted(VALID_CTAS)}")
    customer_facing = f.trigger.get("scope") == "customer" and f.customer
    if not customer_facing and f.owner and f.owner.split()[0].lower() not in low[:80]:
        errs.append(f"must open by addressing the merchant as '{f.salutation}'")
    want_hi = (f.cust_lang in ("hinglish", "hindi_roman")) if customer_facing else f.hinglish
    if want_hi and len(HINDI_MARKERS.findall(body)) < 2:
        errs.append("language preference is Hindi-English mix but the message is in pure English")
    if msg.get("cta") != "multi_choice_slot" and body.count("?") > 1:
        errs.append("more than one question/CTA — keep exactly one ask, at the end")
    if msg.get("cta") not in ("none",):
        last = re.split(r"(?<=[.!?])\s+", body.strip())[-1].lower()
        if not ("?" in last or re.search(r"\b(reply|yes|confirm|tell me|bataiye|bolein|karein|likhiye|let me know)\b", last)):
            errs.append("the call-to-action must be the last sentence")
    if previous_bodies and body in previous_bodies:
        errs.append("verbatim repeat of an earlier message")
    if len(body) > 700:
        errs.append("too long — keep it under ~600 characters")
    return errs
