"""Per-night state: sequencing, ledger, holds, freezes and the decision pipeline."""
import asyncio
import json
import logging

from .compiler import compile_ruleset, provisional_ruleset
from .features import MONEY_IN, MONEY_OUT, FactResolver
from .rules import run_ruleset
from .timeutil import dhaka_hour_key, parse_ts
from .validate import payload_view

log = logging.getLogger("nightwatch.session")

ACK = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}
RULES_WAIT = 7.0  # seconds a money event waits for a ruleset still compiling


def canonical(ev):
    return json.dumps(payload_view(ev), sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def err(status, code):
    return status, {"error": code}


class Session:
    def __init__(self, start_event):
        cfg = start_event["config"]
        self.id = start_event["session_id"]
        self.start_key = canonical(start_event)
        self.gap_timeout = cfg["gap_timeout_ms"] / 1000.0
        self.capacity = cfg["hold_capacity_per_hour"]
        self.balances = {a["account_id"]: a["balance"] for a in cfg["accounts"]}
        self.frozen = set()
        self.holds = {}            # seq -> {account, amount, to, open}
        self.hold_count = {}       # Dhaka hour key -> final HOLDs
        self.confirmed_fraud = set()
        self.history = []          # [{"e": event, "t": epoch}]
        self.processed = {}        # seq -> event (valid processed events)
        self.done = {}             # seq -> (key, status, body)
        self.pending = {}          # seq -> (key, event, future)
        self.arrived = {}          # seq -> loop time it arrived (pending events only)
        self.given_up = set()
        self.next_seq = 2
        self.gap_handle = None
        self.gap_seq = None
        self.worker = None
        self.ruleset_task = self._compile(cfg["rules"], None)
        self.done[1] = (self.start_key, 200, dict(ACK))
        self.processed[1] = start_event
        self.history.append({"e": start_event, "t": parse_ts(start_event["ts"])})

    # ---------- rules ----------
    def _compile(self, ruleset, previous):
        # what cache + parser know right now; used if models are still busy when a payment needs rules
        self.provisional = provisional_ruleset(ruleset)
        self.rules_deadline = asyncio.get_event_loop().time() + RULES_WAIT

        async def run():
            try:
                return await compile_ruleset(ruleset)
            except Exception as exc:  # noqa: BLE001
                log.error("session %s: ruleset %s failed: %s", self.id, ruleset.get("version"), exc)
                if previous is None:
                    return {"version": None, "default": ruleset.get("default")
                            or {"decision": "APPROVE", "reason": "NONE"}, "rules": []}
                return await previous
        return asyncio.ensure_future(run())

    # ---------- sequencing ----------
    async def submit(self, ev):
        seq = ev["seq"]
        key = canonical(ev)
        if seq in self.done:
            k, status, body = self.done[seq]
            if k != key:
                return err(409, "PAYLOAD_MISMATCH")
            return status, body
        if seq in self.pending:
            k, _, fut = self.pending[seq]
            if k != key:
                return err(409, "PAYLOAD_MISMATCH")
            return await asyncio.shield(fut)
        if seq < self.next_seq or seq in self.given_up:
            return err(409, "STALE_SEQ")
        fut = asyncio.get_running_loop().create_future()
        self.pending[seq] = (key, ev, fut)
        self.arrived[seq] = asyncio.get_running_loop().time()
        self._kick()
        return await asyncio.shield(fut)

    def _kick(self):
        if self.worker is None or self.worker.done():
            self.worker = asyncio.ensure_future(self._drain())

    async def _drain(self):
        while True:
            if self.next_seq in self.pending:
                self._cancel_gap()
                key, ev, fut = self.pending.pop(self.next_seq)
                self.arrived.pop(self.next_seq, None)
                try:
                    status, body = await self._process(ev)
                except Exception:  # noqa: BLE001
                    log.exception("processing failed for %s seq %s", self.id, ev.get("seq"))
                    status, body = 200, dict(ACK)
                self.done[ev["seq"]] = (key, status, body)
                self.next_seq += 1
                if not fut.done():
                    fut.set_result((status, body))
                continue
            if self.pending:
                self._arm_gap()
            return

    def _arm_gap(self):
        # A missing seq is known to be missing from the moment any later event arrived, so the
        # wait is measured from the earliest waiting event. A run of lost seqs is then given up
        # together after one gap_timeout, instead of one timeout per lost seq.
        if self.gap_handle is not None and self.gap_seq == self.next_seq:
            return
        self._cancel_gap()
        loop = asyncio.get_running_loop()
        since = min((self.arrived[s] for s in self.pending if s in self.arrived), default=loop.time())
        delay = max(0.0, since + self.gap_timeout - loop.time())
        self.gap_seq = self.next_seq
        self.gap_handle = loop.call_later(delay, self._give_up, self.next_seq)

    def _cancel_gap(self):
        if self.gap_handle is not None:
            self.gap_handle.cancel()
        self.gap_handle = None
        self.gap_seq = None

    def _give_up(self, seq):
        self.gap_handle = None
        self.gap_seq = None
        if self.next_seq != seq or seq in self.pending:
            self._kick()
            return
        if self.worker is not None and not self.worker.done():
            # still processing; try again once the worker is free
            self.gap_handle = asyncio.get_running_loop().call_later(0.05, self._give_up, seq)
            self.gap_seq = seq
            return
        log.info("session %s: giving up seq %s", self.id, seq)
        self.given_up.add(seq)
        self.next_seq += 1
        self._kick()

    # ---------- processing ----------
    async def _process(self, ev):
        typ = ev["type"]
        t = parse_ts(ev["ts"])
        if typ in MONEY_IN or typ in MONEY_OUT:
            resp = await self._money(ev, t)
        else:
            if typ == "RULES_UPDATE":
                self.ruleset_task = self._compile(ev["rules"], self.ruleset_task)
            elif typ == "ANALYST_VERDICT":
                self._verdict(ev)
            resp = dict(ACK)
        self.processed[ev["seq"]] = ev
        self.history.append({"e": ev, "t": t})
        return 200, resp

    async def _current_ruleset(self, seq):
        task = self.ruleset_task
        if task.done():
            return task.result()
        remaining = self.rules_deadline - asyncio.get_event_loop().time()
        if remaining > 0:
            try:
                return await asyncio.wait_for(asyncio.shield(task), remaining)
            except asyncio.TimeoutError:
                pass
        log.warning("session %s: rules still compiling at seq %s, using parser-only rules", self.id, seq)
        return self.provisional

    def _verdict(self, ev):
        ref = ev["ref_seq"]
        verdict = ev["verdict"]
        if ref >= ev["seq"]:
            return
        target = self.processed.get(ref)
        hold = self.holds.get(ref)
        if hold is not None and hold["open"]:
            hold["open"] = False
            if verdict == "FRAUD":
                self.balances[hold["account"]] += hold["amount"]
            elif hold["to"] is not None:
                self.balances[hold["to"]] = self.balances.get(hold["to"], 0) + hold["amount"]
        if verdict == "FRAUD" and target is not None and target.get("type") == "TRANSFER":
            payee = (target.get("counterparty") or {}).get("account_id")
            if payee is not None:
                self.confirmed_fraud.add(payee)

    async def _money(self, ev, t):
        acct = ev["account_id"]
        amount = ev["amount"]
        typ = ev["type"]
        if typ in MONEY_IN:
            self.balances[acct] += amount
            return self._money_resp("APPROVE", ["NONE"], [], [], acct, None,
                                    f"APPROVE: {typ} of {amount} credited.")
        if acct in self.frozen:
            return self._money_resp("DECLINE", ["ACCOUNT_FROZEN"], [], [], acct, None,
                                    "DECLINE: the source account is frozen.")
        available = self.balances[acct]
        if available < amount:
            return self._money_resp("DECLINE", ["INSUFFICIENT_FUNDS"], [], [], acct, None,
                                    f"DECLINE: available balance {available} is lower than {amount}.")

        ruleset = await self._current_ruleset(ev["seq"])
        resolver = FactResolver(ev, t, self.history,
                                {"balance": available, "confirmed_fraud": self.confirmed_fraud})
        decision, reasons, matched, freeze, facts = run_ruleset(ruleset, resolver)

        note = ""
        if decision == "HOLD":
            hk = dhaka_hour_key(ev["ts"])
            used = self.hold_count.get(hk, 0)
            if used >= self.capacity:
                decision, reasons = "APPROVE", ["HOLD_CAPACITY_EXCEEDED"]
                note = f" Analyst capacity for hour {hk[-2:]} is used up, so approved."
            else:
                self.hold_count[hk] = used + 1

        actions = []
        if decision == "DECLINE" and freeze:
            actions = [{"type": "FREEZE", "account_id": acct}]
            self.frozen.add(acct)

        to = None
        if typ == "TRANSFER" and ev.get("rail") == "INTERNAL":
            to = (ev.get("counterparty") or {}).get("account_id")
        if decision == "APPROVE":
            self.balances[acct] -= amount
            if to is not None:
                self.balances[to] = self.balances.get(to, 0) + amount
        elif decision == "HOLD":
            self.balances[acct] -= amount
            self.holds[ev["seq"]] = {"account": acct, "amount": amount, "to": to, "open": True}

        rule_part = f"by {', '.join(matched)}" if matched else "by the default (no rule matched)"
        fact_part = ", ".join(f"{k}={json.dumps(v)}" for k, v in facts.items())
        expl = f"{decision} {rule_part} ({', '.join(reasons)}); facts: {fact_part or 'none'}.{note}"
        if actions:
            expl += f" Account {acct} frozen."
        return self._money_resp(decision, reasons, matched, actions, acct, facts, expl)

    def _money_resp(self, decision, reasons, matched, actions, acct, facts, expl):
        body = {"decision": decision, "reason_codes": reasons, "matched_rules": matched,
                "actions": actions, "balance_after": self.balances[acct]}
        if facts is not None:
            body["facts"] = facts
        body["explanation"] = expl
        return body
