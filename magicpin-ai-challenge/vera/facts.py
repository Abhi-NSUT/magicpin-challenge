"""Turn the 4 raw contexts into a compact, verifiable fact sheet.

Everything a composed message may claim must come from here. The fact sheet is
used three ways: (1) the deterministic fallback templates read the structured
fields, (2) the LLM prompt gets the rendered `lines`, and (3) the validator
checks that every number in an output appears in `allowed_numbers`.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

REFERENCE_DATE = date(2026, 4, 26)  # dataset "today"; overridden by tick's `now`

NUM_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")


# ---------------------------------------------------------------- formatting
def pct(x: float | None, signed: bool = False) -> str:
    if x is None:
        return "?"
    v = x * 100
    s = f"{v:.1f}" if abs(v) < 10 and round(v, 1) != round(v) else f"{round(v):.0f}"
    if signed and v > 0:
        s = "+" + s
    return s + "%"


def num(n: Any) -> str:
    if isinstance(n, float) and not n.is_integer():
        return f"{n:,.2f}".rstrip("0").rstrip(".")
    try:
        return f"{int(n):,}"
    except (TypeError, ValueError):
        return str(n)


def humanize(token: str) -> str:
    return str(token).replace("_", " ").strip()


def parse_date(s: Any) -> date | None:
    if not s or not isinstance(s, str):
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).date()
    except ValueError:
        try:
            return date.fromisoformat(s[:10])
        except ValueError:
            return None


def nice_date(s: Any) -> str:
    d = parse_date(s)
    return d.strftime("%-d %b %Y") if d else str(s)


def normalize_number(tok: str) -> str:
    t = tok.replace(",", "")
    if "." in t:
        t = t.rstrip("0").rstrip(".")
    return t


def numbers_in(text: str) -> set[str]:
    return {normalize_number(m) for m in NUM_RE.findall(text or "")}


# ---------------------------------------------------------------- language
def merchant_language(merchant: dict, category: dict) -> str:
    """'hinglish' or 'english'."""
    langs = (merchant.get("identity") or {}).get("languages") or []
    code_mix = (category.get("voice") or {}).get("code_mix", "")
    if "hi" in langs and "hindi_english" in code_mix:  # e.g. gyms are "english_primary_some_hindi" -> English
        return "hinglish"
    return "english"


def customer_language(customer: dict | None) -> str:
    if not customer:
        return "english"
    pref = str((customer.get("identity") or {}).get("language_pref", "")).lower()
    if pref in ("hi", "hindi"):
        return "hindi_roman"
    if "hi" in pref:
        return "hinglish"
    return "english"


def regional_greeting(customer: dict | None) -> str | None:
    pref = str((customer or {}).get("identity", {}).get("language_pref", "")).lower()
    for code, word in (("ta", "Vanakkam"), ("te", "Namaskaram"), ("kn", "Namaskara"), ("mr", "Namaskar")):
        if pref.startswith(code):
            return word
    return None


# ---------------------------------------------------------------- fact sheet
@dataclass
class Facts:
    category: dict
    merchant: dict
    trigger: dict
    customer: dict | None
    today: date = REFERENCE_DATE

    # derived
    cat: str = ""
    kind: str = ""
    payload: dict = field(default_factory=dict)
    placeholder: bool = False
    owner: str = ""
    salutation: str = ""
    biz: str = ""
    locality: str = ""
    city: str = ""
    lang: str = "english"
    cust_lang: str = "english"
    active_offers: list[str] = field(default_factory=list)
    expired_offers: list[str] = field(default_factory=list)
    catalog: list[str] = field(default_factory=list)
    digest_item: dict | None = None
    lines: list[str] = field(default_factory=list)
    allowed_numbers: set[str] = field(default_factory=set)
    taboos: list[str] = field(default_factory=list)

    # ---------------------------------------------------------------- accessors
    @property
    def perf(self) -> dict:
        return self.merchant.get("performance") or {}

    @property
    def peer(self) -> dict:
        return self.category.get("peer_stats") or {}

    @property
    def agg(self) -> dict:
        return self.merchant.get("customer_aggregate") or {}

    @property
    def sub(self) -> dict:
        return self.merchant.get("subscription") or {}

    @property
    def signals(self) -> list[str]:
        return list(self.merchant.get("signals") or [])

    @property
    def review_themes(self) -> list[dict]:
        return list(self.merchant.get("review_themes") or [])

    @property
    def history(self) -> list[dict]:
        return list(self.merchant.get("conversation_history") or [])

    @property
    def hinglish(self) -> bool:
        return self.lang == "hinglish"

    def best_offer(self) -> str | None:
        """Merchant's own active offer first; else the category's first service+price item."""
        if self.active_offers:
            return self.active_offers[0]
        for t in self.catalog:
            if "@" in t:
                return t
        return self.catalog[0] if self.catalog else None

    def digest_by_kind(self, *kinds: str) -> dict | None:
        for d in self.category.get("digest") or []:
            if d.get("kind") in kinds:
                return d
        return None

    def ctr_gap(self) -> tuple[float, float] | None:
        c, p = self.perf.get("ctr"), self.peer.get("avg_ctr")
        if isinstance(c, (int, float)) and isinstance(p, (int, float)):
            return c, p
        return None

    def worst_delta(self) -> tuple[str, float] | None:
        d = self.perf.get("delta_7d") or {}
        items = [(k.replace("_pct", ""), v) for k, v in d.items() if isinstance(v, (int, float))]
        neg = [i for i in items if i[1] < 0]
        return min(neg, key=lambda i: i[1]) if neg else None

    def best_delta(self) -> tuple[str, float] | None:
        d = self.perf.get("delta_7d") or {}
        items = [(k.replace("_pct", ""), v) for k, v in d.items() if isinstance(v, (int, float))]
        pos = [i for i in items if i[1] > 0]
        return max(pos, key=lambda i: i[1]) if pos else None


def _salutation(merchant: dict, cat: str) -> tuple[str, str]:
    ident = merchant.get("identity") or {}
    owner = (ident.get("owner_first_name") or "").strip()
    if not owner:
        return "", f"{ident.get('name', 'there')} team"
    if cat == "dentists":
        base = owner if owner.lower().startswith("dr") else f"Dr. {owner}"
        return owner.replace("Dr. ", ""), base
    return owner, owner


def build_facts(category: dict, merchant: dict, trigger: dict, customer: dict | None = None,
                today: date | None = None) -> Facts:
    category, merchant, trigger = category or {}, merchant or {}, trigger or {}
    f = Facts(category=category, merchant=merchant, trigger=trigger, customer=customer,
              today=today or REFERENCE_DATE)
    ident = merchant.get("identity") or {}
    f.cat = category.get("slug") or merchant.get("category_slug", "")
    f.kind = trigger.get("kind", "")
    f.payload = dict(trigger.get("payload") or {})
    f.placeholder = bool(f.payload.get("placeholder")) or not f.payload
    f.owner, f.salutation = _salutation(merchant, f.cat)
    f.biz = ident.get("name", "")
    f.locality = ident.get("locality", "")
    f.city = ident.get("city", "")
    f.lang = merchant_language(merchant, category)
    f.cust_lang = customer_language(customer)
    f.active_offers = [o["title"] for o in merchant.get("offers") or [] if o.get("status") == "active" and o.get("title")]
    f.expired_offers = [o["title"] for o in merchant.get("offers") or [] if o.get("status") != "active" and o.get("title")]
    f.catalog = [o.get("title") for o in category.get("offer_catalog") or [] if o.get("title")]
    voice = category.get("voice") or {}
    f.taboos = list(voice.get("vocab_taboo") or voice.get("taboos") or [])

    # resolve digest references in the trigger payload
    ref = f.payload.get("top_item_id") or f.payload.get("digest_item_id") or f.payload.get("alert_id")
    if ref:
        f.digest_item = next((d for d in category.get("digest") or [] if d.get("id") == ref), None)
    if f.digest_item is None:
        wanted = {"research_digest": ("research", "trend", "tech"), "category_research_digest_release": ("research",),
                  "regulation_change": ("compliance",), "cde_opportunity": ("cde",), "supply_alert": ("alert", "supply")}.get(f.kind)
        if wanted:
            f.digest_item = next((d for k in wanted for d in category.get("digest") or [] if d.get("kind") == k), None)
    if f.digest_item is None:
        kw = {"ipl_match_today": "ipl", "seasonal_perf_dip": "acquisition"}.get(f.kind)
        if kw:
            f.digest_item = next((d for d in category.get("digest") or []
                                  if kw in (str(d.get("title", "")) + " " + str(d.get("summary", ""))).lower()), None)

    f.lines = _render_lines(f)
    blob = "\n".join(f.lines)
    f.allowed_numbers = numbers_in(blob) | {str(i) for i in range(0, 11)}
    return f


def _render_lines(f: Facts) -> list[str]:
    L: list[str] = []
    m, ident = f.merchant, f.merchant.get("identity") or {}
    L.append(f"Merchant: {f.biz} ({f.cat}), {f.locality}, {f.city}. Address the owner as '{f.salutation}'.")
    L.append(f"Merchant language: {f.lang} (languages={ident.get('languages')}); verified on Google: {ident.get('verified')}.")
    voice = f.category.get("voice") or {}
    if voice:
        L.append(f"Category voice: tone={voice.get('tone')}, register={voice.get('register')}, code_mix={voice.get('code_mix')}.")
        if voice.get("vocab_allowed"):
            L.append("Category vocabulary (use 1-2 naturally, keep them in English): " + ", ".join(voice["vocab_allowed"][:12]) + ".")
        if voice.get("tone_examples"):
            L.append("Tone examples: " + " | ".join(voice["tone_examples"][:3]))
    if ident.get("established_year"):
        L.append(f"Established: {ident['established_year']}.")
    s = f.sub
    if s:
        bits = [f"status={s.get('status')}", f"plan={s.get('plan')}"]
        if s.get("days_remaining") is not None:
            bits.append(f"days_remaining={s.get('days_remaining')}")
        if s.get("days_since_expiry"):
            bits.append(f"days_since_expiry={s.get('days_since_expiry')}")
        L.append("Subscription: " + ", ".join(bits) + ".")
    p = f.perf
    if p:
        L.append(
            f"Last {p.get('window_days', 30)} days: views {num(p.get('views'))}, calls {num(p.get('calls'))}, "
            f"directions {num(p.get('directions'))}, CTR {pct(p.get('ctr'))}"
            + (f", leads {num(p.get('leads'))}" if p.get("leads") is not None else "") + "."
        )
        d = p.get("delta_7d") or {}
        if d:
            L.append("7-day change: " + ", ".join(f"{k.replace('_pct', '')} {pct(v, signed=True)}" for k, v in d.items()) + ".")
    peer = f.peer
    if peer:
        pb = [f"avg CTR {pct(peer['avg_ctr'])}" if "avg_ctr" in peer else None,
              f"avg rating {peer['avg_rating']}" if "avg_rating" in peer else None,
              f"avg reviews {peer.get('avg_review_count') or peer.get('avg_reviews')}" if (peer.get('avg_review_count') or peer.get('avg_reviews')) else None,
              f"avg views/30d {num(peer['avg_views_30d'])}" if "avg_views_30d" in peer else None,
              f"avg calls/30d {peer['avg_calls_30d']}" if "avg_calls_30d" in peer else None]
        L.append(f"Peer benchmark ({humanize(peer.get('scope', 'category'))}): " + ", ".join(b for b in pb if b) + ".")
    if f.active_offers:
        L.append("Merchant's ACTIVE offers: " + "; ".join(f.active_offers) + ".")
    else:
        L.append("Merchant has NO active offers.")
    if f.expired_offers:
        L.append("Expired/paused offers: " + "; ".join(f.expired_offers) + ".")
    if f.catalog:
        L.append("Category offer catalog (service+price patterns usable as suggestions): " + "; ".join(f.catalog[:6]) + ".")
    agg = f.agg
    if agg:
        L.append("Customer aggregate: " + ", ".join(
            f"{humanize(k)}={pct(v) if k.endswith('_pct') else num(v)}" for k, v in agg.items()) + ".")
    if f.signals:
        L.append("Signals: " + ", ".join(f.signals) + ".")
    for r in f.review_themes[:3]:
        L.append(f"Review theme: {humanize(r.get('theme'))} ({r.get('sentiment')}), {r.get('occurrences_30d')} mentions in 30d, e.g. \"{r.get('common_quote')}\".")
    for h in f.history[-3:]:
        L.append(f"History {h.get('ts', '')[:10]} {h.get('from')}: \"{h.get('body', '')[:160]}\" [{h.get('engagement')}]")

    # trigger
    t = f.trigger
    L.append(f"TRIGGER: kind={f.kind}, scope={t.get('scope')}, source={t.get('source')}, urgency={t.get('urgency')}, expires={str(t.get('expires_at', ''))[:10]}.")
    if f.placeholder:
        L.append("Trigger payload is EMPTY (no event details) — do NOT invent event specifics; anchor on merchant facts instead.")
    else:
        L.append("Trigger payload: " + "; ".join(f"{k}={_fmt_payload(v)}" for k, v in f.payload.items()) + ".")
    for key in ("deadline_iso", "date", "due_date", "stock_runs_out_iso"):
        dd = parse_date(f.payload.get(key))
        if dd and (dd - f.today).days > 0:
            L.append(f"Days from today ({f.today.isoformat()}) until {key}: {(dd - f.today).days}.")
    if f.digest_item:
        d = f.digest_item
        L.append(f"Referenced digest item: \"{d.get('title')}\" — source: {d.get('source')}"
                 + (f"; trial n={num(d['trial_n'])}" if d.get("trial_n") else "")
                 + (f"; segment={humanize(d['patient_segment'])}" if d.get("patient_segment") else "")
                 + (f"; date={d['date']}" if d.get("date") else "")
                 + f". Summary: {d.get('summary', '')} Actionable: {d.get('actionable', '')}")

    # useful category context
    for sb in (f.category.get("seasonal_beats") or [])[:3]:
        L.append(f"Seasonal beat {sb.get('month_range')}: {sb.get('note')}.")
    for ts in (f.category.get("trend_signals") or [])[:2]:
        L.append(f"Trend: '{ts.get('query')}' searches {pct(ts.get('delta_yoy'), signed=True)} YoY.")

    # customer
    c = f.customer
    if c:
        ci, rel, pref = c.get("identity") or {}, c.get("relationship") or {}, c.get("preferences") or {}
        L.append(f"CUSTOMER: {ci.get('name')} (language={ci.get('language_pref')} -> write in {f.cust_lang}), state={c.get('state')}, age band={ci.get('age_band')}.")
        L.append(f"Relationship: first visit {rel.get('first_visit')}, last visit {rel.get('last_visit')}, visits {rel.get('visits_total')}, services {', '.join(humanize(x) for x in rel.get('services_received') or []) or 'not recorded'}.")
        extra = {k: v for k, v in rel.items() if k not in ('first_visit', 'last_visit', 'visits_total', 'services_received', 'lifetime_value')}
        if extra:
            L.append("Relationship extra: " + "; ".join(f"{k}={_fmt_payload(v)}" for k, v in extra.items()) + ".")
        L.append("Preferences: " + "; ".join(f"{k}={_fmt_payload(v)}" for k, v in pref.items()) + ".")
        L.append(f"Consent scope: {(c.get('consent') or {}).get('scope')}.")
        lv = parse_date(rel.get("last_visit"))
        if lv:
            days = (f.today - lv).days
            if days > 0:
                L.append(f"Days since last visit (as of {f.today.isoformat()}): {days} (~{max(1, round(days / 30))} months).")
    return L


def _fmt_payload(v: Any) -> str:
    if isinstance(v, list):
        return ", ".join(_fmt_payload(x) for x in v)
    if isinstance(v, dict):
        if "label" in v:
            return str(v["label"])
        return "{" + ", ".join(f"{k}: {_fmt_payload(x)}" for k, x in v.items()) + "}"
    if isinstance(v, float) and -1 < v < 1 and v != 0:
        return f"{v} ({pct(v, signed=True)})"
    return str(v)
