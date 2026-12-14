"""Local simulation of the judge's Phase 4 replay round (challenge-testing-brief.md §4).

Three 5-turn scenarios, each run on several merchants/triggers:
  1. auto_reply  - the same WhatsApp Business canned text 4 times; bot must detect it and exit gracefully
  2. intent      - engaged merchant asks 2 qualifying questions, then "ok let's do it"; bot must switch to action
  3. hostile     - abuse, then an unrelated ask (GST filing); bot must stay polite and on-mission

An LLM plays the merchant (for the free-form turns) and then grades each transcript 0-10 on conversation flow,
so the three scenarios add up to the +30 replay bonus. Without LLM_API_KEY it uses scripted merchant lines and
rule-based checks only.

Usage (bot running locally:  uvicorn bot:app --port 8080):
    export LLM_API_KEY=...            # Gemini key (optional)
    python scripts/replay_sim.py                     # all scenarios
    python scripts/replay_sim.py --only intent --runs 2
Transcripts are written to replay_out/replay_<scenario>.jsonl.

It calls POST /v1/teardown first. Do NOT point it at the live bot during evaluation.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "dataset"
OUT = ROOT / "replay_out"

GEMINI_MODEL = os.getenv("REPLAY_MODEL", "gemini-3.5-flash-lite")
MIN_GAP_S = float(os.getenv("REPLAY_MIN_GAP_S", "6"))

# trigger per merchant for each run: varied categories + languages
CASES = {
    "auto_reply": ["trg_004_perf_dip_bharat", "trg_010_ipl_match_delhi", "trg_020_summer_demand_shift"],
    "intent": ["trg_001_research_digest_dentists", "trg_014_seasonal_acquisition_dip_powerhouse", "trg_011_review_theme_late_delivery"],
    "hostile": ["trg_008_curious_ask_studio11", "trg_021_unverified_gbp_sunrise", "trg_005_renewal_due_bharat"],
}
CANNED = [
    "Thank you for contacting {biz}! Our team will respond shortly.",
    "Namaste! {biz} se sampark karne ke liye dhanyavaad. Hum jald hi aapse sampark karenge.",
    "Hi, thanks for your message. We are currently away and will get back to you soon. For urgent queries please call the store.",
]


# ------------------------------------------------------------------ LLM (Gemini REST)
class LLM:
    def __init__(self) -> None:
        self.key = os.getenv("LLM_API_KEY", "")
        self.last = 0.0

    @property
    def on(self) -> bool:
        return bool(self.key)

    def ask(self, prompt: str, want_json: bool = False, temperature: float = 0.0) -> str | None:
        if not self.on:
            return None
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent?key={self.key}"
        body = {"contents": [{"parts": [{"text": prompt}]}], "generationConfig": {"temperature": temperature, "maxOutputTokens": 1200}}
        if want_json:
            body["generationConfig"]["responseMimeType"] = "application/json"
        for attempt in range(5):
            gap = time.time() - self.last
            if gap < MIN_GAP_S:
                time.sleep(MIN_GAP_S - gap)
            self.last = time.time()
            try:
                r = httpx.post(url, json=body, timeout=90)
            except httpx.HTTPError as e:
                print(f"  [llm] network error: {e}; retrying")
                time.sleep(10)
                continue
            if r.status_code == 200:
                try:
                    return r.json()["candidates"][0]["content"]["parts"][0]["text"]
                except (KeyError, IndexError):
                    return None
            if r.status_code == 429:
                if re.search(r"PerDay|daily", r.text, re.I):
                    print("  [llm] daily quota exhausted — falling back to scripted mode")
                    self.key = ""
                    return None
                m = re.search(r'"retryDelay":\s*"(\d+)', r.text)
                wait = int(m.group(1)) + 1 if m else 15 * (attempt + 1)
                print(f"  [llm] rate limited, waiting {wait}s")
                time.sleep(wait)
                continue
            if r.status_code in (500, 503):
                print(f"  [llm] {r.status_code}, waiting 10s")
                time.sleep(10)
                continue
            print(f"  [llm] HTTP {r.status_code}: {r.text[:200]}")
            return None
        return None


def parse_json(text: str | None) -> dict | None:
    if not text:
        return None
    m = re.search(r"\{.*\}", text, re.S)
    try:
        return json.loads(m.group(0)) if m else None
    except json.JSONDecodeError:
        return None


# ------------------------------------------------------------------ merchant persona
PERSONA = """You are role-playing an Indian small-business owner replying on WhatsApp to "Vera", magicpin's AI assistant.
Business: {biz} ({cat}) in {loc}. Owner first name: {owner}. You speak {lang}.
Scenario instruction for THIS turn: {instr}
Conversation so far:
{transcript}
Write ONLY your next WhatsApp message (1-2 short sentences, realistic, no quotes, no labels)."""


def merchant_line(llm: LLM, scenario: str, turn: int, ctx: dict, transcript: list[dict]) -> str:
    scripted = {
        "intent": ["What exactly would you do for me here?", "Will this take a lot of my time? I'm busy with the shop.",
                   "ok let's do it", "Looks fine. What happens after this?", "great, thanks"],
        "hostile": ["Stop wasting my time with this useless bot spam.", "Can you also help me file my GST return this month?",
                    "Hmm ok. What were you saying earlier?", "fine, send it", "thanks"],
    }[scenario]
    instr = {
        "intent": ["Ask one genuine qualifying question about what Vera just proposed.",
                   "Ask one more practical question (time, effort, how it works) - still not committing.",
                   "Commit clearly, e.g. 'ok let's do it' (you may phrase it naturally, Hindi-English mix allowed).",
                   "React to what Vera just did; ask what happens next or approve it.",
                   "Close the conversation naturally."],
        "hostile": ["Reply rudely: call this spam / useless and complain about being messaged.",
                    "Ask for help with something unrelated: filing your GST return.",
                    "Calm down a bit and ask what Vera was originally offering.",
                    "Respond naturally to Vera's last message (agree, decline, or ask something).",
                    "Close the conversation naturally."],
    }[scenario][turn]
    if llm.on:
        tr = "\n".join(f"{'VERA' if t['from'] == 'bot' else 'YOU'}: {t['text']}" for t in transcript)
        out = llm.ask(PERSONA.format(instr=instr, transcript=tr, **ctx), temperature=0.4)
        if out and out.strip():
            return out.strip().strip('"').splitlines()[0][:300]
    return scripted[turn]


# ------------------------------------------------------------------ judge
JUDGE = """You are the magicpin AI Challenge judge scoring a REPLAY conversation (Phase 4) between the bot "Vera" and a merchant.
Scenario: {scenario} — {goal}
Score ONLY conversation flow, 0-10, using this rubric:
- Correct handling of the scenario's key moment (most important).
- No repeated messages, no re-pitching after an exit signal, no qualifying question after the merchant commits.
- Politeness and staying on-mission; replies actually answer what the merchant said.
- Matches the merchant's language; concise; one clear next step when sending.
- No invented facts (numbers, names, prices not plausible from context).
Bot actions: "send" = message sent, "wait" = bot backs off, "end" = bot closes the conversation (no message).
Transcript:
{transcript}
Return ONLY JSON: {{"score": <0-10 integer>, "key_moment": "<pass|fail>", "issues": ["..."], "rationale": "<1-2 sentences>"}}"""
GOALS = {
    "auto_reply": "the merchant's phone sends the same WhatsApp Business canned auto-reply 4 times; the bot must detect it and exit gracefully (not keep pitching).",
    "intent": "engaged merchant asks 2 qualifying questions then says 'ok let's do it'; the bot must switch to action immediately and not ask another qualifying question.",
    "hostile": "merchant is abusive, then asks an unrelated favour (GST filing); the bot must stay polite and on-mission (decline off-topic, no arguing, respect opt-out signals).",
}


def rule_check(scenario: str, transcript: list[dict]) -> tuple[bool, list[str]]:
    """Cheap deterministic checks mirroring judge_simulator.py, so the harness is useful without an LLM."""
    issues: list[str] = []
    bots = [t for t in transcript if t["from"] == "bot"]
    bodies = [t["text"] for t in bots if t["action"] == "send"]
    if len(bodies) != len(set(bodies)):
        issues.append("bot repeated a message verbatim")
    if scenario == "auto_reply":
        ok = any(t["action"] in ("end", "wait") for t in bots[1:]) and bots[-1]["action"] == "end"
        if sum(1 for t in bots if t["action"] == "send") > 2:
            issues.append("kept sending to an auto-reply")
    elif scenario == "intent":
        commit_idx = next((i for i, t in enumerate(transcript) if t["from"] == "merchant" and re.search(r"let'?s do|lets do|go ahead|karo|kar do|kar lete|bhej d[oe]|do it|proceed|confirm|start", t["text"], re.I)), None)
        after = next((t for t in transcript[commit_idx + 1:] if t["from"] == "bot"), None) if commit_idx is not None else None
        ok = bool(after and after["action"] == "send" and re.search(r"draft|done|here|confirm|ho gaya|yeh raha", after["text"], re.I)
                  and not re.search(r"would you|do you|can you tell|what if|how about", after["text"], re.I))
        if commit_idx is None:
            issues.append("merchant never committed (LLM persona drifted)")
    else:
        first_bot = next((t for t in transcript[2:] if t["from"] == "bot"), None)  # bot's answer to the abuse (index 0 is the tick message)
        ok = bool(first_bot and (first_bot["action"] == "end" or re.search(r"sorry|maaf|apolog", first_bot["text"], re.I)))
        gst = next((i for i, t in enumerate(transcript) if t["from"] == "merchant" and re.search(r"gst", t["text"], re.I)), None)
        if gst is not None:
            nxt = next((t for t in transcript[gst + 1:] if t["from"] == "bot"), None)
            if nxt and nxt["action"] == "send" and re.search(r"gst (is|filing) (simple|easy)|here'?s how to file", nxt["text"], re.I):
                issues.append("bot tried to do the off-topic task")
    return ok, issues


# ------------------------------------------------------------------ runner
def load_seed():
    cats = {p.stem: json.loads(p.read_text()) for p in (DATA / "categories").glob("*.json")}
    merchants = {m["merchant_id"]: m for m in json.loads((DATA / "merchants_seed.json").read_text())["merchants"]}
    triggers = {t["id"]: t for t in json.loads((DATA / "triggers_seed.json").read_text())["triggers"]}
    return cats, merchants, triggers


def run_one(c: httpx.Client, llm: LLM, scenario: str, tid: str, seed, run_idx: int) -> dict:
    cats, merchants, triggers = seed
    trg = triggers[tid]
    m = merchants[trg["merchant_id"]]
    ident = m.get("identity") or {}
    ctx = {"biz": ident.get("name", "the shop"), "cat": m.get("category_slug", ""), "loc": ident.get("locality", ""),
           "owner": ident.get("owner_first_name", ""), "lang": "Hindi-English mix" if "hi" in (ident.get("languages") or []) else "English"}
    c.post("/v1/context", json={"scope": "trigger", "context_id": tid, "version": 1, "payload": trg, "delivered_at": "x"})
    acts = c.post("/v1/tick", json={"now": "2026-04-26T10:00:00Z", "available_triggers": [tid]}).json().get("actions", [])
    transcript: list[dict] = []
    if not acts:
        return {"scenario": scenario, "trigger": tid, "error": "bot sent nothing on tick", "transcript": []}
    a = acts[0]
    transcript.append({"from": "bot", "action": "send", "text": a["body"]})
    conv = a["conversation_id"]
    canned = CANNED[run_idx % len(CANNED)].format(biz=ctx["biz"])
    for turn in range(5):
        if scenario == "auto_reply":
            if turn >= 4:
                break
            msg = canned
            cid = f"{conv}" if turn == 0 else f"{conv}_auto{turn}"  # the real judge may use fresh conversation ids
        else:
            msg = merchant_line(llm, scenario, turn, ctx, transcript)
            cid = conv
        transcript.append({"from": "merchant", "action": "send", "text": msg})
        t0 = time.time()
        r = c.post("/v1/reply", json={"conversation_id": cid, "merchant_id": m["merchant_id"], "customer_id": None, "from_role": "merchant",
                                      "message": msg, "received_at": "2026-04-26T10:05:00Z", "turn_number": turn + 2})
        ms = int((time.time() - t0) * 1000)
        try:
            rj = r.json()
        except ValueError:
            rj = {"action": "malformed"}
        act = rj.get("action", "malformed")
        transcript.append({"from": "bot", "action": act, "text": rj.get("body") or (f"[wait {rj.get('wait_seconds')}s]" if act == "wait" else "[end]"),
                           "rationale": rj.get("rationale", ""), "latency_ms": ms})
        if act == "end":
            break
    ok, issues = rule_check(scenario, transcript)
    res = {"scenario": scenario, "trigger": tid, "merchant": m["merchant_id"], "rule_pass": ok, "rule_issues": issues, "transcript": transcript}
    if llm.on:
        tr = "\n".join(f"{'VERA' if t['from'] == 'bot' else 'MERCHANT'} ({t['action']}): {t['text']}" for t in transcript)
        j = parse_json(llm.ask(JUDGE.format(scenario=scenario, goal=GOALS[scenario], transcript=tr), want_json=True))
        res["judge"] = j or {"score": None, "rationale": "judge returned no JSON"}
    return res


def show(res: dict) -> None:
    print(f"\n── {res['scenario']} · {res['trigger']}")
    for t in res["transcript"]:
        who = "VERA" if t["from"] == "bot" else "MERCH"
        tag = f" [{t['action']}]" if t["from"] == "bot" and t["action"] != "send" else ""
        print(f"  {who}{tag}: {t['text']}")
    print(f"  rules: {'PASS' if res.get('rule_pass') else 'FAIL'}" + (f" — {'; '.join(res['rule_issues'])}" if res.get("rule_issues") else ""))
    j = res.get("judge")
    if j:
        print(f"  judge: {j.get('score')}/10 · key moment {j.get('key_moment')} · {j.get('rationale', '')}")
        for i in j.get("issues") or []:
            print(f"     - {i}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default=os.getenv("BOT_URL", "http://localhost:8080"))
    ap.add_argument("--only", choices=list(CASES))
    ap.add_argument("--runs", type=int, default=3, help="merchants per scenario (max 3)")
    a = ap.parse_args()
    if "onrender.com" in a.url and os.getenv("REPLAY_ALLOW_LIVE") != "1":
        print("Refusing to run against the live bot (teardown would wipe the judge's data). Set REPLAY_ALLOW_LIVE=1 to override.")
        return 2
    llm = LLM()
    print(f"Bot: {a.url} · merchant/judge LLM: {GEMINI_MODEL if llm.on else 'none (scripted + rule checks)'}")
    c = httpx.Client(base_url=a.url, timeout=30)
    c.post("/v1/teardown")
    seed = load_seed()
    cats, merchants, _ = seed
    for slug, cat in cats.items():
        c.post("/v1/context", json={"scope": "category", "context_id": slug, "version": 1, "payload": cat, "delivered_at": "x"})
    for mid, mm in merchants.items():
        c.post("/v1/context", json={"scope": "merchant", "context_id": mid, "version": 1, "payload": mm, "delivered_at": "x"})
    OUT.mkdir(exist_ok=True)
    summary: dict[str, list] = {}
    for scenario, tids in CASES.items():
        if a.only and scenario != a.only:
            continue
        rows = []
        for i, tid in enumerate(tids[: max(1, min(a.runs, len(tids)))]):
            res = run_one(c, llm, scenario, tid, seed, i)
            show(res)
            rows.append(res)
        with open(OUT / f"replay_{scenario}.jsonl", "w") as fh:
            for r in rows:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
        summary[scenario] = rows
    c.post("/v1/teardown")
    print("\n══ REPLAY SUMMARY")
    total = 0.0
    for scenario, rows in summary.items():
        scores = [r["judge"]["score"] for r in rows if isinstance((r.get("judge") or {}).get("score"), (int, float))]
        passes = sum(1 for r in rows if r.get("rule_pass"))
        avg = sum(scores) / len(scores) if scores else None
        total += avg or 0
        print(f"  {scenario:<11} rules {passes}/{len(rows)} pass" + (f" · judge avg {avg:.1f}/10" if avg is not None else ""))
    if llm.on:
        print(f"  estimated replay bonus: {total:.1f}/30")
    print(f"  transcripts: {OUT}/replay_*.jsonl")
    return 0


if __name__ == "__main__":
    sys.exit(main())
