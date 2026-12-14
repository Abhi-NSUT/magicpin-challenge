"""Per-trigger-kind framing guidance for the LLM composer."""
from __future__ import annotations

PLAYBOOKS: dict[str, str] = {
    "research_digest": "Lead with the source citation (journal, issue, page) and the one finding that matters; tie it to THIS merchant's patient/customer cohort using their numbers. Lever: curiosity + reciprocity. Offer to pull the abstract and draft a patient-education message.",
    "regulation_change": "Compliance heads-up: name the regulator + circular, the exact change, the deadline and days left. Calm, precise, no alarmism. Lever: loss aversion + effort externalization (offer a short audit checklist).",
    "supply_alert": "Urgent batch recall: molecule, batch numbers, manufacturer, source. Quantify exposure with the merchant's chronic-Rx count. Offer to pull the affected-customer list and draft their replacement note.",
    "cde_opportunity": "Professional development invite: title, organiser, date/time, credits, fee. Peer tone. One ask: reserve a seat.",
    "perf_dip": "State the drop with its exact number and window, name the 1-2 most likely causes visible in signals (unverified, no offer, stale posts), and propose ONE concrete fix. If the payload is empty and the merchant's own deltas are positive, say so honestly — do not invent a drop.",
    "perf_spike": "Celebrate briefly with the exact number; name the likely driver if given; propose doubling down on what worked.",
    "seasonal_perf_dip": "Reframe: the dip is seasonal (cite the seasonal beat), not their fault. Contrarian judgment: focus on retention of existing members rather than spending on acquisition.",
    "renewal_due": "Days left + plan + amount; anchor on what they'd lose using their own 30-day numbers. Single YES.",
    "winback_eligible": "Merchant's plan lapsed: days since expiry, what dropped since, lapsed customers added. Loss aversion, single YES to restart.",
    "dormant_with_vera": "No pitch. Short check-in with one interesting fact about their profile, then ASK the merchant a simple question about their business.",
    "curious_ask_due": "Ask the merchant one easy question about their business this week (e.g., most-asked service); promise to turn the answer into content. Asking-the-merchant lever.",
    "festival_upcoming": "Use judgment on timing: if the festival is far away, suggest planning, not promoting; if the category isn't in category_relevance, say a promo push isn't worth it. Tie to the category seasonal beat and a service+price offer.",
    "ipl_match_today": "Match, time, venue. Add data-backed judgment (e.g., weekend home matches underperform weeknights — cite digest source) and recommend the smarter play (delivery push vs dine-in discount).",
    "review_theme_emerged": "Exact review count, theme, trend and a real quote. Offer to draft a calm public reply / fix. Reputation loss aversion.",
    "milestone_reached": "Exact current value and the milestone gap. Offer a review-request / thank-you post.",
    "active_planning_intent": "The merchant ALREADY said yes. Do NOT ask qualifying questions. Present a concrete ready draft built from their real offers/prices and say what you've prepared; ask only for CONFIRM to publish.",
    "gbp_unverified": "Unverified Google profile: estimated uplift from payload, verification path; offer to start it today.",
    "competitor_opened": "Competitor name, distance, opened date, their offer vs merchant's offer. Advise against a price war; lean on the merchant's real positive review theme. Only use competitor details present in the payload.",
    "category_seasonal": "List the demand shifts with their numbers and source; recommend a shelf + WhatsApp refresh for regulars.",
    "recall_due": "Customer-facing on behalf of the merchant: name, service due + due date, real slots, real active offer price. Multi-choice slot reply is OK.",
    "customer_lapsed_soft": "Customer-facing: warm, no guilt; time since last visit, a real offer, single YES.",
    "customer_lapsed_hard": "Customer-facing: warm win-back; days since last visit, their previous focus, a real offer, single YES.",
    "appointment_tomorrow": "Customer-facing reminder: appointment tomorrow; reply 1 to confirm / 2 to reschedule. Don't invent a time if none is given.",
    "chronic_refill_due": "Customer-facing (pharmacy): molecules, run-out date, last refill, saved delivery address, senior/delivery offers; respectful (ji) for seniors.",
    "trial_followup": "Customer-facing: thank for the trial (address the parent for kids), offer the real next session slot.",
    "wedding_package_followup": "Customer-facing: days to wedding, completed trial, next-step program; single YES.",
}

GENERIC = "Explain clearly why you are messaging now using the trigger; anchor on one verifiable number from the merchant's own data vs peers; one low-friction ask."


def guidance(kind: str) -> str:
    return PLAYBOOKS.get(kind, GENERIC)
