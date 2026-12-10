"""Request validation (Problem Statement 7.2-7.7 and 8.4).

validate_event returns None when the event is well-formed, else an error code
(MISSING_FIELD / INVALID_FIELD / UNKNOWN_TYPE). Session and account checks are
done by the caller because they need session state.
"""
from .timeutil import parse_ts, valid_date

SEGMENTS = {"STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"}
AGE_BANDS = {"18-25", "26-35", "36-45", "46-59", "60+"}
RAILS = {"NPSB", "BEFTN", "RTGS", "INTERNAL"}
ENTRY_MODES = {"ONLINE", "POS"}
VERDICTS = {"FRAUD", "LEGIT"}


class Invalid(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


# Field checkers: each takes the value (already known to be present and non-null)
def s(v):
    return isinstance(v, str)


def i(v):
    return _is_int(v)


def pos_int(v):
    return _is_int(v) and v > 0


def nonneg_int(v):
    return _is_int(v) and v >= 0


def b(v):
    return isinstance(v, bool)


def ts(v):
    return parse_ts(v) is not None


def enum(values):
    return lambda v: isinstance(v, str) and v in values


CUSTOMER = {
    "id": s, "segment": enum(SEGMENTS), "age_band": enum(AGE_BANDS),
    "account_age_days": nonneg_int, "last_active_days": nonneg_int,
    "avg_monthly_out": nonneg_int, "home_geo": s,
}
COUNTERPARTY = {"account_id": s, "bank": s, "name": s}
BENEFICIARY = {"account_id": s, "bank": s, "name": s}
MERCHANT = {"id": s, "category": s, "country": s}

TYPE_FIELDS = {
    "ANALYST_VERDICT": {"ref_seq": pos_int, "verdict": enum(VERDICTS)},
    "BENEFICIARY_ADD": {"customer": CUSTOMER, "beneficiary": BENEFICIARY},
    "BILL_PAY": {"customer": CUSTOMER, "account_id": s, "amount": pos_int, "biller_category": s},
    "CARD_TXN": {"customer": CUSTOMER, "account_id": s, "amount": pos_int, "card_id": s,
                 "merchant": MERCHANT, "entry_mode": enum(ENTRY_MODES)},
    "DEVICE_CHANGE": {"customer": CUSTOMER, "old_device_id": s, "new_device_id": s},
    "LOGIN": {"customer": CUSTOMER, "device_id": s, "geo": s, "success": b},
    "MFS_CASHOUT": {"customer": CUSTOMER, "account_id": s, "amount": pos_int, "agent_id": s, "geo": s},
    "PASSWORD_RESET": {"customer": CUSTOMER, "device_id": s, "method": s},
    "REMITTANCE_IN": {"customer": CUSTOMER, "account_id": s, "amount": pos_int, "source_country": s},
    "RULES_UPDATE": {"rules": "RULESET"},
    "SALARY_CREDIT": {"customer": CUSTOMER, "account_id": s, "amount": pos_int, "source": s},
    "SESSION_END": {},
    "SESSION_START": {"config": "CONFIG"},
    "SIM_SWAP": {"customer": CUSTOMER},
    "TRANSFER": {"customer": CUSTOMER, "account_id": s, "amount": pos_int, "rail": enum(RAILS),
                 "device_id": s, "geo": s, "counterparty": "COUNTERPARTY"},
}
OPTIONAL_MEMO = {"MFS_CASHOUT", "TRANSFER"}


ENVELOPE = ("session_id", "seq", "type", "ts")  # received_at is left out: it has no order and nothing uses it


def _listed(v, chk):
    if isinstance(chk, dict) and isinstance(v, dict):
        return {k: _listed(v.get(k), c) for k, c in chk.items()}
    if chk == "COUNTERPARTY" and isinstance(v, dict):
        out = {k: v.get(k) for k in COUNTERPARTY}
        out["first_seen"] = v.get("first_seen")
        return out
    return v  # plain values, and whole rulesets / configs


def payload_view(ev):
    """The part of an event that identifies it for duplicate checks: the envelope (without
    received_at), the type's own fields and memo. Unlisted fields are ignored (Problem Statement 7.2)."""
    spec = TYPE_FIELDS.get(ev.get("type"), {})
    view = {k: ev.get(k) for k in ENVELOPE}
    for k, chk in spec.items():
        view[k] = _listed(ev.get(k), chk)
    if ev.get("type") in OPTIONAL_MEMO:
        view["memo"] = ev.get("memo")
    return view


def _check_block(obj, spec):
    """Two passes so a missing field wins over an invalid one only when it is the problem."""
    if not isinstance(obj, dict):
        raise Invalid("INVALID_FIELD")
    for k in spec:
        if obj.get(k) is None:
            raise Invalid("MISSING_FIELD")
    for k, chk in spec.items():
        _check_value(obj[k], chk)


def _check_value(v, chk):
    if isinstance(chk, dict):
        _check_block(v, chk)
    elif chk == "COUNTERPARTY":
        _check_block(v, COUNTERPARTY)
        if "first_seen" not in v:
            raise Invalid("MISSING_FIELD")
        fs = v["first_seen"]
        if fs is not None and not valid_date(fs):
            raise Invalid("INVALID_FIELD")
    elif chk == "RULESET":
        _check_ruleset(v)
    elif chk == "CONFIG":
        _check_config(v)
    elif not chk(v):
        raise Invalid("INVALID_FIELD")


DECISIONS = {"APPROVE", "HOLD", "DECLINE"}
RULE_REASONS = {"ACCOUNT_TAKEOVER", "MULE_ACTIVITY", "SOCIAL_ENGINEERING_SCAM", "CARD_TESTING",
                "DORMANT_REACTIVATION", "NONE"}
DEFAULT_SPEC = {"decision": enum(DECISIONS), "reason": enum(RULE_REASONS)}
RULE_SPEC = {"id": s, "priority": i, "enabled": b, "text": s}


def _check_ruleset(r):
    """Rule Language 1.1: version, default {decision, reason} and rules [{id, priority, enabled, text}]."""
    if not isinstance(r, dict):
        raise Invalid("INVALID_FIELD")
    for k in ("version", "default", "rules"):
        if r.get(k) is None:
            raise Invalid("MISSING_FIELD")
    if not isinstance(r["version"], str) or not isinstance(r["rules"], list):
        raise Invalid("INVALID_FIELD")
    _check_block(r["default"], DEFAULT_SPEC)
    for rule in r["rules"]:
        _check_block(rule, RULE_SPEC)


def _check_config(c):
    if not isinstance(c, dict):
        raise Invalid("INVALID_FIELD")
    spec = {"night_start": ts, "night_end": ts, "hold_capacity_per_hour": nonneg_int,
            "gap_timeout_ms": nonneg_int, "accounts": "ACCOUNTS", "rules": "RULESET"}
    for k in spec:
        if c.get(k) is None:
            raise Invalid("MISSING_FIELD")
    for k, chk in spec.items():
        if chk == "ACCOUNTS":
            if not isinstance(c[k], list):
                raise Invalid("INVALID_FIELD")
            for a in c[k]:
                _check_block(a, {"account_id": s, "customer_id": s, "balance": i})
        else:
            _check_value(c[k], chk)


def validate_event(ev):
    if not isinstance(ev, dict):
        raise Invalid("MALFORMED_JSON")
    for k in ("session_id", "seq", "type", "ts", "received_at"):
        if ev.get(k) is None:
            raise Invalid("MISSING_FIELD")
    if not isinstance(ev["type"], str):
        raise Invalid("INVALID_FIELD")
    if ev["type"] not in TYPE_FIELDS:
        raise Invalid("UNKNOWN_TYPE")
    if not isinstance(ev["session_id"], str) or not pos_int(ev["seq"]):
        raise Invalid("INVALID_FIELD")
    t, r = parse_ts(ev["ts"]), parse_ts(ev["received_at"])
    if t is None or r is None or r < t:
        raise Invalid("INVALID_FIELD")
    _check_block(ev, TYPE_FIELDS[ev["type"]])
    if ev["type"] in OPTIONAL_MEMO and ev.get("memo") is not None and not isinstance(ev["memo"], str):
        raise Invalid("INVALID_FIELD")
