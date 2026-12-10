# Night Watch

Real-time rule engine for the Byte City Bank Night Watch problem (RUET CSE Fest 2K27, Mission 01).

- `GET /health` returns `{"status":"ok"}`.
- `POST /decide` takes one event and returns its decision.

## How it works

| Part | File |
|---|---|
| HTTP layer, session and account checks | `app/main.py` |
| Request validation (400 codes) | `app/validate.py` |
| Per-night sequencer, ledger, holds, freezes, decision pipeline | `app/session.py` |
| Built-in facts and all keyword-table features | `app/features.py` |
| Compiled-rule evaluation (operators, missing facts, strict types) | `app/rules.py` |
| Hand-written parser for the desk's English (free, instant) | `app/parser.py` |
| Compile chain: cache, parser, then optional Claude / local model | `app/compiler.py`, `app/prompt.py`, `app/local_model.py` |

- **Ordering.** Each night has one worker that processes events strictly in `seq` order. An early event waits (its HTTP request stays open) until the missing seq arrives or `gap_timeout_ms` passes; the missing seq is then given up and a late copy gets `409 STALE_SEQ`.
- **Idempotency.** Every response is stored by seq. A duplicate gets the stored response; the same seq with a different payload gets `409 PAYLOAD_MISMATCH`. Invalid (400) events are never stored and do not take their seq's turn.
- **Rules.** `SESSION_START` and `RULES_UPDATE` are answered `ACK` immediately. Each rule text goes through a chain and the first answer wins:
  1. cache by exact text (rules already compiled, or compiled by a model and saved to `rule_cache.json`);
  2. the hand-written parser, which returns nothing rather than guess when it is not sure;
  3. Claude, only if `ANTHROPIC_API_KEY` is set;
  4. a local model through Ollama, only if `NW_LOCAL_MODEL` is set.
  Any keyword a model invents is rejected. A payment that needs rules waits at most 7 s after the ruleset arrived; after that it uses the rules the parser could read.
- **Decision when several rules match** (as clarified by the organisers): the strictest decision wins (DECLINE > HOLD > APPROVE); `reason_codes` lists, in evaluation order and without duplicates, the reasons of the matched rules whose decision is the winning one. `NONE` is left out when another reason is present. `matched_rules` still lists every matched rule.

## Run locally

```
pip install -r requirements.txt
uvicorn app.main:app --port 8000 --workers 1
python tests/replay_night.py ../Night_Watch_Night_0.json
python -m tests.test_engine
python -m tests.parser_corpus
python -m tests.run_independent
```

## Deployment

The service runs on a Ubuntu VPS behind Caddy, which provides HTTPS:

- `deploy/night-watch.service`: systemd unit, uvicorn on `127.0.0.1:8100`, one worker, restarts on failure, 512 MB memory cap.
- `deploy/night-watch.caddy`: Caddy site that proxies the public hostname to the service and gets its certificate automatically.
- `deploy/deploy.sh <ssh-host>`: copies the current commit to the server and restarts the service.

First-time setup on the server: create a `nightwatch` system user, a virtual environment in `/opt/night-watch/venv`, copy the unit to `/etc/systemd/system/` and the site file to `/etc/caddy/sites/`, then `systemctl enable --now night-watch` and `systemctl reload caddy`.

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `ANTHROPIC_API_KEY` | none | Claude API key (optional) |
| `NW_LOCAL_MODEL` | none | Ollama model for rules the parser can't read, e.g. `qwen2.5:7b` (optional) |
| `NW_OLLAMA_URL` | `http://127.0.0.1:11434` | Ollama server |
| `NW_CHAIN` | `claude,local` | Order of the model steps after the parser |
| `NW_MODEL` | `claude-opus-5-5` | Model that compiles the rule texts |
| `NW_EFFORT` | `low` | Effort for rule compilation |
| `NW_LLM_TIMEOUT` | `30` | Seconds per Claude call |
| `NW_CACHE_FILE` | `rule_cache.json` | Where compiled rules are cached |

Run exactly one worker: all state is in memory.

## Tech stack

- Python 3.11, FastAPI, uvicorn (one worker, all state in memory), asyncio.
- Optional: the `anthropic` Python SDK (Claude) and `httpx` (to call a local Ollama server).

## Credits and AI use

| What | Used for |
|---|---|
| [FastAPI](https://fastapi.tiangolo.com/), [uvicorn](https://www.uvicorn.org/) | HTTP service |
| [httpx](https://www.python-httpx.org/) | Calls to a local Ollama server |
| [anthropic](https://github.com/anthropics/anthropic-sdk-python) SDK, Claude Opus 5.5 (`claude-opus-5-5`) | Optional runtime step: compiles rule texts the parser can't read (only when an API key is set; the deployed service runs without one) |
| [Ollama](https://ollama.com/) with Qwen2.5 7B (`qwen2.5:7b`) | Optional runtime step: local model for rule texts the parser can't read (off by default) |
| **Claude Code** (Anthropic, Claude Opus 5.5) | AI coding assistant used during the event to write and test the code |

All code was written during the event window on 10 Dec 2026. The deployed service decides every event with the hand-written parser and engine; no AI model is called at runtime unless the variables above are set.
