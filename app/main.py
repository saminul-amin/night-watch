"""Night Watch HTTP service: GET /health and POST /decide."""
import json
import logging
import os

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from .features import MONEY_IN, MONEY_OUT
from .session import Session, canonical, err
from .validate import Invalid, validate_event

logging.basicConfig(level=os.environ.get("NW_LOG_LEVEL", "INFO"),
                    format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("nightwatch")

app = FastAPI(title="Night Watch")
SESSIONS: dict[str, Session] = {}


@app.get("/health")
async def health():
    return {"status": "ok"}


def reply(status, body):
    return JSONResponse(status_code=status, content=body)


async def decide_event(ev):
    """Core entry point, also used by tests. Returns (status, body)."""
    try:
        validate_event(ev)
    except Invalid as exc:
        return err(400, exc.code)

    sid, typ = ev["session_id"], ev["type"]
    if typ == "SESSION_START":
        existing = SESSIONS.get(sid)
        if existing is not None:
            if ev["seq"] in existing.done:
                k, status, body = existing.done[ev["seq"]]
                if k == canonical(ev):
                    return status, body
            return err(409, "PAYLOAD_MISMATCH")
        SESSIONS[sid] = Session(ev)
        return 200, {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}

    session = SESSIONS.get(sid)
    if session is None:
        return err(400, "UNKNOWN_SESSION")
    if typ in MONEY_IN or typ in MONEY_OUT:
        if ev["account_id"] not in session.balances:
            return err(400, "UNKNOWN_ACCOUNT")
        if typ == "TRANSFER" and ev["rail"] == "INTERNAL" \
                and ev["counterparty"]["account_id"] not in session.balances:
            return err(400, "UNKNOWN_ACCOUNT")
    return await session.submit(ev)


def _reject_constant(name):
    # NaN, Infinity and -Infinity are not JSON
    raise ValueError(name)


@app.post("/decide")
async def decide(request: Request):
    raw = await request.body()
    try:
        ev = json.loads(raw, parse_constant=_reject_constant)
    except (ValueError, UnicodeDecodeError):
        return reply(400, {"error": "MALFORMED_JSON"})
    if not isinstance(ev, dict):
        return reply(400, {"error": "MALFORMED_JSON"})
    status, body = await decide_event(ev)
    if status != 200 or body.get("decision") != "ACK":
        log.info("%s #%s %s -> %s %s", ev.get("session_id"), ev.get("seq"), ev.get("type"), status,
                 body.get("error") or f"{body.get('decision')} {body.get('reason_codes')} {body.get('matched_rules')}")
    return reply(status, body)
