"""Compile a rule text with a local model served by Ollama (no API key, no cost)."""
import json
import logging
import os
import re

import httpx

from .prompt import SYSTEM_PROMPT
from .rules import RuleError, normalize_compiled

log = logging.getLogger("nightwatch.local")

OLLAMA_URL = os.environ.get("NW_OLLAMA_URL", "http://127.0.0.1:11434")
LOCAL_MODEL = os.environ.get("NW_LOCAL_MODEL", "")  # e.g. qwen2.5:7b; empty = disabled
LOCAL_TIMEOUT = float(os.environ.get("NW_LOCAL_TIMEOUT", "120"))


def enabled():
    return bool(LOCAL_MODEL)


async def compile_with_local_model(text):
    payload = {
        "model": LOCAL_MODEL,
        "stream": False,
        "format": "json",
        "keep_alive": "48h",
        "options": {"temperature": 0, "num_ctx": 8192, "num_predict": 600},
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": f"Text: {text}\nOutput:"},
        ],
    }
    async with httpx.AsyncClient(timeout=LOCAL_TIMEOUT) as client:
        r = await client.post(f"{OLLAMA_URL}/api/chat", json=payload)
        r.raise_for_status()
        content = r.json()["message"]["content"]
    content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content.strip())
    try:
        obj = json.loads(content)
    except ValueError as exc:
        raise RuleError(f"local model returned non-JSON: {content[:200]}") from exc
    return normalize_compiled(obj)
