"""Built-in facts and features of the keyword table (Rule Language section 2).

A history entry is a dict: {"e": <raw event>, "t": <epoch seconds>}.
Every function returns None for a missing value.
"""
from .timeutil import dhaka_date, dhaka_hour
from datetime import date

OUT4 = ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY")
MONEY_IN = ("SALARY_CREDIT", "REMITTANCE_IN")
MONEY_OUT = OUT4


def _customer_id(e):
    c = e.get("customer")
    return c.get("id") if isinstance(c, dict) else None


def _payee(e):
    c = e.get("counterparty")
    return c.get("account_id") if isinstance(c, dict) else None


KEY_GETTERS = {
    "account": lambda e: e.get("account_id"),
    "customer": _customer_id,
    "card": lambda e: e.get("card_id"),
    "device": lambda e: e.get("device_id"),
    "payee": _payee,
}


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _amount(e):
    a = e.get("amount")
    return a if _is_int(a) else None


def _failed(e):
    return e.get("success") is False


def _succeeded(e):
    return e.get("success") is True


def _first_seen_missing(e):
    c = e.get("counterparty")
    return not isinstance(c, dict) or c.get("first_seen") is None


def _big(e):
    a = _amount(e)
    return a is not None and a >= 10000


def _small(e):
    a = _amount(e)
    return a is not None and a <= 100


def F(kind, types, key, window=None, incl=False, filt=None, field=None):
    return {"kind": kind, "types": types, "key": key, "window": window,
            "incl": incl, "filt": filt, "field": field}


FEATURES = {
    "f.agents_90m": F("distinct", ("MFS_CASHOUT",), "account", 90, True, field=lambda e: e.get("agent_id")),
    "f.bills_20m": F("count", ("BILL_PAY",), "account", 20),
    "f.card_30m": F("count", ("CARD_TXN",), "card", 30),
    "f.card_cnt_5m": F("count", ("CARD_TXN",), "card", 5),
    "f.card_count_10m": F("count", ("CARD_TXN",), "card", 10),
    "f.card_max_120m": F("max", ("CARD_TXN",), "card", 120, True),
    "f.card_max_30m": F("max", ("CARD_TXN",), "card", 30),
    "f.card_txn_15m": F("count", ("CARD_TXN",), "card", 15),
    "f.cash_count_60m": F("count", ("MFS_CASHOUT",), "customer", 60),
    "f.cash_max_45m": F("max", ("MFS_CASHOUT",), "account", 45),
    "f.cashouts_10m": F("count", ("MFS_CASHOUT",), "account", 10),
    "f.cp_senders_30m": F("distinct", ("TRANSFER",), "payee", 30, True, field=lambda e: e.get("account_id")),
    "f.cust_amt_60m": F("sum", ("TRANSFER", "LOGIN"), "customer", 60),
    "f.dev_big_60m": F("count", ("TRANSFER", "MFS_CASHOUT"), "device", 60, filt=_big),
    "f.dev_fail_30m": F("count", ("LOGIN",), "device", 30, filt=_failed),
    "f.dev_people_60m": F("distinct", ("LOGIN", "TRANSFER"), "device", 60, field=_customer_id),
    "f.devices_60m": F("distinct", ("LOGIN",), "customer", 60, field=lambda e: e.get("device_id")),
    "f.failed_25m": F("count", ("LOGIN",), "customer", 25, filt=_failed),
    "f.last_memo": F("last", ("TRANSFER",), "account", field=lambda e: e.get("memo")),
    "f.last_out_memo": F("last", ("TRANSFER", "MFS_CASHOUT"), "account", field=lambda e: e.get("memo")),
    "f.last_reset_method": F("last", ("PASSWORD_RESET",), "customer", field=lambda e: e.get("method")),
    "f.mins_since_device_change": F("since", ("DEVICE_CHANGE",), "customer"),
    "f.mins_since_fail": F("since", ("LOGIN",), "customer", filt=_failed),
    "f.mins_since_login": F("since", ("LOGIN",), "customer", filt=_succeeded),
    "f.mins_since_out": F("since", OUT4, "account"),
    "f.mins_since_reset": F("since", ("PASSWORD_RESET",), "customer"),
    "f.mins_since_sim_swap": F("since", ("SIM_SWAP",), "customer"),
    "f.new_device": F("last", ("DEVICE_CHANGE",), "customer", field=lambda e: e.get("new_device_id")),
    "f.out_cnt_60m": F("count", OUT4, "account", 60),
    "f.out_new_sum_90m": F("sum", ("TRANSFER",), "account", 90, filt=_first_seen_missing),
    "f.out_sum_30m_inc": F("sum", OUT4, "account", 30, True),
    "f.payers_60m": F("distinct", ("TRANSFER",), "payee", 60, field=lambda e: e.get("account_id")),
    "f.senders_15m": F("distinct", ("TRANSFER",), "payee", 15, True, field=lambda e: e.get("account_id")),
    "f.senders_to_cp_60m": F("distinct", ("TRANSFER",), "payee", 60, True, field=lambda e: e.get("account_id")),
    "f.small_card_10m": F("count", ("CARD_TXN",), "card", 10, filt=_small),
    "f.tr_max_60m": F("max", ("TRANSFER",), "account", 60),
}
for _n in (20, 30, 45, 60):
    FEATURES[f"f.failed_logins_{_n}m"] = F("count", ("LOGIN",), "customer", _n, filt=_failed)
for _n in (10, 15, 20, 25, 30):
    FEATURES[f"f.out_count_{_n}m"] = F("count", OUT4, "account", _n)
for _n in (15, 30, 60, 90):
    FEATURES[f"f.out_sum_{_n}m"] = F("sum", OUT4, "account", _n)

BUILTINS = (
    "account.balance",
    "txn.hour",
    "txn.geo_is_home",
    "txn.amount_pct_of_monthly_avg",
    "counterparty.is_new",
    "counterparty.first_seen_days",
    "counterparty.confirmed_fraud",
    "counterparty.mins_since_beneficiary_add",
)

KEYWORDS = set(FEATURES) | set(BUILTINS)


def is_keyword(name):
    """True for every built-in fact and feature (these are echoed in `facts`)."""
    return name in KEYWORDS


def _type_tag(v):
    if isinstance(v, bool):
        return "bool"
    if isinstance(v, (int, float)):
        return "num"
    return type(v).__name__


def compute_feature(name, cur, t, history):
    spec = FEATURES[name]
    keyf = KEY_GETTERS[spec["key"]]
    kv = keyf(cur)
    if kv is None:
        return None
    types, filt, window = spec["types"], spec["filt"], spec["window"]

    def qualifies(e):
        if e.get("type") not in types:
            return False
        k = keyf(e)
        if k is None or _type_tag(k) != _type_tag(kv) or k != kv:
            return False
        return filt is None or filt(e)

    kind = spec["kind"]
    if kind in ("since", "last"):
        for h in reversed(history):
            if qualifies(h["e"]):
                if kind == "since":
                    return (t - h["t"]) // 60
                v = spec["field"](h["e"])
                return v
        return None

    lo = t - window * 60
    events = [h["e"] for h in history if lo <= h["t"] <= t and qualifies(h["e"])]
    if spec["incl"] and qualifies(cur):
        events.append(cur)

    if kind == "count":
        return len(events)
    if kind == "distinct":
        vals = set()
        for e in events:
            v = spec["field"](e)
            if v is not None:
                vals.add((_type_tag(v), v if not isinstance(v, (dict, list)) else repr(v)))
        return len(vals)
    if kind == "sum":
        return sum(a for a in (_amount(e) for e in events) if a is not None)
    if kind == "max":
        amounts = [a for a in (_amount(e) for e in events) if a is not None]
        return max(amounts) if amounts else None
    raise ValueError(kind)


def compute_builtin(name, cur, t, history, ctx):
    """ctx carries session state: available balance, confirmed fraud payees."""
    typ = cur.get("type")
    out = typ in MONEY_OUT
    is_transfer = typ == "TRANSFER"
    if name == "account.balance":
        return ctx["balance"] if out else None
    if name == "txn.hour":
        return dhaka_hour(cur["ts"]) if out else None
    if name == "txn.geo_is_home":
        if not out or cur.get("geo") is None:
            return None
        home = (cur.get("customer") or {}).get("home_geo")
        return cur.get("geo") == home
    if name == "txn.amount_pct_of_monthly_avg":
        if not out:
            return None
        avg = (cur.get("customer") or {}).get("avg_monthly_out")
        amt = _amount(cur)
        if amt is None or not _is_int(avg):
            return None
        return (amt * 100) // max(1, avg)
    if not is_transfer:
        return None
    cp = cur.get("counterparty") or {}
    if name == "counterparty.is_new":
        return cp.get("first_seen") is None
    if name == "counterparty.first_seen_days":
        fs = cp.get("first_seen")
        if fs is None:
            return None
        return (dhaka_date(cur["ts"]) - date.fromisoformat(fs)).days
    if name == "counterparty.confirmed_fraud":
        return cp.get("account_id") in ctx["confirmed_fraud"]
    if name == "counterparty.mins_since_beneficiary_add":
        payee = cp.get("account_id")
        cid = _customer_id(cur)
        if payee is None or cid is None:
            return None
        for h in reversed(history):
            e = h["e"]
            if e.get("type") != "BENEFICIARY_ADD" or _customer_id(e) != cid:
                continue
            b = e.get("beneficiary")
            if isinstance(b, dict) and b.get("account_id") == payee:
                return (t - h["t"]) // 60
        return None
    return None


class FactResolver:
    """Resolves fact keywords for one event, memoised."""

    def __init__(self, cur, t, history, ctx):
        self.cur, self.t, self.history, self.ctx = cur, t, history, ctx
        self.cache = {}

    def get(self, name):
        if name in self.cache:
            return self.cache[name]
        v = self._resolve(name)
        self.cache[name] = v
        return v

    def _resolve(self, name):
        if not isinstance(name, str):
            return None
        if name.startswith("event."):
            node = self.cur
            for part in name[6:].split("."):
                if not isinstance(node, dict) or part not in node:
                    return None
                node = node[part]
            return node
        if name in FEATURES:
            return compute_feature(name, self.cur, self.t, self.history)
        if name in BUILTINS:
            return compute_builtin(name, self.cur, self.t, self.history, self.ctx)
        return None
