"""Optional language-model fallback for lines the keyword rules don't understand.

Off unless ``LLM_API_KEY`` (or ``OPENAI_API_KEY``) is set. It speaks any
OpenAI-compatible chat endpoint (``LLM_BASE_URL``, default OpenAI; ``LLM_MODEL``,
default ``gpt-4o-mini``).

The model only ever gets lines the rules could not place, and it can only answer
in words. It cannot change a route, save a hazard or touch the fleet data: those
paths stay deterministic, so a mishearing can never reroute a truck. If the call is
slow or fails, the rules' own "what you can say" reply is used.
"""

from __future__ import annotations

import os

import httpx
from loguru import logger

NAMES = {"en": "English", "hi": "Hindi in Devanagari script", "ta": "Tamil in Tamil script"}

SYSTEM = """You are Saathi, a calm voice co-pilot for Indian truck drivers (and a fleet desk assistant for managers).
You are spoken aloud, so: reply in {lang}, at most two short sentences, no markdown, no lists, no emojis.
In Hindi and Tamil write numbers as words, not digits.
You can chat briefly (greetings, thanks, can you hear me, how are you) and then steer back to the job.
What the app can really do: start the trip, say what restrictions are ahead, say how far, find another route,
pause or resume, save a hazard the driver reports (low bridge, weight limit, police check, accident, potholes,
road closed, construction, waterlogging), warn about lane drift; for managers: summary, warnings, diesel, distance,
driver reports, truck locations.
Rules: never invent routes, distances, restrictions, weights or fleet numbers. Never say you did something
(saved, rerouted, started) because only the app does those. If asked for something the app can't do, say so in
one sentence and offer one thing it can do. Role: {role}. Driver's truck: {truck}."""


def enabled() -> bool:
    return bool(os.environ.get("LLM_API_KEY") or os.environ.get("OPENAI_API_KEY"))


async def answer(text: str, lang: str, role: str, truck: str = "") -> str | None:
    key = os.environ.get("LLM_API_KEY") or os.environ.get("OPENAI_API_KEY")
    if not key:
        return None
    base = os.environ.get("LLM_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    body = {
        "model": os.environ.get("LLM_MODEL", "gpt-4o-mini"),
        "temperature": 0.3,
        "max_tokens": 120,
        "messages": [
            {"role": "system", "content": SYSTEM.format(lang=NAMES.get(lang, "English"), role=role, truck=truck or "n/a")},
            {"role": "user", "content": text[:300]},
        ],
    }
    try:
        async with httpx.AsyncClient(timeout=float(os.environ.get("LLM_TIMEOUT", "5"))) as c:
            r = await c.post(f"{base}/chat/completions", json=body, headers={"Authorization": f"Bearer {key}"})
        r.raise_for_status()
        out = r.json()["choices"][0]["message"]["content"].strip()
        return out or None
    except Exception as e:  # slow, offline or refused: fall back to the rules' reply
        logger.warning("llm fallback failed: {}", e)
        return None
