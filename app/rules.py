"""Compiled-rule validation and evaluation (Rule Language sections 1.1-1.4)."""
import unicodedata

from .features import is_keyword

OPS = {"eq", "neq", "gt", "gte", "lt", "lte", "in", "not_in", "contains_any", "is_missing"}
DECISIONS = {"APPROVE", "HOLD", "DECLINE"}
REASONS = {"ACCOUNT_TAKEOVER", "MULE_ACTIVITY", "SOCIAL_ENGINEERING_SCAM",
           "CARD_TESTING", "DORMANT_REACTIVATION", "NONE"}
SEVERITY = {"APPROVE": 0, "HOLD": 1, "DECLINE": 2}


class RuleError(ValueError):
    pass


def check_condition(c, depth=0):
    if depth > 12 or not isinstance(c, dict):
        raise RuleError(f"bad condition: {c!r}")
    if "all" in c or "any" in c:
        k = "all" if "all" in c else "any"
        if set(c) != {k} or not isinstance(c[k], list):
            raise RuleError(f"bad group: {c!r}")
        for x in c[k]:
            check_condition(x, depth + 1)
        return
    if "not" in c:
        if set(c) != {"not"}:
            raise RuleError(f"bad not: {c!r}")
        check_condition(c["not"], depth + 1)
        return
    if "fact" not in c or "op" not in c:
        raise RuleError(f"bad leaf: {c!r}")
    if not isinstance(c["fact"], str) or c["op"] not in OPS:
        raise RuleError(f"bad leaf: {c!r}")
    if c["op"] != "is_missing" and "value" not in c:
        raise RuleError(f"leaf without value: {c!r}")
    extra = set(c) - {"fact", "op", "value"}
    if extra:
        raise RuleError(f"extra keys in leaf: {extra}")


EVENT_PATHS = {
    "event.type", "event.amount", "event.account_id", "event.customer.id", "event.customer.segment",
    "event.customer.age_band", "event.customer.account_age_days", "event.customer.last_active_days",
    "event.customer.avg_monthly_out", "event.customer.home_geo", "event.geo", "event.device_id", "event.rail",
    "event.memo", "event.counterparty.account_id", "event.counterparty.bank", "event.counterparty.name",
    "event.counterparty.first_seen", "event.agent_id", "event.card_id", "event.merchant.id",
    "event.merchant.category", "event.merchant.country", "event.entry_mode", "event.biller_category",
    "event.source", "event.source_country", "event.success", "event.old_device_id", "event.new_device_id",
    "event.method", "event.beneficiary.account_id", "event.beneficiary.bank", "event.beneficiary.name",
    "event.ref_seq", "event.verdict", "event.seq", "event.ts", "event.session_id",
}


def check_fact_names(cond):
    """Reject made-up keywords (a model inventing f.something). undefined.* is allowed on purpose."""
    for name in facts_read(cond):
        if is_keyword(name) or name in EVENT_PATHS or name.startswith("undefined."):
            continue
        raise RuleError(f"unknown keyword {name}")


def normalize_compiled(obj):
    """Validate an LLM-produced rule body; return {when, then, stop}."""
    if not isinstance(obj, dict):
        raise RuleError("not an object")
    when, then, stop = obj.get("when"), obj.get("then"), obj.get("stop")
    check_condition(when)
    if not isinstance(then, dict):
        raise RuleError("then missing")
    decision, reason = then.get("decision"), then.get("reason")
    if decision not in DECISIONS or reason not in REASONS:
        raise RuleError(f"bad outcome {then!r}")
    freeze = then.get("freeze", False)
    if not isinstance(freeze, bool) or not isinstance(stop, bool):
        raise RuleError("freeze/stop must be booleans")
    if decision != "DECLINE":
        freeze = False
    return {"when": when, "then": {"decision": decision, "reason": reason, "freeze": freeze}, "stop": stop}


def facts_read(cond, acc=None):
    """Every fact name a condition reads, in first-seen order."""
    if acc is None:
        acc = []
    if "all" in cond or "any" in cond:
        for x in cond.get("all", cond.get("any", [])):
            facts_read(x, acc)
    elif "not" in cond:
        facts_read(cond["not"], acc)
    else:
        if cond["fact"] not in acc:
            acc.append(cond["fact"])
    return acc


def _tag(v):
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "bool"
    if isinstance(v, (int, float)):
        return "num"
    if isinstance(v, str):
        return "str"
    if isinstance(v, list):
        return "array"
    if isinstance(v, dict):
        return "object"
    return "other"


def _norm(s):
    return unicodedata.normalize("NFC", s).lower()


def eval_leaf(fact, op, value):
    if op == "is_missing":
        return fact is None
    if fact is None:
        return False
    ft = _tag(fact)
    if op in ("eq", "neq"):
        if ft != _tag(value):
            return False
        return (fact == value) if op == "eq" else (fact != value)
    if op in ("gt", "gte", "lt", "lte"):
        if ft != "num" or _tag(value) != "num":
            return False
        if op == "gt":
            return fact > value
        if op == "gte":
            return fact >= value
        if op == "lt":
            return fact < value
        return fact <= value
    if op in ("in", "not_in"):
        if not isinstance(value, list):
            return False
        found = any(_tag(x) == ft and x == fact for x in value)
        return found if op == "in" else not found
    if op == "contains_any":
        if ft != "str" or not isinstance(value, list):
            return False
        hay = _norm(fact)
        return any(isinstance(x, str) and _norm(x) in hay for x in value)
    return False


def eval_condition(c, resolver):
    if "all" in c:
        return all(eval_condition(x, resolver) for x in c["all"])
    if "any" in c:
        return any(eval_condition(x, resolver) for x in c["any"])
    if "not" in c:
        return not eval_condition(c["not"], resolver)
    return eval_leaf(resolver.get(c["fact"]), c["op"], c.get("value"))


def run_ruleset(ruleset, resolver):
    """Evaluate a compiled ruleset.

    ruleset: {"default": {decision, reason}, "rules": [{id, priority, enabled, when, then, stop}]}
    Returns (decision, reason_codes, matched_ids, freeze, facts).
    """
    rules = [r for r in ruleset["rules"] if r.get("enabled")]
    rules.sort(key=lambda r: (r["priority"], r["id"]))

    # facts: every keyword fact any enabled rule reads, whether or not it gets evaluated
    facts = {}
    for r in rules:
        for name in facts_read(r["when"]):
            if is_keyword(name) and name not in facts:
                facts[name] = resolver.get(name)

    matched = []
    for r in rules:
        if eval_condition(r["when"], resolver):
            matched.append(r)
            if r["stop"]:
                break

    if not matched:
        d = ruleset["default"]
        return d["decision"], [d["reason"]], [], False, facts

    decision = max((r["then"]["decision"] for r in matched), key=lambda d: SEVERITY[d])
    # Organisers' clarification: reasons come only from matched rules whose decision is the
    # winning decision; evaluation order, no repeats, ["NONE"] when nothing is left to report.
    reasons = []
    for r in matched:
        if r["then"]["decision"] != decision:
            continue
        reason = r["then"]["reason"]
        if reason != "NONE" and reason not in reasons:
            reasons.append(reason)
    if not reasons:
        reasons = ["NONE"]
    freeze = decision == "DECLINE" and any(
        r["then"]["decision"] == "DECLINE" and r["then"]["freeze"] for r in matched)
    return decision, reasons, [r["id"] for r in matched], freeze, facts
