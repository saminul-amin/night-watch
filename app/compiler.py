"""Turns English rule texts into compiled rules.

Each rule text goes through a chain, first answer wins:
  1. cache (exact text, rules compiled earlier in this run or by a model)
  2. hand-written parser (app/parser.py)          free, instant
  3. Claude, only if ANTHROPIC_API_KEY is set      paid, a few seconds
  4. local model via Ollama, if NW_LOCAL_MODEL set free, slow on CPU
Order of 3 and 4 can be changed with NW_CHAIN (default "claude,local").
"""
import asyncio
import json
import logging
import os
import re
import time
from pathlib import Path

from . import local_model
from .parser import parse_rule
from .prompt import SYSTEM_PROMPT
from .rules import RuleError, check_fact_names, normalize_compiled

log = logging.getLogger("nightwatch.compiler")

MODEL = os.environ.get("NW_MODEL", "claude-opus-5-5")
EFFORT = os.environ.get("NW_EFFORT", "low")
TIMEOUT = float(os.environ.get("NW_LLM_TIMEOUT", "30"))
CHAIN = [x.strip() for x in os.environ.get("NW_CHAIN", "claude,local").split(",") if x.strip()]
BASE = Path(__file__).resolve().parent.parent
CACHE_FILE = Path(os.environ.get("NW_CACHE_FILE", str(BASE / "rule_cache.json")))

_cache: dict[str, dict] = {}
_inflight: dict[str, asyncio.Task] = {}
_client = None


def _load():
    for f in (CACHE_FILE,):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
            for text, body in data.items():
                try:
                    _cache[text] = normalize_compiled(body)
                except RuleError:
                    pass
        except FileNotFoundError:
            pass
        except Exception as exc:  # noqa: BLE001
            log.warning("cannot read %s: %s", f, exc)


_load()


def _persist():
    try:
        CACHE_FILE.write_text(json.dumps(_cache, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception as exc:  # noqa: BLE001
        log.warning("cannot write cache: %s", exc)


def claude_enabled():
    return bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"))


def _get_client():
    global _client
    if _client is None:
        import anthropic
        _client = anthropic.AsyncAnthropic(timeout=TIMEOUT, max_retries=1)
    return _client


def _extract_json(text):
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    start = text.find("{")
    if start < 0:
        raise RuleError("no JSON in reply")
    obj, _ = json.JSONDecoder().raw_decode(text[start:])
    return obj


async def _ask_claude(text):
    client = _get_client()
    resp = await client.beta.messages.create(
        model=MODEL,
        max_tokens=16000,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        output_config={"effort": EFFORT},
        system=[{"type": "text", "text": SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}}],
        messages=[{"role": "user", "content": f"Text: {text}\nOutput:"}],
    )
    if resp.stop_reason == "refusal":
        raise RuleError("model refused")
    reply = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
    return normalize_compiled(_extract_json(reply))


def quick_compile(text):
    """Cache or parser only: instant, never calls a model. None if neither knows the text."""
    if text in _cache:
        return _cache[text]
    body = parse_rule(text)
    if body is not None:
        try:
            check_fact_names(body["when"])
            body = normalize_compiled(body)
        except RuleError:
            return None
        _cache[text] = body
    return body


async def _compile_with_models(text):
    errors = []
    for step in CHAIN:
        if step == "claude" and claude_enabled():
            ask = _ask_claude
        elif step == "local" and local_model.enabled():
            ask = local_model.compile_with_local_model
        else:
            continue
        for attempt in range(2):
            t0 = time.monotonic()
            try:
                body = await ask(text)
                check_fact_names(body["when"])
                log.info("%s compiled in %.1fs: %s -> %s", step, time.monotonic() - t0, text[:60], json.dumps(body))
                _cache[text] = body
                _persist()
                return body
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{step}: {exc}")
                log.warning("%s attempt %d failed: %s", step, attempt + 1, exc)
    body = guess_compile(text)
    if body is not None:
        log.warning("guessed (undefined facts allowed): %s -> %s", text[:60], json.dumps(body))
        return body
    raise RuleError("could not compile: " + ("; ".join(errors) or "parser declined and no model is configured"))


def models_enabled():
    return ("claude" in CHAIN and claude_enabled()) or ("local" in CHAIN and local_model.enabled())


def guess_compile(text):
    body = parse_rule(text, guess=True)
    if body is None:
        return None
    try:
        check_fact_names(body["when"])
        return normalize_compiled(body)
    except RuleError:
        return None


async def compile_rule_text(text):
    body = quick_compile(text)
    if body is not None:
        return body
    task = _inflight.get(text)
    if task is None:
        task = asyncio.ensure_future(_compile_with_models(text))
        _inflight[text] = task
        task.add_done_callback(lambda _t: _inflight.pop(text, None))
    return await asyncio.shield(task)


def _disabled(r):
    return {"id": r.get("id"), "priority": r.get("priority", 0), "enabled": False,
            "when": {"all": []}, "then": {"decision": "APPROVE", "reason": "NONE", "freeze": False}, "stop": False}


def provisional_ruleset(ruleset):
    """The ruleset as far as cache + parser can tell right now (rules they cannot read are left out)."""
    compiled = []
    for r in ruleset.get("rules") or []:
        if not r.get("enabled", False):
            compiled.append(_disabled(r))
            continue
        body = quick_compile(r.get("text", ""))
        if body is None and not models_enabled():
            body = guess_compile(r.get("text", ""))
        if body is not None:
            compiled.append({"id": r["id"], "priority": r["priority"], "enabled": True, **body})
    return {"version": ruleset.get("version"), "default": ruleset["default"], "rules": compiled}


def fully_known(ruleset):
    return all(not r.get("enabled", False) or quick_compile(r.get("text", "")) is not None
               for r in ruleset.get("rules") or [])


async def compile_ruleset(ruleset):
    """Return {"version", "default", "rules": [...]} with each rule compiled.

    A rule whose text cannot be compiled is dropped (logged); the rest still run.
    """
    rules = ruleset.get("rules") or []

    async def one(r):
        if not r.get("enabled", False):
            return _disabled(r)
        body = await compile_rule_text(r.get("text", ""))
        return {"id": r["id"], "priority": r["priority"], "enabled": True, **body}

    results = await asyncio.gather(*(one(r) for r in rules), return_exceptions=True)
    compiled = []
    for r, res in zip(rules, results):
        if isinstance(res, Exception):
            log.error("rule %s dropped: %s", r.get("id"), res)
        else:
            compiled.append(res)
    return {"version": ruleset.get("version"), "default": ruleset["default"], "rules": compiled}
