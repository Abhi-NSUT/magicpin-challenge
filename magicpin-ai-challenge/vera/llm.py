"""Pluggable LLM client. Configure with env vars:

    LLM_PROVIDER = anthropic | openai | gemini | groq | deepseek | openrouter | none
    LLM_MODEL    = model id (optional; sensible default per provider)
    LLM_API_KEY  = key (falls back to the provider's usual env var, e.g. ANTHROPIC_API_KEY)

With no provider/key the bot runs fully on deterministic templates.
Temperature is always 0 for determinism.
"""
from __future__ import annotations

import json
import logging
import os
import re

import httpx

log = logging.getLogger("vera.llm")

DEFAULT_MODELS = {
    "anthropic": "claude-sonnet-5-5",
    "openai": "gpt-4o-mini",
    "gemini": "gemini-3.5-flash-lite",
    "groq": "llama-3.3-70b-versatile",
    "deepseek": "deepseek-chat",
    "openrouter": "anthropic/claude-sonnet-5-5",
}
KEY_ENV = {
    "anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY", "gemini": "GEMINI_API_KEY",
    "groq": "GROQ_API_KEY", "deepseek": "DEEPSEEK_API_KEY", "openrouter": "OPENROUTER_API_KEY",
}
OPENAI_COMPAT = {
    "openai": "https://api.openai.com/v1/chat/completions",
    "groq": "https://api.groq.com/openai/v1/chat/completions",
    "deepseek": "https://api.deepseek.com/v1/chat/completions",
    "openrouter": "https://openrouter.ai/api/v1/chat/completions",
}


class LLM:
    def __init__(self) -> None:
        self.provider = os.getenv("LLM_PROVIDER", "none").strip().lower()
        self.model = os.getenv("LLM_MODEL") or DEFAULT_MODELS.get(self.provider, "")
        self.key = os.getenv("LLM_API_KEY") or os.getenv(KEY_ENV.get(self.provider, ""), "")
        self._client: httpx.AsyncClient | None = None

    @property
    def enabled(self) -> bool:
        return self.provider in DEFAULT_MODELS and bool(self.key)

    def describe(self) -> str:
        return f"{self.provider}:{self.model}" if self.enabled else "deterministic-templates (no LLM configured)"

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=httpx.Timeout(20.0, connect=5.0))
        return self._client

    async def complete(self, system: str, user: str, timeout: float = 8.0, max_tokens: int = 700) -> str:
        if not self.enabled:
            raise RuntimeError("LLM not configured")
        c, p = self._http(), self.provider
        if p == "anthropic":
            r = await c.post("https://api.anthropic.com/v1/messages", timeout=timeout,
                             headers={"x-api-key": self.key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
                             json={"model": self.model, "max_tokens": max_tokens, "temperature": 0, "system": system,
                                   "messages": [{"role": "user", "content": user}]})
            r.raise_for_status()
            return "".join(b.get("text", "") for b in r.json().get("content", []))
        if p == "gemini":
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
            r = await c.post(url, timeout=timeout, params={"key": self.key},
                             json={"systemInstruction": {"parts": [{"text": system}]},
                                   "contents": [{"role": "user", "parts": [{"text": user}]}],
                                   "generationConfig": {"temperature": 0, "maxOutputTokens": max_tokens,
                                                        **({"thinkingConfig": {"thinkingBudget": 0}} if "2.5" in self.model else {})}})
            r.raise_for_status()
            return r.json()["candidates"][0]["content"]["parts"][0]["text"]
        r = await c.post(OPENAI_COMPAT[p], timeout=timeout,
                         headers={"Authorization": f"Bearer {self.key}"},
                         json={"model": self.model, "temperature": 0, "max_tokens": max_tokens,
                               "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]})
        r.raise_for_status()
        return r.json()["choices"][0]["message"]["content"]

    async def complete_json(self, system: str, user: str, timeout: float = 8.0) -> dict | None:
        try:
            text = await self.complete(system, user, timeout=timeout)
        except Exception as e:  # network, timeout, auth — caller falls back
            log.warning("LLM call failed: %s", e)
            return None
        m = re.search(r"\{[\s\S]*\}", text or "")
        if not m:
            return None
        try:
            return json.loads(m.group(0))
        except json.JSONDecodeError:
            return None


llm = LLM()
