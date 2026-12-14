import json
import os
from pathlib import Path

import pytest

os.environ["LLM_PROVIDER"] = "none"  # tests run on deterministic templates

from fastapi.testclient import TestClient  # noqa: E402

from vera.app import app  # noqa: E402
from vera.facts import build_facts  # noqa: E402
from vera.store import store  # noqa: E402
from vera.validator import validate  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
EXP = ROOT / "dataset" / "expanded"
REQUIRED = {"conversation_id", "merchant_id", "customer_id", "send_as", "trigger_id", "template_name",
            "template_params", "body", "cta", "suppression_key", "rationale"}


def load(kind):
    return {p.stem: json.loads(p.read_text()) for p in sorted((EXP / kind).glob("*.json"))}


@pytest.fixture(scope="module")
def data():
    if not EXP.exists():
        pytest.skip("run: python dataset/generate_dataset.py --seed-dir dataset --out dataset/expanded")
    return {k: load(k) for k in ("categories", "merchants", "customers", "triggers")}


@pytest.fixture()
def client(data):
    store.reset()
    c = TestClient(app)
    for slug, cat in data["categories"].items():
        assert c.post("/v1/context", json={"scope": "category", "context_id": slug, "version": 1, "payload": cat, "delivered_at": "x"}).status_code == 200
    for scope, key in (("merchant", "merchants"), ("customer", "customers")):
        for cid, obj in data[key].items():
            c.post("/v1/context", json={"scope": scope, "context_id": cid, "version": 1, "payload": obj, "delivered_at": "x"})
    return c


def push_trigger(c, trg, v=1):
    return c.post("/v1/context", json={"scope": "trigger", "context_id": trg["id"], "version": v, "payload": trg, "delivered_at": "x"})


def test_healthz_counts_and_versioning(client, data):
    h = client.get("/v1/healthz").json()
    assert h["contexts_loaded"] == {"category": 5, "merchant": 50, "customer": 200, "trigger": 0}
    m = data["merchants"]["m_001_drmeera_dentist_delhi"]
    r = client.post("/v1/context", json={"scope": "merchant", "context_id": m["merchant_id"], "version": 1, "payload": m, "delivered_at": "x"})
    assert r.status_code == 200  # identical re-post is an idempotent no-op
    changed = dict(m, signals=[])
    r = client.post("/v1/context", json={"scope": "merchant", "context_id": m["merchant_id"], "version": 1, "payload": changed, "delivered_at": "x"})
    assert r.status_code == 409 and r.json()["current_version"] == 1
    m2 = dict(m, performance=dict(m["performance"], views=2580))
    assert client.post("/v1/context", json={"scope": "merchant", "context_id": m["merchant_id"], "version": 2, "payload": m2, "delivered_at": "x"}).json()["accepted"]
    assert store.get("merchant", m["merchant_id"])["performance"]["views"] == 2580
    assert client.post("/v1/context", json={"scope": "bogus", "context_id": "x", "version": 1, "payload": {}}).status_code == 400


def test_tick_all_triggers_schema_and_latency(client, data):
    import time
    ids = []
    for t in data["triggers"].values():
        push_trigger(client, t)
        ids.append(t["id"])
    t0 = time.time()
    actions = []
    for i in range(0, len(ids), 20):
        actions += client.post("/v1/tick", json={"now": "2026-04-26T10:30:00Z", "available_triggers": ids[i:i + 20]}).json()["actions"]
    assert time.time() - t0 < 10
    assert actions
    for a in actions:
        assert REQUIRED <= a.keys(), a.keys() - REQUIRED
        assert a["body"] and "http" not in a["body"]
        assert a["send_as"] == ("merchant_on_behalf" if a["customer_id"] else "vera")
    # suppression: re-ticking the same triggers sends nothing new
    sent = {a["suppression_key"] for a in actions}
    again = client.post("/v1/tick", json={"now": "2026-04-26T10:35:00Z", "available_triggers": ids}).json()["actions"]
    assert not sent & {a["suppression_key"] for a in again}


def test_tick_restraint(client, data):
    diwali = data["triggers"]["trg_006_festival_diwali"]
    # Diwali trigger targets a salon (relevant) -> allowed; retarget to a dentist -> skipped
    t = dict(diwali, id="trg_x_diwali_dentist", merchant_id="m_001_drmeera_dentist_delhi", suppression_key="x:1")
    push_trigger(client, t)
    assert client.post("/v1/tick", json={"now": "2026-04-26T10:30:00Z", "available_triggers": [t["id"]]}).json()["actions"] == []
    # customer without consent -> skipped
    anon = dict(data["triggers"]["trg_019_chronic_refill_grandfather"], id="trg_x_anon", customer_id="c_015_anonymous_for_m010",
                merchant_id="m_010_sunrisepharm_pharmacy_lucknow", suppression_key="x:2")
    push_trigger(client, anon)
    assert client.post("/v1/tick", json={"now": "2026-04-26T10:30:00Z", "available_triggers": [anon["id"]]}).json()["actions"] == []


def test_context_update_used_in_next_send(client, data):
    cat = data["categories"]["dentists"]
    new_item = {"id": "d_NEW", "kind": "research", "title": "Silver diamine fluoride arrests 81% of early caries in 12 months",
                "source": "IJDR Nov 2026, p.7", "trial_n": 640, "patient_segment": "high_risk_adults", "summary": "Arrest rate 81% at 12 months."}
    cat2 = dict(cat, digest=[new_item] + cat["digest"])
    assert client.post("/v1/context", json={"scope": "category", "context_id": "dentists", "version": 2, "payload": cat2, "delivered_at": "x"}).json()["accepted"]
    trg = {"id": "trg_new_digest", "scope": "merchant", "kind": "research_digest", "source": "external", "merchant_id": "m_017_dr_rajan_dentist_mumbai",
           "customer_id": None, "payload": {"category": "dentists", "top_item_id": "d_NEW"}, "urgency": 2, "suppression_key": "research:new", "expires_at": "2026-12-31T00:00:00Z"}
    if "m_017_dr_rajan_dentist_mumbai" not in data["merchants"]:
        trg["merchant_id"] = "m_001_drmeera_dentist_delhi"
    push_trigger(client, trg)
    a = client.post("/v1/tick", json={"now": "2026-04-26T11:00:00Z", "available_triggers": [trg["id"]]}).json()["actions"]
    assert a and "IJDR Nov 2026" in a[0]["body"] and "640" in a[0]["body"].replace(",", "")


def reply(c, conv, msg, turn, mid="m_001_drmeera_dentist_delhi"):
    return c.post("/v1/reply", json={"conversation_id": conv, "merchant_id": mid, "customer_id": None, "from_role": "merchant",
                                     "message": msg, "received_at": "2026-04-26T10:45:00Z", "turn_number": turn}).json()


def test_auto_reply_across_conversations(client):
    auto = "Thank you for contacting us! Our team will respond shortly."
    acts = [reply(client, f"conv_auto_{i}", auto, i + 1)["action"] for i in range(1, 5)]
    assert acts[0] == "send" and acts[1] == "wait" and acts[2] == "end"


def test_repeated_identical_text_is_auto_reply(client):
    acts = [reply(client, "conv_rep", "Hello sir please share details", i)["action"] for i in range(2, 6)]
    assert "end" in acts


def test_intent_transition_goes_to_action(client):
    r = reply(client, "conv_intent_1", "Ok lets do it. Whats next?", 2)
    body = r["body"].lower()
    assert r["action"] == "send"
    assert any(w in body for w in ["done", "sending", "draft", "here", "confirm", "proceed", "next"])
    assert not any(w in body for w in ["would you", "do you", "can you tell", "what if", "how about"])


def test_hostile_and_offtopic(client):
    assert reply(client, "conv_hostile", "Stop messaging me. This is useless spam.", 2)["action"] == "end"
    r = reply(client, "conv_gst", "Btw can you also help me with my GST filing this month?", 2)
    assert r["action"] == "send" and "CA" in r["body"]
    r = reply(client, "conv_abuse", "you guys are idiots", 2)
    assert r["action"] == "send" and "STOP" in r["body"]
    assert reply(client, "conv_abuse", "idiots", 3)["action"] == "end"


def test_customer_slot_pick(client, data):
    t = data["triggers"]["trg_003_recall_due_priya"]
    push_trigger(client, t)
    a = client.post("/v1/tick", json={"now": "2026-11-01T10:00:00Z", "available_triggers": [t["id"]]}).json()["actions"][0]
    assert a["send_as"] == "merchant_on_behalf" and "Wed 5 Nov" in a["body"]
    r = client.post("/v1/reply", json={"conversation_id": a["conversation_id"], "merchant_id": a["merchant_id"], "customer_id": a["customer_id"],
                                       "from_role": "customer", "message": "1", "received_at": "x", "turn_number": 2}).json()
    assert r["action"] == "send" and "Wed 5 Nov, 6pm" in r["body"]


def test_validator_catches_fabrication(data):
    cat, m = data["categories"]["dentists"], data["merchants"]["m_001_drmeera_dentist_delhi"]
    t = data["triggers"]["trg_001_research_digest_dentists"]
    f = build_facts(cat, m, t)
    bad = {"body": "Dr. Meera, a 9,999-patient study shows 77% gains — guaranteed! See https://x.com", "cta": "binary_yes_no"}
    errs = " ".join(validate(bad, f))
    assert "URL" in errs and "taboo" in errs and "fabrication" in errs


def test_compose_entrypoint(data):
    import bot
    cat, m = data["categories"]["dentists"], data["merchants"]["m_001_drmeera_dentist_delhi"]
    out = bot.compose(cat, m, data["triggers"]["trg_001_research_digest_dentists"], None)
    assert {"body", "cta", "send_as", "suppression_key", "rationale"} <= out.keys()
    assert out["body"].startswith("Dr. Meera") and "JIDA" in out["body"]


def _fake_llm(monkeypatch, body):
    from vera import llm as llm_mod

    async def fake_complete(self, system, user, timeout=8.0, max_tokens=700):
        return json.dumps({"body": body, "cta": "binary_yes_no", "rationale": "test"})
    monkeypatch.setattr(llm_mod.LLM, "enabled", property(lambda self: True))
    monkeypatch.setattr(llm_mod.LLM, "complete", fake_complete)


def test_llm_fabrication_falls_back_to_template(monkeypatch, data):
    from vera.composer import compose
    _fake_llm(monkeypatch, "Dr. Meera, a 9,999-patient study shows 77% fewer cavities — aapke liye relevant hai. Kya main draft kar doon?")
    out = compose(data["categories"]["dentists"], data["merchants"]["m_001_drmeera_dentist_delhi"], data["triggers"]["trg_001_research_digest_dentists"], None)
    assert "9,999" not in out["body"] and "JIDA" in out["body"]


def test_llm_valid_output_is_used(monkeypatch, data):
    from vera.composer import compose
    good = ("Dr. Meera, JIDA Oct 2026, p.14 mein ek 2,100-patient trial aaya hai: 3-month fluoride recall se caries recurrence 38% kam. "
            "Aapke 124 high-risk adult patients ke liye seedha relevant hai. Kya main patient WhatsApp draft kar doon?")
    _fake_llm(monkeypatch, good)
    out = compose(data["categories"]["dentists"], data["merchants"]["m_001_drmeera_dentist_delhi"], data["triggers"]["trg_001_research_digest_dentists"], None)
    assert out["body"] == good


def test_head_and_root_for_uptime_monitors():
    c = TestClient(app)
    assert c.head("/v1/healthz").status_code == 200
    assert c.get("/").status_code == 200 and c.head("/").status_code == 200


def _open(client, data, tid):
    push_trigger(client, data["triggers"][tid])
    a = client.post("/v1/tick", json={"now": "2026-04-26T10:00:00Z", "available_triggers": [tid]}).json()["actions"][0]

    def say(msg, turn):
        return client.post("/v1/reply", json={"conversation_id": a["conversation_id"], "merchant_id": a["merchant_id"], "customer_id": None,
                                              "from_role": "merchant", "message": msg, "received_at": "x", "turn_number": turn}).json()
    return say


def test_yes_shows_real_draft_then_confirm_executes_then_thanks_ends(client, data):
    say = _open(client, data, "trg_018_supply_atorvastatin_recall")
    r = say("yes please", 2)
    assert r["action"] == "send" and "AT2024-1102" in r["body"] and "CONFIRM" in r["body"]  # the artifact itself, built from payload
    r = say("confirm", 3)
    assert r["action"] == "send" and r["cta"] == "none" and ("Done" in r["body"] or "Ho gaya" in r["body"])
    assert say("thanks", 4)["action"] == "end"


def test_hesitation_is_not_a_yes_and_questions_get_answers(client, data):
    say = _open(client, data, "trg_014_seasonal_acquisition_dip_powerhouse")
    r = say("hmm not sure, ads were working for me", 2)
    assert r["action"] == "send" and "Here's the draft" not in r["body"] and "Fair point" in r["body"]
    say2 = _open(client, data, "trg_001_research_digest_dentists")
    r = say2("What does the abstract say exactly?", 2)
    assert "2,100" in r["body"] and "38%" in r["body"]


def test_hostile_then_offtopic_stays_polite_and_on_mission(client, data):
    say = _open(client, data, "trg_005_renewal_due_bharat")
    r = say("Stop wasting my time with this useless bot spam.", 2)
    assert r["action"] == "send" and "Sorry" in r["body"]          # apologise, don't vanish mid-replay
    r = say("Can you also help me file my GST return this month?", 3)
    assert r["action"] == "send" and "CA" in r["body"]            # decline off-topic, redirect
    assert say("Stop messaging me.", 4)["action"] == "end"         # a real opt-out still ends


def test_busy_question_is_answered_not_deferred(client, data):
    say = _open(client, data, "trg_001_research_digest_dentists")
    r = say("Will this take a lot of my time? I'm busy with the clinic.", 2)
    assert r["action"] == "send" and "CONFIRM" in r["body"]


def test_merchant_talking_about_auto_replies_is_not_an_auto_reply(client, data):
    say = _open(client, data, "trg_011_review_theme_late_delivery")
    r = say("Draft dikhao, aur bad reviews pe auto-reply lagane mein kitna setup lagega?", 2)
    assert r["action"] == "send" and "auto-reply hai" not in r["body"] and "Looks like an auto-reply" not in r["body"]
    r = say("ok let's do it", 3)
    assert r["action"] == "send" and r["cta"] == "none"            # executed, not a 24h wait
