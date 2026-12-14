# Vera+ — merchant engagement bot (magicpin AI Challenge)

## Approach
Every message is grounded in a **fact sheet** built from the 4 contexts (`vera/facts.py`). This builder resolves digest references (`top_item_id`, `digest_item_id`, `alert_id`), compares the merchant's numbers with peer benchmarks, and works out day counts and language: Hindi-English code-mix for merchants whose languages include `hi` and whose category voice allows it, and the customer's `language_pref` for customer messages.

1. **Deterministic composer** (`vera/fallback.py`): one playbook per trigger kind (24 seed kinds plus the generated ones). Each uses only facts from the fact sheet, opens with the owner's name (with "Dr." for dentists), puts the reason for messaging first, and ends with one CTA. It also uses judgment: it skips a dine-in push on an IPL Saturday because weekend matches underperform in the digest, treats Diwali 188 days out as a planning note rather than a promotion, flags a refill molecule that also appears in an active recall, and says plainly when a "perf dip" trigger arrives but the merchant's own 7-day numbers are up.
2. **Optional LLM rewrite** (`vera/composer.py`, `vera/llm.py`): the provider is pluggable (`LLM_PROVIDER` = anthropic, openai, gemini, groq, deepseek or openrouter) and runs at temperature 0. The LLM gets the fact sheet, the playbook and the safe draft, and must do better than the draft.
3. **Validator** (`vera/validator.py`): rejects URLs, taboo words from the category voice, any number not in the fact sheet (simple derivations are allowed), a missing salutation, the wrong language, and verbatim repeats. It retries once with the errors listed, then falls back to the deterministic draft. The bot therefore **cannot hallucinate**, and runs fully without an LLM.
4. **Multi-turn** (`vera/conversation.py`): classification runs on rules first, then the bot routes the reply:
   - **Auto-reply** (canned phrases in English and Hindi, or the same text seen twice; counted per merchant across conversations): one note for the owner, then wait 24 h, then end.
   - **Explicit opt-out**: end and suppress future messages.
   - **Abuse**: apologise once and offer STOP, then end.
   - **Commit** ("ok let's do it", "haan karo"): switch to action mode and paste the finished artifact itself (`vera/drafts.py`: patient WhatsApp, recall note with batch numbers, match-night post, review reply), built only from context, with one CONFIRM. CONFIRM executes and closes the loop; "thanks" afterwards ends the conversation. Hesitation ("not sure…") is never read as a yes.
   - **Questions** get real answers: "what does the study say" returns the digest's source, trial size and summary; cost questions get the actual renewal amount or a plain "no extra charge"; pushback is acknowledged before the data.
   - **Off-topic** (GST, loans): decline politely and go back to the open thread.
   - **Customer slot pick** ("1" or "2"): booked.

   The bot detects the language of each turn.
5. **Tick policy** (`vera/app.py`): restraint over spam. The bot skips:
   - suppressed keys
   - opted-out merchants
   - customers without consent
   - festivals that don't apply to the category
   - recipients who already have an unanswered open conversation (unless urgency ≥ 4)

   It sends at most one message per recipient per tick, ranked by urgency. Composition runs in parallel within a 9 s budget.

## Tradeoffs
- **Templates first, LLM second.** The deterministic floor takes about 1 ms per message and passes the validator on all 100 dataset triggers. The LLM adds fluency, but it can only ever improve on the safe draft. This costs some variety in wording.
- **The judge decides which triggers are active.** `available_triggers` is defined as what the judge considers "active right now". The provided simulator sends wall-clock `now`, which is past most `expires_at` values, so expiry is used for ranking, not for filtering.
- **Same-version re-push** returns 200 as a no-op when the payload is identical, and 409 when the payload differs or the version is older. The contract says "idempotent", while one example shows a 409.
- **State is in memory, with one worker**, as the brief allows. A restart loses conversations.
- **Placeholder triggers** (the 75 generated ones have empty payloads) are anchored on the merchant's own numbers. The rationale says so instead of inventing event details.

## What extra context would help most
Real booking slots and a merchant calendar for customer messages (most generated customer triggers have none). Review counts and ratings in `performance`, so milestone and reputation messages don't need placeholders. Owner names for every merchant. The judge's simulated clock. Which template IDs are pre-approved for the 24 h WhatsApp session window.

## Run
```bash
pip install -r requirements.txt
python dataset/generate_dataset.py --seed-dir dataset --out dataset/expanded
python scripts/expand_and_submit.py          # writes submission.jsonl (30 rows)
uvicorn bot:app --host 0.0.0.0 --port 8080   # HTTP service; optional: LLM_PROVIDER, LLM_MODEL, LLM_API_KEY
pytest -q tests
```
Deploy: free Render instance + uptime pinger, see `DEPLOY.md` (Docker, one worker).
