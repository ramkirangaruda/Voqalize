"""Free language models, called the way a voice turn can afford: fast or not at all.

The co-pilot uses a language model as its *ears*: to work out what a driver meant
from a noisy, misheard, mixed-language line, and to pick which of the co-pilot's
tools to run (see ``understand.py``). The model never speaks road facts and never
acts by itself: it chooses a tool, and the co-pilot's own code runs it, with the
same safety checks as the keyword rules.

Only free plans that need no card are wired in, tried in this order:

1. **Google Gemini** (``GEMINI_API_KEY`` from aistudio.google.com). Default model
   ``gemini-3.5-flash-lite``: about 0.6 s to the first token, good at Hindi, Tamil
   and Kannada. Free plan (Dec 2026): about 15 requests a minute and 500 a day per
   Google Cloud project.
2. **Groq** (``GROQ_API_KEY`` from console.groq.com). Default ``openai/gpt-oss-20b``.
   Free plan (Dec 2026): 10 requests a minute, 100 a day.
3. **Cerebras** (``CEREBRAS_API_KEY`` from cloud.cerebras.ai) with ``CEREBRAS_MODEL``.
4. **Any OpenAI-compatible endpoint** (``LLM_API_KEY``, ``LLM_BASE_URL``, ``LLM_MODEL``).

Free plans change without notice, so each provider also has its own request caps
here (``GEMINI_RPM``/``GEMINI_RPD`` and so on) set just under the published ones:
the co-pilot stops asking a provider before the provider starts refusing. A
refusal (429) rests that provider until its ``Retry-After``; a bad key rests it
for an hour. While every provider is resting, over budget or slow, the keyword
rules answer alone, so the driver always gets a reply.
"""

from __future__ import annotations

import json
import os
import time
from collections import deque
from dataclasses import dataclass, field

import httpx
from loguru import logger


@dataclass
class Provider:
    name: str
    base: str
    model: str
    key: str
    rpm: int
    rpd: int
    extra: dict = field(default_factory=dict)
    # A model on the same key that can read photos ('' = this provider is not used for photos).
    vision_model: str = ""
    # health
    rest_until: float = 0.0
    calls: int = 0
    ok: int = 0
    failed: int = 0
    last_error: str = ""
    last_ms: int = 0
    _minute: deque = field(default_factory=deque)
    _day: deque = field(default_factory=deque)

    def has_budget(self, now: float) -> bool:
        while self._minute and now - self._minute[0] > 60:
            self._minute.popleft()
        while self._day and now - self._day[0] > 86400:
            self._day.popleft()
        return now >= self.rest_until and len(self._minute) < self.rpm and len(self._day) < self.rpd

    def spend(self, now: float) -> None:
        self._minute.append(now)
        self._day.append(now)
        self.calls += 1

    def status(self) -> dict:
        now = time.time()
        self.has_budget(now)
        return {
            "name": self.name, "model": self.model, "calls": self.calls, "ok": self.ok, "failed": self.failed,
            "resting_s": max(0, round(self.rest_until - now)), "last_error": self.last_error, "last_ms": self.last_ms,
            "used_last_minute": len(self._minute), "used_last_day": len(self._day), "rpm": self.rpm, "rpd": self.rpd,
        }


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def load_providers() -> list[Provider]:
    out: list[Provider] = []
    if _env("GEMINI_API_KEY"):
        out.append(Provider(
            "gemini", "https://generativelanguage.googleapis.com/v1beta/openai", _env("GEMINI_MODEL", "gemini-3.5-flash-lite"),
            _env("GEMINI_API_KEY"), int(_env("GEMINI_RPM", "14")), int(_env("GEMINI_RPD", "480")),
            {"reasoning_effort": _env("GEMINI_REASONING", "low")},
            # Every Gemini Flash and Flash-Lite model reads images, on the same free key.
            vision_model=_env("GEMINI_VISION_MODEL", _env("GEMINI_MODEL", "gemini-3.5-flash-lite")),
        ))
    if _env("GROQ_API_KEY"):
        out.append(Provider(
            "groq", "https://api.groq.com/openai/v1", _env("GROQ_MODEL", "openai/gpt-oss-20b"),
            _env("GROQ_API_KEY"), int(_env("GROQ_RPM", "9")), int(_env("GROQ_RPD", "95")),
            {"reasoning_effort": _env("GROQ_REASONING", "low")},
            # Groq's free plan has one open vision model (Dec 2026); set GROQ_VISION_MODEL=off to skip.
            vision_model=_env("GROQ_VISION_MODEL", "qwen/qwen3.8-27b"),
        ))
    if _env("CEREBRAS_API_KEY") and _env("CEREBRAS_MODEL"):
        out.append(Provider(
            "cerebras", "https://api.cerebras.ai/v1", _env("CEREBRAS_MODEL"), _env("CEREBRAS_API_KEY"),
            int(_env("CEREBRAS_RPM", "25")), int(_env("CEREBRAS_RPD", "1000")),
            vision_model=_env("CEREBRAS_VISION_MODEL"),
        ))
    key = _env("LLM_API_KEY") or _env("OPENAI_API_KEY")
    if key:
        out.append(Provider(
            "custom", _env("LLM_BASE_URL", "https://api.openai.com/v1").rstrip("/"), _env("LLM_MODEL", "gpt-4o-mini"), key,
            int(_env("LLM_RPM", "30")), int(_env("LLM_RPD", "5000")),
            vision_model=_env("LLM_VISION_MODEL"),
        ))
    return out


PROVIDERS: list[Provider] = load_providers()


def reload() -> None:
    """Read the keys again (tests, or after changing the environment)."""
    global PROVIDERS
    PROVIDERS = load_providers()


def enabled() -> bool:
    return bool(PROVIDERS) and _env("LLM_MODE", "assist") != "off"


def status() -> list[dict]:
    return [p.status() for p in PROVIDERS]


class NoModel(Exception):
    """No provider answered in time; the caller falls back to the keyword rules."""


async def call_tools(system: str, user: str, tools: list[dict], budget_s: float | None = None) -> tuple[list[tuple[str, dict]], str, int]:
    """Ask the first provider with budget left to choose tools. Returns the tool calls
    as ``(name, arguments)``, the provider's name and the milliseconds it took.

    Raises ``NoModel`` when no provider answered within ``budget_s`` (``LLM_BUDGET_S``,
    default 2.5 s for the whole chain)."""
    budget = float(budget_s if budget_s is not None else _env("LLM_BUDGET_S", "2.5"))
    per_try = float(_env("LLM_TIMEOUT", "2.0"))
    t0 = time.monotonic()
    errors: list[str] = []
    for p in PROVIDERS:
        left = budget - (time.monotonic() - t0)
        if left < 0.3:
            errors.append("budget spent")
            break
        now = time.time()
        if not p.has_budget(now):
            errors.append(f"{p.name}: resting or over its free quota")
            continue
        p.spend(now)
        body = {
            "model": p.model,
            "temperature": 0,
            "max_tokens": 400,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "tools": tools,
            "tool_choice": "required",
            **p.extra,
        }
        started = time.monotonic()
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(min(per_try, left), connect=min(1.5, left))) as c:
                r = await c.post(f"{p.base}/chat/completions", json=body, headers={"Authorization": f"Bearer {p.key}"})
            ms = int((time.monotonic() - started) * 1000)
            p.last_ms = ms
            if r.status_code == 429:
                wait = _retry_after(r) or 60
                p.rest_until = time.time() + wait
                raise RuntimeError(f"429 rate limited, resting {wait} s")
            if r.status_code in (401, 403):
                p.rest_until = time.time() + 3600
                raise RuntimeError(f"{r.status_code} key refused: {r.text[:160]}")
            if r.status_code == 400 and "reasoning" in r.text.lower() and "reasoning_effort" in p.extra:
                # This model does not take a reasoning setting: drop it for next time.
                p.extra.pop("reasoning_effort", None)
                raise RuntimeError("400 reasoning_effort not accepted; removed")
            r.raise_for_status()
            calls = _tool_calls(r.json())
            if not calls:
                raise RuntimeError("no tool call in the reply")
            p.ok += 1
            p.last_error = ""
            return calls, p.name, ms
        except Exception as e:  # slow, offline, refused, or nonsense: try the next one
            p.failed += 1
            p.last_error = str(e)[:200]
            errors.append(f"{p.name}: {p.last_error}")
            logger.warning("llm {} failed after {} ms: {}", p.name, int((time.monotonic() - started) * 1000), p.last_error)
    raise NoModel("; ".join(errors) or "no provider configured")


def _retry_after(r: httpx.Response) -> int | None:
    try:
        return max(1, min(3600, int(float(r.headers.get("retry-after", "")))))
    except ValueError:
        return None


def _tool_calls(data: dict) -> list[tuple[str, dict]]:
    """The tool calls in an OpenAI-style reply. A model that wrote the call as JSON
    text instead (``{"tool": ..., "args": ...}``) is read too."""
    msg = (data.get("choices") or [{}])[0].get("message") or {}
    out: list[tuple[str, dict]] = []
    for tc in msg.get("tool_calls") or []:
        fn = tc.get("function") or {}
        try:
            args = json.loads(fn.get("arguments") or "{}")
        except json.JSONDecodeError:
            continue
        if fn.get("name") and isinstance(args, dict):
            out.append((fn["name"], args))
    if out:
        return out
    text = (msg.get("content") or "").strip().strip("`")
    if text.startswith("json"):
        text = text[4:]
    try:
        obj = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return []
    items = obj if isinstance(obj, list) else [obj]
    for it in items:
        if isinstance(it, dict) and isinstance(it.get("tool"), str):
            out.append((it["tool"], it.get("args") or {}))
    return out


def vision_enabled() -> bool:
    return any(p.vision_model and p.vision_model != "off" for p in PROVIDERS) and _env("LLM_MODE", "assist") != "off"


async def read_images(prompt: str, images: list[str], budget_s: float | None = None) -> tuple[dict, str, int]:
    """Ask the first provider with a vision model and budget left to read photos.

    ``images`` are base64 JPEGs. The model is asked for one JSON object; returns it with the
    provider's name and the milliseconds it took. Raises ``NoModel`` when nobody could answer.
    Photo reads are not part of a voice turn, so the budget is longer (``VISION_BUDGET_S``,
    default 20 s), and they spend the same free quota as speech."""
    budget = float(budget_s if budget_s is not None else _env("VISION_BUDGET_S", "20"))
    t0 = time.monotonic()
    errors: list[str] = []
    content: list[dict] = [{"type": "text", "text": prompt}]
    for b64 in images:
        content.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}})
    for p in PROVIDERS:
        if not p.vision_model or p.vision_model == "off":
            continue
        left = budget - (time.monotonic() - t0)
        if left < 1.0:
            errors.append("budget spent")
            break
        now = time.time()
        if not p.has_budget(now):
            errors.append(f"{p.name}: resting or over its free quota")
            continue
        p.spend(now)
        body = {"model": p.vision_model, "temperature": 0, "max_tokens": 500, "messages": [{"role": "user", "content": content}]}
        if p.vision_model == p.model:
            body.update(p.extra)
        started = time.monotonic()
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(min(15.0, left), connect=min(3.0, left))) as c:
                r = await c.post(f"{p.base}/chat/completions", json=body, headers={"Authorization": f"Bearer {p.key}"})
            ms = int((time.monotonic() - started) * 1000)
            if r.status_code == 429:
                wait = _retry_after(r) or 60
                p.rest_until = time.time() + wait
                raise RuntimeError(f"429 rate limited, resting {wait} s")
            if r.status_code in (401, 403):
                p.rest_until = time.time() + 3600
                raise RuntimeError(f"{r.status_code} key refused: {r.text[:160]}")
            r.raise_for_status()
            msg = ((r.json().get("choices") or [{}])[0].get("message") or {}).get("content") or ""
            obj = json_object(msg)
            if obj is None:
                raise RuntimeError(f"no JSON in the reply: {msg[:120]!r}")
            p.ok += 1
            p.last_error = ""
            return obj, f"{p.name}:{p.vision_model}", ms
        except Exception as e:
            p.failed += 1
            p.last_error = str(e)[:200]
            errors.append(f"{p.name}: {p.last_error}")
            logger.warning("vision {} failed after {} ms: {}", p.name, int((time.monotonic() - started) * 1000), p.last_error)
    raise NoModel("; ".join(errors) or "no vision model configured")


def json_object(text: str) -> dict | None:
    """The first JSON object in a model's reply (bare, or inside a ```json fence)."""
    if not isinstance(text, str):
        return None
    t = text.strip()
    start = t.find("{")
    while start != -1:
        depth = 0
        in_str = esc = False
        for i in range(start, len(t)):
            ch = t[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
            elif ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        obj = json.loads(t[start : i + 1])
                    except json.JSONDecodeError:
                        break
                    return obj if isinstance(obj, dict) else None
        start = t.find("{", start + 1)
    return None
