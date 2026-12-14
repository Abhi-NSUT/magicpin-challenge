"""Deterministic, fact-only message templates — one per trigger kind.

Used when no LLM is configured, when the LLM times out, or when its output fails
validation. Every number here comes from the Facts object, so these messages can
never hallucinate. Each builder returns (hook, cta_line, cta_type, why).
"""
from __future__ import annotations

import re
from typing import Callable

from .facts import Facts, humanize, nice_date, num, parse_date, pct, regional_greeting

Builder = Callable[[Facts], tuple[str, str, str, str]]


def H(f: Facts, en: str, hi: str) -> str:
    return hi if f.hinglish else en


def first_sentence(text: str) -> str:
    text = (text or "").strip()
    m = re.match(r"(.+?(?<!\bDr)(?<!\bMr)(?<!\bMs)(?<!\bSt)(?<!\b[A-Z])[.!?])(\s|$)", text)
    return (m.group(1) if m else text).strip()


def price_of(offer: str | None) -> str | None:
    m = re.search(r"₹\s?[\d,]+", offer or "")
    return m.group(0).replace(" ", "") if m else None


def days_until(f: Facts, iso: str | None) -> int | None:
    d = parse_date(iso)
    return (d - f.today).days if d else None


def perf_anchor(f: Facts) -> str:
    """One verifiable line about the merchant's own numbers vs peers."""
    gap = f.ctr_gap()
    p = f.perf
    if gap:
        c, peer = gap
        if round(c, 3) == round(peer, 3):
            return H(f, f"Your CTR is {pct(c)}, right at the average for similar {f.cat} nearby — calls are where the upside is.",
                     f"Aapka CTR {pct(c)} hai, aas-paas ke similar {f.cat} ke barabar — upside calls mein hai.")
        if c < peer:
            return H(f, f"Your profile turns {pct(c)} of viewers into calls, while similar {f.cat} nearby convert {pct(peer)}.",
                     f"Aapka profile {pct(c)} viewers ko calls mein badalta hai, jabki aas-paas ke similar {f.cat} {pct(peer)} convert karte hain.")
        ratio = c / peer if peer else 0
        if ratio >= 2:
            return H(f, f"Your CTR is {pct(c)} — over {int(ratio)}x the {pct(peer)} that similar {f.cat} nearby average.",
                     f"Aapka CTR {pct(c)} hai — aas-paas ke similar {f.cat} ({pct(peer)}) se {int(ratio)}x zyada.")
        return H(f, f"Your CTR is {pct(c)}, ahead of the {pct(peer)} that similar {f.cat} nearby average.",
                 f"Aapka CTR {pct(c)} hai — aas-paas ke similar {f.cat} ke {pct(peer)} se aage.")
    if p.get("views"):
        return H(f, f"{num(p.get('views'))} profile views and {num(p.get('calls'))} calls in the last 30 days.",
                 f"Pichhle 30 din mein {num(p.get('views'))} profile views aur {num(p.get('calls'))} calls.")
    return ""


def peer_proof(f: Facts, metric: str) -> str:
    """Social proof from peer benchmarks only (never invented merchant counts)."""
    pe = f.peer
    if metric == "calls" and pe.get("avg_calls_30d") is not None:
        return H(f, f"similar {f.cat} nearby average {num(pe['avg_calls_30d'])} calls a month", f"aas-paas ke similar {f.cat} ko mahine mein average {num(pe['avg_calls_30d'])} calls aati hain")
    if metric == "posts" and pe.get("avg_post_freq_days"):
        return H(f, f"similar {f.cat} nearby post every ~{pe['avg_post_freq_days']} days", f"aas-paas ke similar {f.cat} har ~{pe['avg_post_freq_days']} din mein post karte hain")
    if metric == "reviews" and (pe.get("avg_review_count") or pe.get("avg_reviews")):
        return H(f, f"similar {f.cat} nearby average {pe.get('avg_review_count') or pe.get('avg_reviews')} reviews", f"aas-paas ke similar {f.cat} ke average {pe.get('avg_review_count') or pe.get('avg_reviews')} reviews hain")
    return ""


def offer_line(f: Facts) -> str:
    o = f.best_offer()
    if not o:
        return ""
    if f.active_offers:
        return H(f, f"Your '{o}' is the hook to lead with.", f"Aapka '{o}' offer lead karega.")
    return H(f, f"You have no live offer — '{o}' is the pattern that works best for {f.cat} right now.",
             f"Abhi koi live offer nahi hai — {f.cat} ke liye '{o}' jaisa service+price offer sabse achha chalta hai.")


# ======================================================================= merchant-facing
def b_research(f: Facts):
    d = f.digest_item or f.digest_by_kind("research", "trend", "tech") or {}
    if not d:
        return b_generic(f)
    seg = d.get("patient_segment")
    cohort = ""
    if seg and "high_risk" in seg and f.agg.get("high_risk_adult_count"):
        cohort = H(f, f" That's directly relevant to the {num(f.agg['high_risk_adult_count'])} high-risk adults on your patient list.",
                   f" Aapke {num(f.agg['high_risk_adult_count'])} high-risk adult patients ke liye seedha relevant hai.")
    n = f" ({num(d['trial_n'])}-patient trial)" if d.get("trial_n") else ""
    gist = first_sentence(d.get("summary", "")) or f"{d.get('title')}."
    hook = H(f, f"one item from {d.get("source")} worth your 2 minutes{n}: {gist}{cohort}",
             f"{d.get('source')} mein aapke kaam ka ek item{n}: {gist}{cohort}")
    cta = H(f, "Want me to pull the abstract and draft a patient-friendly WhatsApp you can share?",
            "Kya main abstract nikaal ke ek patient-friendly WhatsApp draft kar doon jo aap share kar sakein?")
    return hook, cta, "binary_yes_no", f"Research digest item {d.get('id')} with source citation; tied to merchant cohort where available."


def b_compliance(f: Facts):
    d = f.digest_item or f.digest_by_kind("compliance") or {}
    if not d:
        return b_generic(f)
    deadline = f.payload.get("deadline_iso") or re.search(r"\d{4}-\d{2}-\d{2}", d.get("title", "") or "")
    deadline = deadline if isinstance(deadline, str) else (deadline.group(0) if deadline else None)
    dl = ""
    if deadline:
        n = days_until(f, deadline)
        dl = H(f, f" Deadline {nice_date(deadline)}" + (f" — {n} days from now." if n and n > 0 else "."),
               f" Deadline {nice_date(deadline)}" + (f" — {n} din baaki." if n and n > 0 else "."))
    hook = H(f, f"compliance heads-up — {d.get('title')} ({d.get('source')}). {first_sentence(d.get('summary', ''))}{dl}",
             f"compliance update — {d.get('title')} ({d.get('source')}). {first_sentence(d.get('summary', ''))}{dl}")
    act = d.get("actionable")
    cta = H(f, f"Want a 2-minute checklist to audit your setup{' (' + act.rstrip('.') + ')' if act else ''}?",
            f"Kya main aapke setup ke liye 2-minute ka audit checklist bhej doon?")
    return hook, cta, "binary_yes_no", f"Regulation/compliance item {d.get('id')} with deadline; loss-aversion + effort externalization."


def b_supply(f: Facts):
    pl = f.payload
    d = f.digest_item or {}
    batches = ", ".join(pl.get("affected_batches") or [])
    mol = pl.get("molecule", "the affected molecule")
    rx = f.agg.get("chronic_rx_count")
    summ = (d.get("summary") or "").lower()
    why = " for sub-potency" if "sub-potency" in summ else ""
    why_hi = " sub-potency ke liye" if "sub-potency" in summ else ""
    risk = H(f, " No patient-safety risk, but customers must be informed and offered a replacement.",
             " Patient safety risk nahi hai, par customers ko inform karke replacement dena zaroori hai.") if "no safety risk" in summ else ""
    src = f" ({d['source']})" if d.get("source") else ""
    mfr = pl.get("manufacturer")
    reach = H(f, f" You have {num(rx)} chronic-Rx customers on your repeat list.", f" Aapke repeat list pe {num(rx)} chronic-Rx customers hain.") if rx else ""
    hook = H(f, f"urgent recall{src}: {mol} batches {batches}" + (f" from {mfr}" if mfr else "") + f" have been flagged{why}.{risk}{reach}",
             f"urgent recall{src}: {mol} ke batches {batches}" + (f" ({mfr})" if mfr else "") + f"{why_hi} flag hue hain.{risk}{reach}")
    cta = H(f, f"Want me to pull everyone who got these batches and draft their WhatsApp note plus the replacement-pickup steps?",
            f"Kya main in batches wale customers ki list nikaal ke unka WhatsApp note aur replacement-pickup steps draft kar doon?")
    return hook, cta, "binary_yes_no", "Batch-level recall alert; urgency 5; offers to do the customer outreach work."


def b_cde(f: Facts):
    d = f.digest_item or f.digest_by_kind("cde") or {}
    pl = f.payload
    credits = f"{pl['credits']} CDE credits" if pl.get("credits") else ""
    fee = humanize(pl.get("fee", "")) if pl.get("fee") else ""
    extra = ", ".join(x for x in (credits, fee) if x)
    when = ""
    if d.get("date"):
        tm = re.search(r"T(\d{2}):(\d{2})", d["date"])
        hh = int(tm.group(1)) if tm else None
        when = f", {nice_date(d['date'])}" + (f" {hh - 12 if hh > 12 else hh}{'pm' if hh >= 12 else 'am'}" if hh else "")
    summ = d.get("summary", "")
    covers = re.search(r"(Covers .+?\.)", summ)
    hook = H(f, f"{d.get('title', 'a CDE session')} ({d.get('source', '')}{when}){' — ' + extra if extra else ''}. {first_sentence(summ)} {covers.group(1) if covers else ''}",
             f"aapke liye ek relevant CDE session — {d.get('title', '')} ({d.get('source', '')}{when}){' — ' + extra if extra else ''}. {first_sentence(summ)} {covers.group(1) if covers else ''}")
    cta = H(f, "Want me to reserve your seat?", "Aapki seat reserve kar doon?")
    return hook, cta, "binary_yes_no", "CDE/training opportunity from digest; low-friction single ask."


def b_perf_dip(f: Facts):
    pl = f.payload
    if not f.placeholder and pl.get("metric"):
        m, dp = pl["metric"], pl.get("delta_pct")
        base = H(f, f" (your usual is ~{num(pl['vs_baseline'])} a week)", f" (normal ~{num(pl['vs_baseline'])} per week)") if pl.get("vs_baseline") else ""
        drop = H(f, f"your {m} dropped {pct(abs(dp)) if dp is not None else ''} over the last {pl.get('window', '7d').replace('d', ' days')}{base}.",
                 f"aapke {m} pichhle {pl.get('window', '7d').replace('d', ' din')} mein {pct(abs(dp)) if dp is not None else ''} gir gaye{base}.")
    else:
        wd = f.worst_delta()
        if not wd:
            d = f.perf.get("delta_7d") or {}
            steady = ", ".join(f"{k.replace('_pct', '')} {pct(v, signed=True)}" for k, v in d.items())
            calls, pc = f.perf.get("calls"), f.peer.get("avg_calls_30d")
            gap = ""
            if isinstance(calls, (int, float)) and isinstance(pc, (int, float)) and calls < pc:
                gap = H(f, f" The real gap is calls: {num(calls)} in 30 days vs {num(pc)} for similar {f.cat}.",
                        f" Asli gap calls mein hai: 30 din mein {num(calls)}, jabki similar {f.cat} ke {num(pc)}.")
            hook = H(f, f"a dip flag came up on your profile, but your 7-day numbers look steady ({steady}) — no need to panic.{gap}",
                     f"aapke profile pe dip ka flag aaya, par 7-din ke numbers steady hain ({steady}) — tension ki baat nahi.{gap}")
            o = f.best_offer()
            cta = H(f, f"Want me to put '{o}' up front on your Google profile to lift calls?" if o else "Want me to draft a post to lift calls?",
                    f"Calls badhane ke liye '{o}' ko Google profile pe aage kar doon?" if o else "Calls badhane ke liye ek post draft kar doon?")
            return hook, cta, "binary_yes_no", "Perf-dip trigger had no payload and the merchant's own 7d deltas are positive — said so honestly instead of inventing a drop; redirected to the real gap (calls vs peer)."
        drop = H(f, f"your {wd[0]} are down {pct(abs(wd[1]))} week-on-week.", f"aapke {wd[0]} is hafte {pct(abs(wd[1]))} neeche hain.")
    causes = []
    sig = " ".join(f.signals)
    if "unverified" in sig or (f.merchant.get("identity") or {}).get("verified") is False:
        causes.append(H(f, "your Google profile is unverified", "Google profile unverified hai"))
    if not f.active_offers:
        causes.append(H(f, "no live offer", "koi live offer nahi"))
    if "stale_posts" in sig or "no_recent_post" in sig:
        pp = peer_proof(f, "posts")
        causes.append(H(f, "no recent posts" + (f" ({pp})" if pp else ""), "recent posts nahi hain" + (f" ({pp})" if pp else "")))
    why = (H(f, " Likely factors: ", " Possible reasons: ") + ", ".join(causes) + ".") if causes else " " + perf_anchor(f)
    o = f.best_offer()
    fix = H(f, f" Fastest fix: put '{o}' live today.", f" Sabse jaldi fix: aaj '{o}' live karein.") if o and not f.active_offers else ""
    cta = H(f, "Want me to set that up now?", "Main abhi set up kar doon?") if fix else H(f, "Want me to show what changed and a 2-step fix?", "Kya main dikhaun kya badla aur 2-step fix?")
    return drop + why + fix, cta, "binary_yes_no", "Performance dip with number + probable cause from signals; loss aversion with one concrete fix."


def b_perf_spike(f: Facts):
    pl = f.payload
    if not f.placeholder and pl.get("metric"):
        up = H(f, f"your {pl['metric']} are up {pct(pl.get('delta_pct'))} this week" + (f" vs your baseline of {num(pl['vs_baseline'])}" if pl.get("vs_baseline") else "") + ".",
               f"aapke {pl['metric']} is hafte {pct(pl.get('delta_pct'))} upar hain" + (f" (baseline {num(pl['vs_baseline'])})" if pl.get("vs_baseline") else "") + ".")
        driver = pl.get("likely_driver")
        drv = H(f, f" The likely driver is your {humanize(driver)}.", f" Sabse bada reason lagta hai aapka {humanize(driver)}.") if driver else ""
    else:
        bd = f.best_delta()
        if not bd:
            return b_generic(f)
        up = H(f, f"your {bd[0]} are up {pct(bd[1])} week-on-week.", f"aapke {bd[0]} is hafte {pct(bd[1])} upar hain.")
        calls, pc = f.perf.get("calls"), f.peer.get("avg_calls_30d")
        if isinstance(calls, (int, float)) and isinstance(pc, (int, float)) and calls < pc:
            drv = H(f, f" You're at {num(calls)} calls this month while {peer_proof(f, 'calls')} — this is the moment to close that gap.",
                    f" Is mahine {num(calls)} calls hain, jabki {peer_proof(f, 'calls')} — gap band karne ka yahi sahi time hai.")
        else:
            drv = " " + perf_anchor(f)
        o = f.best_offer()
        if o:
            cta = H(f, f"Want me to put '{o}' up front on your Google profile while the traffic is up?",
                    f"Traffic upar hai — '{o}' ko Google profile pe aage kar doon?")
            return up + drv, cta, "binary_yes_no", "Perf-spike trigger had no payload; used the merchant's own best 7d delta + peer calls benchmark (social proof), and one concrete offer action."
    cta = H(f, "Want me to draft a follow-up post on the same theme so the momentum holds?", "Isi theme pe ek follow-up post draft kar doon taaki momentum bana rahe?")
    return up + drv, cta, "binary_yes_no", "Performance spike; reinforce what worked (curiosity + effort externalization)."


def b_seasonal_dip(f: Facts):
    pl = f.payload
    beat = next((b for b in f.category.get("seasonal_beats") or [] if "Apr" in b.get("month_range", "")), None)
    dip = H(f, f"{pl.get('metric', 'views')} are down {pct(abs(pl.get('delta_pct', 0)))} this week — that's the expected seasonal pattern, not something you did.",
            f"{pl.get('metric', 'views')} is hafte {pct(abs(pl.get('delta_pct', 0)))} kam hain — yeh seasonal pattern hai, aapki galti nahi.")
    d = f.digest_item or {}
    act = (d.get("actionable") or "").strip().rstrip(".")
    if act and "ad" in (d.get("summary") or "").lower():
        dip += H(f, f" Most operators overspend on ads in this window — the smarter move: {act[0].lower() + act[1:]}.",
                 f" Is window mein zyada log ads pe overspend karte hain — behtar move: {act[0].lower() + act[1:]}.")
    elif beat:
        dip += H(f, f" {beat['month_range']} is {beat['note'][0].lower() + beat['note'][1:]}.", f" {beat['month_range']}: {beat['note']}.")
    members = f.agg.get("total_active_members")
    focus = H(f, f" Till then, your {num(members)} active members are the priority." if members else " Till then, retention is the priority.",
              f" Tab tak focus aapke {num(members)} active members pe." if members else " Tab tak focus retention pe.")
    cta = H(f, "Want me to draft a member check-in challenge to keep them coming through the dip?",
            "Unhe dip ke dauraan regular rakhne ke liye ek member check-in challenge draft kar doon?")
    return dip + focus, cta, "binary_yes_no", "Seasonal dip reframed with category seasonal beat; contrarian judgment (retention > acquisition)."


def b_renewal(f: Facts):
    pl = f.payload
    days = pl.get("days_remaining") if not f.placeholder else f.sub.get("days_remaining")
    amt = f" (₹{num(pl['renewal_amount'])})" if pl.get("renewal_amount") else ""
    plan = pl.get("plan") or f.sub.get("plan") or ""
    hook = H(f, f"your {plan} plan{amt} renews in {days} days." if days is not None else f"your {plan} plan is up for renewal.",
             f"aapka {plan} plan{amt} {days} din mein renew hona hai." if days is not None else f"aapka {plan} plan renewal pe hai.")
    calls_d = (f.perf.get("delta_7d") or {}).get("calls_pct")
    if isinstance(calls_d, (int, float)) and calls_d <= -0.1:
        hook += H(f, f" Your calls are already down {pct(abs(calls_d))} this week — a gap in profile management now would hit hardest.",
                  f" Aapke calls is hafte pehle se {pct(abs(calls_d))} neeche hain — abhi profile ka kaam rukna sabse zyada nuksaan karega.")
    elif f.perf.get("calls") is not None:
        hook += H(f, f" Your profile brought in {num(f.perf['calls'])} calls in the last 30 days — that's the pipeline that keeps running.",
                  f" Pichhle 30 din mein profile se {num(f.perf['calls'])} calls aayi — yahi pipeline chalti rahegi.")
    cta = H(f, "Reply YES and I'll process the renewal today.", "YES bolein toh main aaj hi renewal process kar doon.")
    return hook, cta, "binary_yes_no", "Renewal due; anchored on merchant's own 30-day numbers; single YES."


def b_winback(f: Facts):
    pl = f.payload
    bits = []
    if pl.get("days_since_expiry") or f.sub.get("days_since_expiry"):
        bits.append(H(f, f"it's been {pl.get('days_since_expiry') or f.sub.get('days_since_expiry')} days since your plan lapsed",
                      f"plan expire hue {pl.get('days_since_expiry') or f.sub.get('days_since_expiry')} din ho gaye"))
    if pl.get("perf_dip_pct"):
        bits.append(H(f, f"calls are down {pct(abs(pl['perf_dip_pct']))} since", f"tab se calls {pct(abs(pl['perf_dip_pct']))} kam hain"))
    if pl.get("lapsed_customers_added_since_expiry"):
        bits.append(H(f, f"{pl['lapsed_customers_added_since_expiry']} more customers have gone lapsed", f"{pl['lapsed_customers_added_since_expiry']} aur customers lapse ho gaye"))
    hook = (", ".join(bits) + ".") if bits else perf_anchor(f)
    cta = H(f, "Reply YES to restart and I'll begin with a win-back message to those lapsed customers.", "YES bolein toh restart karke sabse pehle un lapsed customers ko win-back message bhejti hoon.")
    return hook, cta, "binary_yes_no", "Win-back of expired merchant; loss aversion with concrete lapsed-customer count."


def b_dormant(f: Facts):
    pl = f.payload
    d = pl.get("days_since_last_merchant_message")
    hook = H(f, f"it's been {d} days since we last spoke — no pitch, just a quick check." if d else "quick check-in, no pitch.",
             f"{d} din ho gaye baat kiye — koi pitch nahi, bas quick check." if d else "quick check-in, koi pitch nahi.")
    sig = " ".join(f.signals)
    if ("stale_posts" in sig or "no_recent_post" in sig) and peer_proof(f, "posts"):
        hook += H(f, f" One thing I noticed: no recent posts on your profile, while {peer_proof(f, 'posts')}.",
                  f" Ek cheez dikhi: profile pe recent posts nahi hain, jabki {peer_proof(f, 'posts')}.")
    else:
        hook += " " + perf_anchor(f)
    cta = H(f, "What would help most this month — more calls or more walk-ins?", "Is mahine kya zyada chahiye — calls ya walk-ins?")
    return hook, cta, "open_ended", "Dormant merchant; reciprocity + asking the merchant (low-pressure open question)."


def b_curious(f: Facts):
    bd = f.best_delta()
    obs = H(f, f" Your {bd[0]} are up {pct(bd[1])} this week, so something's clicking." if bd else "",
            f" Is hafte aapke {bd[0]} {pct(bd[1])} upar hain — kuch toh chal raha hai." if bd else "")
    hook = H(f, f"quick question for you.{obs}", f"ek chhota sa sawaal.{obs}")
    o = f.active_offers[0] if f.active_offers else None
    ex = H(f, f" — still '{o}', or something new" if o else "", f" — '{o}' hi, ya kuch naya" if o else "")
    cta = H(f, f"Which service are customers asking about most this week{ex}? Tell me and I'll turn it into a Google post today.",
            f"Is hafte customers sabse zyada kis service ke baare mein pooch rahe hain{ex}? Bataiye, main aaj hi Google post bana doon.")
    return hook, cta, "open_ended", "Curious-ask cadence; asking-the-merchant lever + effort externalization."


def b_festival(f: Facts):
    pl = f.payload
    fest = pl.get("festival")
    rel = pl.get("category_relevance")
    beat = next((b for b in f.category.get("seasonal_beats") or [] if any(w in b.get("note", "").lower() for w in ("festival", "diwali", "wedding"))), None)
    if fest:
        du = pl.get("days_until") or days_until(f, pl.get("date"))
        when = H(f, f"{fest} is on {nice_date(pl.get('date'))}" + (f" — {du} days out" if du else ""),
                 f"{fest} {nice_date(pl.get('date'))} ko hai" + (f" — {du} din baaki" if du else ""))
        if rel and f.cat not in rel:
            hook = when + H(f, f". Honestly, festival promos aren't a big lever for {f.cat}, so I'd skip a discount push.",
                            f". Sach kahun toh {f.cat} ke liye festival promo bada lever nahi hai, discount push skip karein.")
        elif du and du > 45:
            hook = when + H(f, ", so it's too early to promote — but worth planning.", ", abhi promote karna jaldi hai — par planning ka time hai.")
        else:
            hook = when + "."
    else:
        hook = H(f, "festival season is the next demand window for your category", "festival season aapki category ka agla demand window hai")
        hook += "."
    if beat:
        note = beat["note"].rstrip(".")
        hook += H(f, f" {beat['month_range']} is the {note[0].lower() + note[1:]}.", f" {beat['month_range']}: {note}.")
    o = f.best_offer()
    cta = H(f, f"Want me to block a date to draft a festival package around '{o}'?" if o else "Want me to draft a festival plan?",
            f"'{o}' ke around festival package draft karne ke liye date block kar doon?" if o else "Festival plan draft kar doon?")
    return hook, cta, "binary_yes_no", "Festival trigger with timing judgment (lead time / category relevance) — restraint over spam."


def b_ipl(f: Facts):
    pl = f.payload
    t = parse_date(pl.get("match_time_iso"))
    tm = re.search(r"T(\d{2}):(\d{2})", pl.get("match_time_iso", "") or "")
    when = ""
    if tm:
        h = int(tm.group(1))
        when = f"{h - 12 if h > 12 else h}:{tm.group(2)}{'pm' if h >= 12 else 'am'}"
    hook = H(f, f"{pl.get('match', 'IPL match')} today{' at ' + when if when else ''}, {pl.get('venue', '')}.",
             f"aaj {pl.get('match', 'IPL match')}{' ' + when + ' baje' if when else ''}, {pl.get('venue', '')}.")
    d = f.digest_item or {}
    summ = d.get("summary") or ""
    down = re.search(r"down (\d+)%", summ)
    up = re.search(r"\+(\d+)%", summ)
    o = f.best_offer()
    if pl.get("is_weeknight") is False:
        if down:
            hook += H(f, f" Heads-up: on weekend match nights people watch at home — Saturday IPL games pull restaurant covers down {down.group(1)}%"
                         + (f", while weeknight games add +{up.group(1)}%" if up else "") + ". So skip the dine-in promo tonight.",
                      f" Ek zaroori baat: weekend match pe log ghar pe dekhte hain — Saturday IPL games pe restaurant covers {down.group(1)}% neeche jaate hain"
                         + (f", weeknight games pe +{up.group(1)}%" if up else "") + ". Toh aaj dine-in promo skip karein.")
        else:
            hook += H(f, " Weekend matches tend to keep people home, so I'd skip a dine-in promo tonight.",
                      " Weekend match pe log ghar pe dekhte hain, toh aaj dine-in promo skip karein.")
        cta = H(f, f"Want me to run '{o}' as a delivery-only match special instead — Google post + WhatsApp broadcast, live in 10 min?" if o
                   else "Want me to set up a delivery-only match special instead — Google post + WhatsApp broadcast, live in 10 min?",
                f"Uski jagah '{o}' ko delivery-only match special bana doon — Google post + WhatsApp broadcast, 10 min mein live?" if o
                   else "Uski jagah delivery-only match special bana doon — Google post + WhatsApp broadcast, 10 min mein live?")
    else:
        if up:
            hook += H(f, f" Weeknight IPL games lift restaurant covers +{up.group(1)}% — tonight is worth a push.",
                      f" Weeknight IPL games pe restaurant covers +{up.group(1)}% badhte hain — aaj push karna banta hai.")
        cta = H(f, f"Want me to post a match-night '{o}' combo before the toss — live in 10 min?" if o else "Want me to post a match-night combo before the toss — live in 10 min?",
                f"Toss se pehle match-night '{o}' combo post kar doon — 10 min mein live?" if o else "Toss se pehle match-night combo post kar doon — 10 min mein live?")
    _ = t
    return hook, cta, "binary_yes_no", "IPL match-day with data-backed judgment on weekend vs weeknight."


def b_review_theme(f: Facts):
    pl = f.payload
    if f.placeholder or not pl.get("theme"):
        neg = next((r for r in f.review_themes if r.get("sentiment") == "neg"), None)
        if not neg:
            return b_generic(f)
        pl = neg
    hook = H(f, f"{pl.get('occurrences_30d')} reviews in the last 30 days mention {humanize(pl.get('theme'))}"
                + (f" (trend: {pl['trend']})" if pl.get("trend") else "") + f" — e.g. \"{pl.get('common_quote')}\".",
             f"pichhle 30 din mein {pl.get('occurrences_30d')} reviews mein {humanize(pl.get('theme'))} ki baat aayi hai"
                + (f" (trend: {pl['trend']})" if pl.get("trend") else "") + f" — jaise \"{pl.get('common_quote')}\".")
    cta = H(f, "Want me to draft a calm public reply you can post on these reviews?", "Kya main in reviews ke liye ek shaant public reply draft kar doon?")
    return hook, cta, "binary_yes_no", "Emerging negative review theme with real count and quote; reputation loss-aversion."


def b_milestone(f: Facts):
    pl = f.payload
    if not f.placeholder and pl.get("value_now") is not None:
        gap = (pl.get("milestone_value") or 0) - pl["value_now"]
        metric = {"review_count": "reviews"}.get(pl.get("metric"), humanize(pl.get("metric", "")))
        hook = H(f, f"you're at {num(pl['value_now'])} {metric}"
                    + (f" — just {gap} away from {num(pl['milestone_value'])}." if gap > 0 else "."),
                 f"aapke {num(pl['value_now'])} {metric} ho gaye hain"
                    + (f" — {num(pl['milestone_value'])} se sirf {gap} door." if gap > 0 else "."))
        cta = H(f, "Want me to draft a review request your regulars get after their next visit?", "Regulars ke liye ek review-request message draft kar doon?")
    else:
        pa = perf_anchor(f)
        hook = H(f, "a number worth celebrating: ", "ek number jo celebrate karne layak hai: ") + (pa[0].lower() + pa[1:] if pa else "")
        cta = H(f, "Want me to turn it into a thank-you post for your customers?", "Isse customers ke liye thank-you post bana doon?")
    return hook, cta, "binary_yes_no", "Milestone (imminent) — progress + social-proof lever."


def b_planning(f: Facts):
    pl = f.payload
    topic = humanize(pl.get("intent_topic", "your plan"))
    last_vera = next((h.get("body") for h in reversed(f.history) if h.get("from") == "vera"), None)
    o = f.active_offers[0] if f.active_offers else None
    spec = None
    if last_vera:
        spec = next((sn.strip() for sn in re.split(r"(?<=[.!?])\s+", last_vera) if sum(ch.isdigit() for ch in sn) >= 2 and "?" not in sn
                     and ("₹" in sn or re.match(r"(Suggest|I suggest|Plan:)", sn.strip()))), None)
    if spec:
        spec = re.sub(r"^(Suggest(ed)?|I suggest|How about)\s+", "", spec).rstrip(".")
        draft = H(f, f"picking up on the {topic}: drafted exactly as discussed — {spec}. The Google post and a WhatsApp version for your members are ready.",
                  f"{topic} pe aage badhte hain: jaisa discuss hua — {spec}. Google post aur members ke liye WhatsApp version ready hai.")
    elif o:
        draft = H(f, f"here's a first cut for the {topic}: built on your '{o}' price, packaged for {f.locality} offices/groups, ordered a day ahead. I've drafted the Google post and a WhatsApp version.",
                  f"{topic} ka first draft taiyaar hai: aapke '{o}' price pe, {f.locality} ke offices/groups ke liye, ek din pehle order. Google post aur WhatsApp version draft kar diya hai.")
    else:
        draft = H(f, f"here's a first cut for the {topic} — I've drafted the Google post and a WhatsApp version for your regulars.",
                  f"{topic} ka first draft taiyaar hai — Google post aur regulars ke liye WhatsApp version draft kar diya hai.")
    cta = H(f, "Reply CONFIRM and I'll publish both today.", "CONFIRM bolein toh dono aaj hi publish kar doon.")
    return draft, cta, "binary_confirm_cancel", "Merchant already expressed intent — switch to action mode with a ready draft, no qualifying questions."


def b_gbp_unverified(f: Facts):
    pl = f.payload
    up = pl.get("estimated_uplift_pct")
    path = humanize(pl.get("verification_path", "")) if pl.get("verification_path") else ""
    hook = H(f, "your Google profile is still unverified"
                + (f" — verified listings in your category see an estimated {pct(up)} uplift in visibility" if up else "") + ". "
                + (f"Verification is via {path.replace(' or ', ' or ')}." if path else ""),
             "aapka Google profile abhi bhi unverified hai"
                + (f" — verified listings ko estimated {pct(up)} zyada visibility milti hai" if up else "") + ". "
                + (f"Verification {path} se hota hai." if path else ""))
    if f.perf.get("calls") is not None:
        hook = hook.strip() + H(f, f" Right now the profile brings you {num(f.perf['calls'])} calls a month — verification is the cheapest way to grow that.",
                                f" Abhi profile se mahine mein {num(f.perf['calls'])} calls aati hain — verification usse badhane ka sabse aasaan tareeka hai.")
    cta = H(f, "Reply YES and I'll start the verification for you today.", "YES bolein toh main aaj hi verification start kar doon.")
    return hook.strip(), cta, "binary_yes_no", "Unverified GBP; quantified uplift from trigger; effort externalization."


def b_competitor(f: Facts):
    pl = f.payload
    if f.placeholder or not pl.get("competitor_name"):
        hook = H(f, f"a new {f.cat.rstrip('s')} listing has come up near {f.locality} (details are limited). ",
                 f"{f.locality} ke paas ek naya {f.cat.rstrip('s')} listing aaya hai (details abhi limited). ") + perf_anchor(f)
    else:
        their = pl.get("their_offer")
        mine = f.active_offers[0] if f.active_offers else None
        hook = H(f, f"{pl['competitor_name']} opened {pl.get('distance_km')} km from you on {nice_date(pl.get('opened_date'))}"
                    + (f", leading with '{their}'" if their else "") + (f" vs your '{mine}'" if mine and their else "") + ".",
                 f"{pl['competitor_name']} aapse {pl.get('distance_km')} km door {nice_date(pl.get('opened_date'))} ko khula hai"
                    + (f", '{their}' ke saath" if their else "") + (f" — aapka '{mine}' hai" if mine and their else "") + ".")
        pos = next((r for r in f.review_themes if r.get("sentiment") == "pos"), None)
        if pos:
            hook += H(f, f" No need to match on price — your reviews already say \"{pos.get('common_quote')}\".",
                      f" Price match karne ki zaroorat nahi — aapke reviews keh rahe hain \"{pos.get('common_quote')}\".")
    cta = H(f, "Want me to draft a Google post that leans on what they can't copy?", "Kya main ek Google post draft karun jo aapki unique strength dikhaye?")
    return hook, cta, "binary_yes_no", "Competitor opened nearby; curiosity + differentiation instead of a price war."


def b_cat_seasonal(f: Facts):
    pl = f.payload
    trends = pl.get("trends") or []
    pretty = []
    for t in trends:
        m = re.match(r"(.+?)_demand_([+-]\d+)", t)
        pretty.append(f"{m.group(1).replace('_', '/')} {m.group(2)}%" if m else humanize(t))
    d = f.digest_by_kind("seasonal")
    hook = H(f, f"the {humanize(pl.get('season', 'seasonal'))} shift is showing: " + ", ".join(pretty)
                + (f" ({d['source']})" if d else "") + ".",
             f"{humanize(pl.get('season', 'season'))} ka shift dikh raha hai: " + ", ".join(pretty)
                + (f" ({d['source']})" if d else "") + ".")
    rep = f.agg.get("repeat_customer_pct")
    if rep:
        hook += H(f, f" With {pct(rep)} repeat customers, a shelf + WhatsApp refresh pays back fast.",
                  f" Aapke {pct(rep)} repeat customers hain — shelf + WhatsApp refresh jaldi kaam karega.")
    cta = H(f, "Want me to draft a 'summer essentials' list you can send to your regulars?", "Regulars ke liye 'summer essentials' list draft kar doon?")
    return hook, cta, "binary_yes_no", "Category seasonal demand shift with numbers from trigger; shelf action."


def b_generic(f: Facts):
    hook = perf_anchor(f)
    ol = offer_line(f)
    hook = (hook + " " + ol).strip() or H(f, "quick update on your profile.", "aapke profile pe quick update.")
    cta = H(f, "Want me to draft a Google post around it this week?", "Is hafte iske around ek Google post draft kar doon?")
    return hook, cta, "binary_yes_no", f"Trigger '{f.kind}' had no usable payload; anchored on the merchant's own performance vs peer instead of inventing event details."


# ======================================================================= customer-facing
def _cust_name(f: Facts) -> tuple[str, str | None]:
    name = (f.customer or {}).get("identity", {}).get("name", "") or "there"
    m = re.match(r"(.+?)\s*\(parent:\s*(.+?)\)", name)
    if m:
        return m.group(2).strip(), m.group(1).strip()  # address parent, refer to child
    if name.startswith("("):
        return "there", None
    return name, None


def CH(f: Facts, en: str, hi: str, hindi: str | None = None) -> str:
    if f.cust_lang == "hindi_roman" and hindi:
        return hindi
    return hi if f.cust_lang in ("hinglish", "hindi_roman") else en


def _greet(f: Facts) -> str:
    addr, _ = _cust_name(f)
    reg = regional_greeting(f.customer)
    if f.cust_lang == "hindi_roman":
        nm = addr.replace("Mr. ", "") + " ji" if addr.startswith("Mr.") else addr
        return f"Namaste {nm}"
    return f"{reg} {addr}" if reg else f"Hi {addr}"


def _since_last(f: Facts) -> str:
    lv = (f.customer or {}).get("relationship", {}).get("last_visit")
    d = parse_date(lv)
    if not d:
        return ""
    days = (f.today - d).days
    if days < 20:
        return ""
    months = max(1, round(days / 30))
    return CH(f, f"It's been about {months} month{'s' if months > 1 else ''} since your last visit ({nice_date(lv)}).",
              f"Aapki last visit ({nice_date(lv)}) ko lagbhag {months} mahine ho gaye.",
              f"Aapki pichhli visit ({nice_date(lv)}) ko lagbhag {months} mahine ho gaye hain.")


def _slots(f: Facts, key: str = "available_slots") -> list[str]:
    return [s.get("label") for s in f.payload.get(key) or [] if s.get("label")]


def _slot_cta(f: Facts, slots: list[str]) -> tuple[str, str]:
    if len(slots) >= 2:
        opts = CH(f, f"{slots[0]} or {slots[1]}", f"{slots[0]} ya {slots[1]}")
        return (CH(f, f"Slots open: {opts}.", f"Aapke liye slots ready hain: {opts}."),
                CH(f, "Reply 1 for the first, 2 for the second, or tell us a time that suits you.",
                   "Pehla slot ke liye 1, doosra ke liye 2 reply karein, ya apna time bataiye."))
    if len(slots) == 1:
        return (CH(f, f"Next slot: {slots[0]}.", f"Agla slot: {slots[0]}."),
                CH(f, "Reply YES to book it.", "Book karne ke liye YES reply karein."))
    return ("", CH(f, "Reply YES and we'll share a couple of slots that suit you.", "YES reply karein, hum aapke hisaab se slots bhej denge."))


def c_recall(f: Facts):
    pl = f.payload
    svc = humanize(pl.get("service_due", "")) if pl.get("service_due") else None
    o = f.active_offers[0] if f.active_offers else f.best_offer()
    if svc and not f.placeholder:
        due = CH(f, f"Your {svc} is due" + (f" ({nice_date(pl['due_date'])})" if pl.get("due_date") else "") + ".",
                 f"Aapka {svc} due hai" + (f" ({nice_date(pl['due_date'])})" if pl.get("due_date") else "") + ".")
    else:
        due = CH(f, "It's a good time for your next visit.", "Agli visit ka sahi time aa gaya hai.")
    slots_line, cta = _slot_cta(f, _slots(f))
    price = CH(f, f" {o} is on for you." if o else "", f" Aapke liye {o} available hai." if o else "")
    hook = f"{_since_last(f)} {due} {slots_line}{price}".strip()
    return hook, cta, "multi_choice_slot" if len(_slots(f)) >= 2 else "binary_yes_no", "Customer recall, sent on the merchant's behalf with real slots + active offer; honors language pref."


def c_lapsed(f: Facts):
    pl = f.payload
    o = f.active_offers[0] if f.active_offers else f.best_offer()
    if pl.get("days_since_last_visit"):
        gap = CH(f, f"It's been {pl['days_since_last_visit']} days since your last session.", f"Aapke last session ko {pl['days_since_last_visit']} din ho gaye.")
    else:
        gap = _since_last(f)
    focus = ""
    if pl.get("previous_focus"):
        months = pl.get("previous_membership_months")
        focus = CH(f, f" Your {months} months with us built real momentum on your {humanize(pl['previous_focus'])} goal." if months
                      else f" Your {humanize(pl['previous_focus'])} goal is still very doable.",
                   f" Aapke {months} mahine ki mehnat se {humanize(pl['previous_focus'])} goal pe achha momentum bana tha." if months
                      else f" Aapka {humanize(pl['previous_focus'])} goal abhi bhi poora ho sakta hai.")
    offer = CH(f, f" Our '{o}' offer is open for you if you'd like to restart." if o else "", f" Restart karna ho toh '{o}' offer aapke liye open hai." if o else "")
    if f.cat in ("gyms", "salons") and pl.get("days_since_last_visit"):
        gap = gap.rstrip(".") + CH(f, " — happens to most members, no judgment.", " — sabke saath hota hai, koi baat nahi.")
    if f.cat in ("pharmacies", "restaurants"):
        cta = CH(f, "Reply YES and we'll share the details.", "YES reply karein, hum details bhej denge.")
    else:
        cta = CH(f, "Reply YES and we'll hold a slot for you this week — no commitment.", "YES reply karein, hum is hafte aapke liye slot hold kar lenge — koi commitment nahi.")
    return (gap + focus + offer).strip(), cta, "binary_yes_no", "Lapsed customer win-back with real gap + offer; no guilt, single YES."


def c_appointment(f: Facts):
    pl = f.payload
    when = pl.get("slot_label") or pl.get("time_label")
    hook = CH(f, "a reminder that your appointment with us is tomorrow" + (f", {when}" if when else "") + ".",
              "yaad dilana tha — kal aapka hamare yahan appointment hai" + (f", {when}" if when else "") + ".")
    cta = CH(f, "Reply 1 to confirm or 2 to reschedule.", "Confirm ke liye 1, reschedule ke liye 2 reply karein.")
    return hook, cta, "multi_choice_slot", "Appointment-tomorrow reminder; no invented time when payload lacks it."


def c_refill(f: Facts):
    pl = f.payload
    mols = pl.get("molecule_list") or []
    if f.cat != "pharmacies" or not mols:
        return c_recall(f)
    ml = ", ".join(mols[:-1]) + (f" {CH(f, 'and', 'aur')} " + mols[-1] if len(mols) > 1 else mols[0])
    runs = nice_date(pl.get("stock_runs_out_iso"))
    hook = CH(f, f"your {ml} will run out around {runs} (last refill {nice_date(pl.get('last_refill'))}).",
              f"aapki {ml} ki dawai {runs} tak khatam ho jayegi (last refill {nice_date(pl.get('last_refill'))}).",
              f"aapki {ml} ki dawai {runs} tak khatam ho jayegi (pichhli refill {nice_date(pl.get('last_refill'))}).")
    recall = next((d for d in f.category.get("digest") or [] if d.get("kind") == "alert" and any(m in d.get("title", "").lower() for m in mols)), None)
    if recall:
        hook += CH(f, " We'll make sure your pack isn't from the recalled batch.", " Hum check kar lenge ki aapka pack recalled batch ka na ho.",
                   " Hum dhyaan rakhenge ki aapka pack recall wale batch ka na ho.")
    perks = [o for o in f.active_offers if "Delivery" in o or "Senior" in o]
    if perks:
        hook += " " + " + ".join(perks) + "."
    saved = pl.get("delivery_address_saved")
    cta = CH(f, "Reply YES and we'll deliver to your saved address." if saved else "Reply YES and we'll keep it packed for you.",
             "YES reply karein, saved address pe delivery kar denge." if saved else "YES reply karein, hum pack karke rakh denge.",
             "Haan ke liye YES likhiye, hum saved address pe pahuncha denge." if saved else "Haan ke liye YES likhiye, hum pack karke rakh denge.")
    return hook, cta, "binary_yes_no", "Chronic refill due with molecules + run-out date; cross-checked against active recall; senior-friendly."


def c_trial(f: Facts):
    pl = f.payload
    addr, child = _cust_name(f)
    who = child or CH(f, "you", "aap")
    slots = _slots(f, "next_session_options")
    hook = CH(f, f"thanks for bringing {who} to the trial on {nice_date(pl.get('trial_date'))}." if child else f"thanks for trying us on {nice_date(pl.get('trial_date'))}.",
              f"{nice_date(pl.get('trial_date'))} ko {who} ke trial ke liye shukriya." if child else f"{nice_date(pl.get('trial_date'))} ke trial ke liye shukriya.")
    sl, cta = _slot_cta(f, slots)
    o = f.active_offers[0] if f.active_offers else None
    if o:
        sl += CH(f, f" {o} if you'd like to continue.", f" Continue karna ho toh {o}.")
    return f"{hook} {sl}".strip(), cta, "binary_yes_no", "Trial follow-up with the real next-session option; parent addressed for kids."


def _program(code) -> str:
    s = str(code or "prep_program")
    m = re.match(r"(.+?)_(\d+)\s*day$", s)
    return f"{m.group(2)}-day {humanize(m.group(1))}" if m else humanize(s)


def c_wedding(f: Facts):
    pl = f.payload
    hook = CH(f, f"{pl.get('days_to_wedding')} days to your big day on {nice_date(pl.get('wedding_date'))}!"
                 + (f" Since your bridal trial on {nice_date(pl.get('trial_completed'))}, the next step is our {_program(pl.get('next_step_window_open'))} — this is the right window to start it." if pl.get("trial_completed") else ""),
              f"{nice_date(pl.get('wedding_date'))} ki shaadi mein {pl.get('days_to_wedding')} din!"
                 + (f" {nice_date(pl.get('trial_completed'))} ke bridal trial ke baad agla step: {_program(pl.get('next_step_window_open'))} — shuru karne ka sahi time abhi hai." if pl.get("trial_completed") else ""))
    cta = CH(f, "Want us to pencil you in? Reply YES.", "Aapke liye slot pencil kar dein? YES reply karein.")
    return hook, cta, "binary_yes_no", "Bridal follow-up anchored on wedding date + completed trial; next-step program."


MERCHANT_BUILDERS: dict[str, Builder] = {
    "research_digest": b_research, "category_research_digest_release": b_research, "research_digest_release": b_research,
    "category_trend_movement": b_research,
    "regulation_change": b_compliance, "compliance_alert": b_compliance,
    "supply_alert": b_supply,
    "cde_opportunity": b_cde,
    "perf_dip": b_perf_dip, "perf_spike": b_perf_spike, "seasonal_perf_dip": b_seasonal_dip,
    "renewal_due": b_renewal, "winback_eligible": b_winback, "dormant_with_vera": b_dormant,
    "curious_ask_due": b_curious, "scheduled_recurring": b_curious,
    "festival_upcoming": b_festival, "ipl_match_today": b_ipl,
    "review_theme_emerged": b_review_theme, "milestone_reached": b_milestone,
    "active_planning_intent": b_planning,
    "gbp_unverified": b_gbp_unverified, "competitor_opened": b_competitor,
    "category_seasonal": b_cat_seasonal,
}

CUSTOMER_BUILDERS: dict[str, Builder] = {
    "recall_due": c_recall, "customer_lapsed_soft": c_lapsed, "customer_lapsed_hard": c_lapsed,
    "appointment_tomorrow": c_appointment, "chronic_refill_due": c_refill,
    "trial_followup": c_trial, "wedding_package_followup": c_wedding,
}


def is_customer_facing(f: Facts) -> bool:
    return f.trigger.get("scope") == "customer" and f.customer is not None


def build(f: Facts) -> dict:
    customer_facing = is_customer_facing(f)
    if customer_facing:
        fn = CUSTOMER_BUILDERS.get(f.kind, c_lapsed)
        hook, cta_line, cta, why = fn(f)
        greet = _greet(f)
        emoji = {"dentists": " 🦷", "salons": " 💇", "gyms": " 💪", "pharmacies": "", "restaurants": " 🍽️"}.get(f.cat, "")
        owner = (f.merchant.get("identity") or {}).get("owner_first_name")
        if owner and f.cat in ("salons", "gyms", "restaurants") and owner.lower() not in f.biz.lower():
            intro = CH(f, f"{greet}, {owner} from {f.biz} here{emoji}.", f"{greet}, main {owner}, {f.biz} se{emoji}.")
        else:
            intro = CH(f, f"{greet}, {f.biz} here{emoji}.", f"{greet}, {f.biz} se{emoji}.")
        body = f"{intro} {hook[0].upper() + hook[1:] if hook else ''} {cta_line}".replace("  ", " ").strip()
        params = [greet, f.biz, hook, cta_line]
        send_as = "merchant_on_behalf"
    else:
        fn = MERCHANT_BUILDERS.get(f.kind, b_generic)
        hook, cta_line, cta, why = fn(f)
        fw = hook.split(" ", 1)[0] if hook else ""
        if fw in ("Your", "Aapka", "Aapke", "Aapki", "Pichhle", "Abhi", "Is", "It's"):
            hook = hook[0].lower() + hook[1:]
        body = f"{f.salutation}, {hook} {cta_line}".replace("  ", " ").strip()
        params = [f.salutation, hook, cta_line]
        send_as = "vera"
    template = ("merchant_" if customer_facing else "vera_") + (f.kind or "generic") + "_v1"
    return {"body": body, "cta": cta, "send_as": send_as, "template_name": template,
            "template_params": params, "rationale": why}
