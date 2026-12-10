"""In-process edge-case tests. Run: python -m tests.test_engine (from night-watch/)."""
import asyncio
import copy
import time

from app import compiler
from app.main import decide_event

CUST = {"id": "C-1", "segment": "SALARIED", "age_band": "26-35", "avg_monthly_out": 30000,
        "home_geo": "Dhaka", "account_age_days": 100, "last_active_days": 1}
CUST2 = dict(CUST, id="C-2")

RULES = {
    "T-freeze": {"when": {"fact": "event.amount", "op": "gte", "value": 9000},
                 "then": {"decision": "DECLINE", "reason": "MULE_ACTIVITY", "freeze": True}, "stop": True},
    "T-hold": {"when": {"all": [{"fact": "event.amount", "op": "gte", "value": 1000},
                                {"fact": "f.out_count_10m", "op": "gte", "value": 0}]},
               "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": False}, "stop": False},
    "T-cf": {"when": {"fact": "counterparty.confirmed_fraud", "op": "eq", "value": True},
             "then": {"decision": "DECLINE", "reason": "SOCIAL_ENGINEERING_SCAM", "freeze": False}, "stop": False},
    "T-num1": {"when": {"fact": "counterparty.is_new", "op": "eq", "value": 1},
               "then": {"decision": "DECLINE", "reason": "NONE", "freeze": False}, "stop": False},
    "T-notin": {"when": {"not": {"fact": "event.memo", "op": "neq", "value": "x"}},
                "then": {"decision": "HOLD", "reason": "NONE", "freeze": False}, "stop": False},
}
RULES.update({
    "C-decline-mule": {"when": {"fact": "event.amount", "op": "gte", "value": 500},
                       "then": {"decision": "DECLINE", "reason": "MULE_ACTIVITY", "freeze": False}, "stop": False},
    "C-hold-ato": {"when": {"fact": "event.amount", "op": "gte", "value": 500},
                   "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": False}, "stop": False},
    "C-decline-scam": {"when": {"fact": "event.amount", "op": "gte", "value": 500},
                       "then": {"decision": "DECLINE", "reason": "SOCIAL_ENGINEERING_SCAM", "freeze": False}, "stop": False},
    "C-approve-none": {"when": {"fact": "event.amount", "op": "gte", "value": 500},
                       "then": {"decision": "APPROVE", "reason": "NONE", "freeze": False}, "stop": False},
    "C-hold-none": {"when": {"fact": "event.amount", "op": "gte", "value": 500},
                    "then": {"decision": "HOLD", "reason": "NONE", "freeze": False}, "stop": False},
})
compiler._cache.update(RULES)

FAILS = []
N = 0


def check(name, got, want):
    global N
    N += 1
    if got != want:
        FAILS.append(name)
        print(f"FAIL {name}: got {got!r} want {want!r}")


def start(sid, rule_ids, cap=5, gap=300, balances=(100000, 50000)):
    return {"session_id": sid, "seq": 1, "type": "SESSION_START", "ts": "2026-12-10T22:00:00+06:00",
            "received_at": "2026-12-10T22:00:00+06:00",
            "config": {"night_start": "2026-12-10T22:00:00+06:00", "night_end": "2026-12-11T04:00:00+06:00",
                       "hold_capacity_per_hour": cap, "gap_timeout_ms": gap,
                       "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": balances[0]},
                                    {"account_id": "A-2", "customer_id": "C-2", "balance": balances[1]}],
                       "rules": {"version": "T", "default": {"decision": "APPROVE", "reason": "NONE"},
                                 "rules": [{"id": r, "priority": i, "enabled": True, "text": r}
                                           for i, r in enumerate(rule_ids)]}}}


def ts(minute):
    return f"2026-12-10T22:{minute:02d}:00+06:00"


def transfer(sid, seq, minute, amount, to="X-9", rail="NPSB", first_seen=None, acct="A-1", cust=CUST, memo=None):
    ev = {"session_id": sid, "seq": seq, "type": "TRANSFER", "ts": ts(minute), "received_at": ts(minute),
          "customer": cust, "account_id": acct, "amount": amount, "rail": rail, "device_id": "D-1",
          "geo": "Dhaka", "counterparty": {"account_id": to, "bank": "B", "name": "N", "first_seen": first_seen}}
    if memo is not None:
        ev["memo"] = memo
    return ev


def simple(sid, seq, minute, typ, **kw):
    return {"session_id": sid, "seq": seq, "type": typ, "ts": ts(minute), "received_at": ts(minute), **kw}


async def t_validation():
    s = "V"
    await decide_event(start(s, []))
    ev = transfer(s, 2, 1, 100)
    bad = copy.deepcopy(ev); del bad["amount"]
    check("missing amount", await decide_event(bad), (400, {"error": "MISSING_FIELD"}))
    bad = copy.deepcopy(ev); bad["amount"] = -5
    check("negative amount", await decide_event(bad), (400, {"error": "INVALID_FIELD"}))
    bad = copy.deepcopy(ev); bad["amount"] = 10.5
    check("float amount", await decide_event(bad), (400, {"error": "INVALID_FIELD"}))
    bad = copy.deepcopy(ev); bad["rail"] = "SWIFT"
    check("bad rail", await decide_event(bad), (400, {"error": "INVALID_FIELD"}))
    bad = copy.deepcopy(ev); bad["ts"] = "2026-12-10 22:01:00"
    check("bad ts", await decide_event(bad), (400, {"error": "INVALID_FIELD"}))
    bad = copy.deepcopy(ev); bad["type"] = "WIRE"
    check("unknown type", await decide_event(bad), (400, {"error": "UNKNOWN_TYPE"}))
    bad = copy.deepcopy(ev); bad["session_id"] = "nope"
    check("unknown session", await decide_event(bad), (400, {"error": "UNKNOWN_SESSION"}))
    bad = copy.deepcopy(ev); bad["account_id"] = "A-77"
    check("unknown account", await decide_event(bad), (400, {"error": "UNKNOWN_ACCOUNT"}))
    bad = transfer(s, 2, 1, 100, to="A-77", rail="INTERNAL")
    check("unknown internal payee", await decide_event(bad), (400, {"error": "UNKNOWN_ACCOUNT"}))
    bad = copy.deepcopy(ev); del bad["counterparty"]["first_seen"]
    check("first_seen key missing", await decide_event(bad), (400, {"error": "MISSING_FIELD"}))
    bad = copy.deepcopy(ev); bad["customer"] = dict(CUST, segment=None)
    check("customer field null", await decide_event(bad), (400, {"error": "MISSING_FIELD"}))
    # the valid event still gets seq 2 after all those invalid ones
    st, body = await decide_event(ev)
    check("valid after invalid", (st, body["decision"], body["balance_after"]), (200, "APPROVE", 99900))


async def t_duplicates_and_gap():
    s = "D"
    await decide_event(start(s, [], gap=300))
    ev2 = transfer(s, 2, 1, 100)
    r1 = await decide_event(ev2)
    check("duplicate replays", await decide_event(copy.deepcopy(ev2)), r1)
    changed = transfer(s, 2, 1, 200)
    check("payload mismatch", await decide_event(changed), (409, {"error": "PAYLOAD_MISMATCH"}))
    # seq 3 lost; seq 4 must be processed after the gap timeout
    t0 = time.monotonic()
    st, body = await decide_event(transfer(s, 4, 3, 100))
    waited = time.monotonic() - t0
    check("gap released seq 4", (st, body["balance_after"]), (200, 99800))
    check("gap wait ~0.3s", 0.25 <= waited <= 1.0, True)
    check("late seq 3 is stale", await decide_event(transfer(s, 3, 2, 100)), (409, {"error": "STALE_SEQ"}))
    # out of order: 6 before 5, both arrive within the gap
    a = asyncio.ensure_future(decide_event(transfer(s, 6, 5, 100)))
    await asyncio.sleep(0.05)
    b = await decide_event(transfer(s, 5, 4, 100))
    a = await a
    check("ooo 5", b[1]["balance_after"], 99700)
    check("ooo 6", a[1]["balance_after"], 99600)
    # duplicate arriving while still pending
    p1 = asyncio.ensure_future(decide_event(transfer(s, 8, 7, 100)))
    p2 = asyncio.ensure_future(decide_event(transfer(s, 8, 7, 100)))
    await asyncio.sleep(0.02)
    await decide_event(transfer(s, 7, 6, 100))
    r8a, r8b = await p1, await p2
    check("pending duplicate", r8a, r8b)


async def t_ledger():
    s = "L"
    await decide_event(start(s, ["T-freeze", "T-hold"], cap=1, balances=(10000, 500)))
    st, b = await decide_event(transfer(s, 2, 1, 600, acct="A-2", cust=CUST2))
    check("insufficient", (b["decision"], b["reason_codes"], b["matched_rules"], b["balance_after"]),
          ("DECLINE", ["INSUFFICIENT_FUNDS"], [], 500))
    st, b = await decide_event(transfer(s, 3, 2, 2000))
    check("hold", (b["decision"], b["matched_rules"], b["balance_after"]), ("HOLD", ["T-hold"], 8000))
    check("facts echoed", b["facts"], {"f.out_count_10m": 0})
    st, b = await decide_event(transfer(s, 4, 3, 2000))
    check("hold capacity", (b["decision"], b["reason_codes"], b["matched_rules"], b["balance_after"]),
          ("APPROVE", ["HOLD_CAPACITY_EXCEEDED"], ["T-hold"], 6000))
    await decide_event(simple(s, 5, 4, "ANALYST_VERDICT", ref_seq=3, verdict="FRAUD"))
    st, b = await decide_event(transfer(s, 6, 5, 100))
    check("fraud verdict released hold", b["balance_after"], 7900)
    await decide_event(simple(s, 7, 6, "ANALYST_VERDICT", ref_seq=3, verdict="LEGIT"))
    st, b = await decide_event(transfer(s, 8, 7, 100))
    check("second verdict no effect", b["balance_after"], 7800)
    # money in
    st, b = await decide_event(simple(s, 9, 8, "SALARY_CREDIT", customer=CUST, account_id="A-1",
                                      amount=5000, source="ACME"))
    check("salary", (b["decision"], b["reason_codes"], b["balance_after"]), ("APPROVE", ["NONE"], 12800))
    st, b = await decide_event(transfer(s, 10, 9, 9000))
    check("freeze", (b["decision"], b["actions"], b["matched_rules"], b["balance_after"]),
          ("DECLINE", [{"type": "FREEZE", "account_id": "A-1"}], ["T-freeze"], 12800))
    st, b = await decide_event(transfer(s, 11, 10, 10))
    check("frozen", (b["decision"], b["reason_codes"]), ("DECLINE", ["ACCOUNT_FROZEN"]))
    st, b = await decide_event(simple(s, 12, 11, "REMITTANCE_IN", customer=CUST, account_id="A-1",
                                      amount=100, source_country="AE"))
    check("credit into frozen", (b["decision"], b["balance_after"]), ("APPROVE", 12900))
    # next hour has fresh capacity
    ev = transfer(s, 13, 12, 2000, acct="A-2", cust=CUST2)
    ev["ts"] = ev["received_at"] = "2026-12-10T23:01:00+06:00"
    await decide_event(simple(s, 13, 11, "SALARY_CREDIT", customer=CUST2, account_id="A-2", amount=5000, source="X")
                       | {"ts": "2026-12-10T23:00:00+06:00", "received_at": "2026-12-10T23:00:00+06:00"})
    ev["seq"] = 14
    st, b = await decide_event(ev)
    check("new hour hold", (b["decision"], b["balance_after"]), ("HOLD", 3500))


async def t_internal_and_fraud_payee():
    s = "I"
    await decide_event(start(s, ["T-hold", "T-cf"], cap=5))
    st, b = await decide_event(transfer(s, 2, 1, 1500, to="A-2", rail="INTERNAL"))
    check("internal hold", b["decision"], "HOLD")
    await decide_event(simple(s, 3, 2, "ANALYST_VERDICT", ref_seq=2, verdict="LEGIT"))
    st, b = await decide_event(transfer(s, 4, 3, 10, acct="A-2", cust=CUST2, to="X-5"))
    check("legit credited receiver", b["balance_after"], 51490)
    await decide_event(simple(s, 5, 4, "ANALYST_VERDICT", ref_seq=4, verdict="FRAUD"))
    st, b = await decide_event(transfer(s, 6, 5, 10, to="X-5"))
    check("confirmed fraud payee", (b["decision"], b["matched_rules"], b["facts"].get("counterparty.confirmed_fraud")),
          ("DECLINE", ["T-cf"], True))


async def t_types():
    s = "Y"
    await decide_event(start(s, ["T-num1", "T-notin"]))
    st, b = await decide_event(transfer(s, 2, 1, 10))
    check("bool != number 1, missing memo -> not(neq) true",
          (b["decision"], b["matched_rules"], b["facts"]), ("HOLD", ["T-notin"], {"counterparty.is_new": True}))
    st, b = await decide_event(transfer(s, 3, 2, 10, memo="y"))
    check("memo y", b["decision"], "APPROVE")


async def t_audit_fixes():
    # list / object type: 400 INVALID_FIELD, not a crash
    s = "S-audit"
    await decide_event(start(s, [], gap=400))
    for bad_type in (["LOGIN"], {"x": 1}):
        bad = simple(s, 2, 1, "SIM_SWAP"); bad["type"] = bad_type
        check(f"type {type(bad_type).__name__}", await decide_event(bad), (400, {"error": "INVALID_FIELD"}))
    # duplicates: a new received_at or an unlisted field is still the same payload
    ev2 = transfer(s, 2, 1, 100)
    r1 = await decide_event(copy.deepcopy(ev2))
    again = copy.deepcopy(ev2); again["received_at"] = ts(5)
    check("dup with new received_at replays", await decide_event(again), r1)
    again = copy.deepcopy(ev2); again["trace_id"] = "abc"; again["customer"] = dict(again["customer"], extra=1)
    check("dup with unlisted fields replays", await decide_event(again), r1)
    again = copy.deepcopy(ev2); again["memo"] = "hello"
    check("dup with a new memo mismatches", await decide_event(again), (409, {"error": "PAYLOAD_MISMATCH"}))
    # five seqs lost in a row (3..7): seq 8 is answered after one gap timeout, not five
    t0 = time.monotonic()
    st, body = await decide_event(transfer(s, 8, 9, 100))
    waited = time.monotonic() - t0
    check("run of 5 lost seqs released together", (st, body["balance_after"]), (200, 99800))
    check("run of 5 lost seqs waits ~0.4s", 0.35 <= waited <= 0.9, True)
    for late in (3, 7):
        check(f"late copy of lost seq {late} is stale", await decide_event(transfer(s, late, 2, 100)),
              (409, {"error": "STALE_SEQ"}))
    # two gaps in one wave (10 and 12 lost, 11 and 13 arrive together): both answered after one timeout
    t0 = time.monotonic()
    a, b = await asyncio.gather(decide_event(transfer(s, 11, 11, 100)), decide_event(transfer(s, 13, 13, 100)))
    waited = time.monotonic() - t0
    check("two gaps in one wave", (a[0], b[0], b[1]["balance_after"]), (200, 200, 99600))
    check("two gaps wait ~0.4s", waited <= 0.9, True)


async def t_ruleset_shape():
    cases = [
        ("rule missing priority", lambda c: c["rules"]["rules"].append({"id": "R", "enabled": True, "text": "x"}), "MISSING_FIELD"),
        ("rule priority string", lambda c: c["rules"]["rules"].append({"id": "R", "priority": "1", "enabled": True, "text": "x"}), "INVALID_FIELD"),
        ("rule enabled 1", lambda c: c["rules"]["rules"].append({"id": "R", "priority": 1, "enabled": 1, "text": "x"}), "INVALID_FIELD"),
        ("default decision ACK", lambda c: c["rules"]["default"].update(decision="ACK"), "INVALID_FIELD"),
        ("default reason not a family", lambda c: c["rules"]["default"].update(reason="ACCOUNT_FROZEN"), "INVALID_FIELD"),
        ("version number", lambda c: c["rules"].update(version=3), "INVALID_FIELD"),
    ]
    for name, mutate, code in cases:
        ev = start("S-shape-" + name, [])
        mutate(ev["config"])
        check(name, await decide_event(ev), (400, {"error": code}))
    ev = start("S-shape-ok", [])
    ev["config"]["rules"]["rules"].append({"id": "R", "priority": -3, "enabled": False, "text": ""})
    check("disabled rule with empty text is valid", (await decide_event(ev))[0], 200)


async def t_clarifications():
    # 1 + 2: strictest decision wins; reasons only from rules with that decision, in evaluation order
    s = "S-clar-1"
    await decide_event(start(s, ["C-hold-ato", "C-decline-mule", "C-approve-none", "C-decline-scam"]))
    st, b = await decide_event(transfer(s, 2, 1, 600))
    check("strictest wins, reasons of DECLINE rules only",
          (b["decision"], b["reason_codes"], b["matched_rules"]),
          ("DECLINE", ["MULE_ACTIVITY", "SOCIAL_ENGINEERING_SCAM"],
           ["C-hold-ato", "C-decline-mule", "C-approve-none", "C-decline-scam"]))
    s = "S-clar-2"
    await decide_event(start(s, ["C-approve-none", "C-hold-none"]))
    st, b = await decide_event(transfer(s, 2, 1, 600))
    check("winning HOLD rule says NONE -> [NONE]", (b["decision"], b["reason_codes"]), ("HOLD", ["NONE"]))
    s = "S-clar-3"
    await decide_event(start(s, ["C-hold-none", "C-hold-ato"]))
    st, b = await decide_event(transfer(s, 2, 1, 600))
    check("NONE dropped when a real reason exists", b["reason_codes"], ["ACCOUNT_TAKEOVER"])
    # 3: a duplicate may differ only in received_at
    s = "S-clar-4"
    await decide_event(start(s, []))
    ev = transfer(s, 2, 1, 100)
    first = await decide_event(copy.deepcopy(ev))
    ev["received_at"] = ts(7)
    check("duplicate with different received_at replays", await decide_event(ev), first)


async def main():
    for t in (t_validation, t_duplicates_and_gap, t_ledger, t_internal_and_fraud_payee, t_types, t_audit_fixes, t_ruleset_shape, t_clarifications):
        await t()
    print(f"{N - len(FAILS)}/{N} checks passed")
    raise SystemExit(1 if FAILS else 0)


if __name__ == "__main__":
    asyncio.run(main())
