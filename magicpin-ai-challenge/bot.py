"""Submission entry point.

- `compose(category, merchant, trigger, customer)` — the composition contract from the challenge brief.
- `app` — the FastAPI HTTP service for the judge harness:  uvicorn bot:app --host 0.0.0.0 --port 8080
"""
from vera.app import app  # noqa: F401
from vera.composer import compose  # noqa: F401

__all__ = ["app", "compose"]
