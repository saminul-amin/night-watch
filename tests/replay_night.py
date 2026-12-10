"""Replay a Night file (like Night_Watch_Night_0.json) against a running service and grade it.

Usage: python tests/replay_night.py NIGHT.json [BASE_URL] [--repeat N]

Sequential waves are sent one at a time; each out-of-order block is sent
concurrently in its wave's order, 50 ms apart. The session id gets a random
suffix so a night can be replayed against the same server many times.
"""
import asyncio
import json
import sys
import uuid

import httpx

GRADED = ("decision", "reason_codes", "matched_rules", "actions", "balance_after")


def compare(exp_status, exp_body, status, body):
    problems = []
    if status != exp_status:
        problems.append(f"status {status} != {exp_status}")
    if exp_status != 200:
        if body.get("error") != exp_body.get("error"):
            problems.append(f"error {body.get('error')} != {exp_body.get('error')}")
        return problems
    for f in GRADED:
        if f in exp_body and body.get(f) != exp_body[f]:
            problems.append(f"{f}: got {body.get(f)!r} want {exp_body[f]!r}")
    for k, v in (exp_body.get("facts") or {}).items():
        got = (body.get("facts") or {}).get(k)
        if got != v or type(got) is not type(v):
            problems.append(f"facts[{k}]: got {got!r} want {v!r}")
    return problems


async def run_night(night, base, client):
    suffix = uuid.uuid4().hex[:6]
    ooo_orders = [w["order"] for w in night.get("waves", []) if w.get("kind") == "ooo"]
    deliveries = night["deliveries"]
    for d in deliveries:
        d["event"] = dict(d["event"])
        if isinstance(d["event"].get("session_id"), str):
            d["event"]["session_id"] += "-" + suffix

    async def send(d, delay=0.0):
        await asyncio.sleep(delay)
        r = await client.post(f"{base}/decide", content=json.dumps(d["event"]),
                              headers={"content-type": "application/json"})
        try:
            body = r.json()
        except ValueError:
            body = {"_raw": r.text}
        return d, r.status_code, body

    results = []
    i = 0
    while i < len(deliveries):
        d = deliveries[i]
        if d.get("wave") == "ooo":
            block = d.get("block", 0)
            group = []
            while i < len(deliveries) and deliveries[i].get("wave") == "ooo" \
                    and deliveries[i].get("block", 0) == block:
                group.append(deliveries[i])
                i += 1
            order = ooo_orders[block] if block < len(ooo_orders) else [g["event"]["seq"] for g in group]
            by_seq = {g["event"]["seq"]: g for g in group}
            sendlist = [by_seq[s] for s in order if s in by_seq] + [g for g in group if g["event"]["seq"] not in order]
            results += await asyncio.gather(*(send(g, 0.05 * k) for k, g in enumerate(sendlist)))
        else:
            results.append(await send(d))
            i += 1

    failures = 0
    for d, status, body in results:
        probs = compare(d.get("status", 200), d.get("body", {}), status, body)
        seq = d["event"].get("seq")
        if probs:
            failures += 1
            print(f"  FAIL seq {seq} {d['event'].get('type')}: " + "; ".join(probs))
        else:
            print(f"  ok   seq {seq} {d['event'].get('type')} -> {status} {body.get('decision', body.get('error'))}")
    return failures, len(results)


async def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    repeat = 1
    if "--repeat" in sys.argv:
        repeat = int(sys.argv[sys.argv.index("--repeat") + 1])
        args = [a for a in args if a != str(repeat)]
    path = args[0]
    base = args[1] if len(args) > 1 else "http://127.0.0.1:8000"
    async with httpx.AsyncClient(timeout=10) as client:
        nights = [json.load(open(path, encoding="utf-8")) for _ in range(repeat)]
        outcomes = await asyncio.gather(*(run_night(n, base, client) for n in nights))
    fails = sum(f for f, _ in outcomes)
    total = sum(t for _, t in outcomes)
    print(f"\n{total - fails}/{total} deliveries correct across {repeat} concurrent run(s)")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    asyncio.run(main())
