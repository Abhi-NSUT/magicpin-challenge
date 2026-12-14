# Free deployment (Render free tier + uptime pinger)

## 1. Push the code to GitHub
Commit and push this repo (`.gitignore` already excludes `.venv/` and `dataset/expanded/`).

## 2. Create the Render service (free)
1. Sign up at render.com with GitHub (no card needed for the free tier).
2. **New → Web Service** → pick your repo.
3. Settings:
   - **Root Directory:** `magicpin-ai-challenge`
   - **Runtime:** Docker (uses the `Dockerfile`)
   - **Instance type:** Free
   - **Health Check Path:** `/v1/healthz`
4. **Environment variables** (all optional):
   - `LLM_PROVIDER`: **recommended: leave unset** (template-only mode). In local judge runs it scored the same as Gemini (42.0 vs 41.7 / 50), is fully deterministic, answers in about 5 ms, and can't be hit by free-tier rate limits or outages. Set `gemini` or `groq` only if you want LLM rewrites.
   - `LLM_API_KEY` = your key
   - `TEAM_NAME`, `TEAM_MEMBERS` (comma-separated), `CONTACT_EMAIL`, which are shown on `/v1/metadata`
5. Deploy. Your URL will look like `https://vera-bot-xxxx.onrender.com`.

Check it:
```bash
curl https://<your-app>.onrender.com/v1/healthz
curl https://<your-app>.onrender.com/v1/metadata
```

(If you later move this folder to the repo root, `render.yaml` works as a Blueprint with `plan: free`.)

## 3. Keep it awake (free)
Free instances sleep after ~15 min without traffic. A sleeping instance takes 30–60 s to wake up and **loses in-memory state**.
1. Sign up at uptimerobot.com (free) or cron-job.org (free).
2. Add an HTTP(s) monitor for `https://<your-app>.onrender.com/v1/healthz` every **5 minutes**.

750 free hours/month covers one service running 24/7.

## 4. On test day
- Open `/v1/healthz` yourself about 10 minutes before the test window, so the bot is warm before the judge's warmup.
- Don't redeploy during the test: a redeploy restarts the process and wipes the pushed contexts.
- During the test the judge polls `/v1/healthz` every 60 s, which keeps the instance awake.

## Backup: run from your laptop with a free tunnel
```bash
uvicorn bot:app --host 0.0.0.0 --port 8080
cloudflared tunnel --url http://localhost:8080     # brew install cloudflared; no account needed
```
Submit the printed `https://….trycloudflare.com` URL. Keep the laptop awake and online for the whole test (`caffeinate -i` on macOS).

## Run the judge simulator against the deployed bot
Edit the top of `judge_simulator.py`:
- `BOT_URL` = your Render URL
- `LLM_PROVIDER` = `"gemini"` or `"groq"`
- `LLM_API_KEY` = your free key

Then run `python judge_simulator.py`.
