"""Hand-written parser for the desk's rule English (Rule Language section 1.7).

parse_rule(text) returns {"when", "then", "stop"} or None when any part of the
text is not understood with confidence. None means: ask a model instead.
"""
import re

OUT4 = frozenset({"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"})


class ParseFail(Exception):
    pass


# --------------------------------------------------------------------------
# Feature metadata used for matching phrases to keywords
# kind, types, key, window, incl, filter, distinct-field
def M(kind, types, key, window=None, incl=False, filt=None, field=None):
    return {"kind": kind, "types": frozenset(types), "key": key, "window": window,
            "incl": incl, "filt": filt, "field": field}


META = {
    "f.agents_90m": M("distinct", ["MFS_CASHOUT"], "account", 90, True, field="agent"),
    "f.bills_20m": M("count", ["BILL_PAY"], "account", 20),
    "f.card_30m": M("count", ["CARD_TXN"], "card", 30),
    "f.card_cnt_5m": M("count", ["CARD_TXN"], "card", 5),
    "f.card_count_10m": M("count", ["CARD_TXN"], "card", 10),
    "f.card_max_120m": M("max", ["CARD_TXN"], "card", 120, True),
    "f.card_max_30m": M("max", ["CARD_TXN"], "card", 30),
    "f.card_txn_15m": M("count", ["CARD_TXN"], "card", 15),
    "f.cash_count_60m": M("count", ["MFS_CASHOUT"], "customer", 60),
    "f.cash_max_45m": M("max", ["MFS_CASHOUT"], "account", 45),
    "f.cashouts_10m": M("count", ["MFS_CASHOUT"], "account", 10),
    "f.cp_senders_30m": M("distinct", ["TRANSFER"], "payee", 30, True, field="account"),
    "f.cust_amt_60m": M("sum", ["TRANSFER", "LOGIN"], "customer", 60),
    "f.dev_big_60m": M("count", ["TRANSFER", "MFS_CASHOUT"], "device", 60, filt="big"),
    "f.dev_fail_30m": M("count", ["LOGIN"], "device", 30, filt="failed"),
    "f.dev_people_60m": M("distinct", ["LOGIN", "TRANSFER"], "device", 60, field="customer"),
    "f.devices_60m": M("distinct", ["LOGIN"], "customer", 60, field="device"),
    "f.failed_25m": M("count", ["LOGIN"], "customer", 25, filt="failed"),
    "f.out_cnt_60m": M("count", OUT4, "account", 60),
    "f.out_new_sum_90m": M("sum", ["TRANSFER"], "account", 90, filt="newpayee"),
    "f.out_sum_30m_inc": M("sum", OUT4, "account", 30, True),
    "f.payers_60m": M("distinct", ["TRANSFER"], "payee", 60, field="account"),
    "f.senders_15m": M("distinct", ["TRANSFER"], "payee", 15, True, field="account"),
    "f.senders_to_cp_60m": M("distinct", ["TRANSFER"], "payee", 60, True, field="account"),
    "f.small_card_10m": M("count", ["CARD_TXN"], "card", 10, filt="small"),
    "f.tr_max_60m": M("max", ["TRANSFER"], "account", 60),
}
for _n in (20, 30, 45, 60):
    META[f"f.failed_logins_{_n}m"] = M("count", ["LOGIN"], "customer", _n, filt="failed")
for _n in (10, 15, 20, 25, 30):
    META[f"f.out_count_{_n}m"] = M("count", OUT4, "account", _n)
for _n in (15, 30, 60, 90):
    META[f"f.out_sum_{_n}m"] = M("sum", OUT4, "account", _n)

# --------------------------------------------------------------------------
# vocabulary
DECISION_RE = re.compile(
    r"(?:\b(?:the|this)\s+(?:payment|transfer|event|transaction|cash-out|card\s+payment|bill\s+payment|one)\s+)?"
    r"\b(?:(?:is|gets|should|must|will|to|we)\s+)?(?:be\s+)?(?<!these\s)(?<!things\s)(?<!all\s)"
    r"(approve[sd]?|approving|hold(?:s|ing)?|held|decline[sd]?|declining)\b(?!\s*[:])"
    r"(?:\s+(?:it|this(?:\s+one|\s+payment|\s+transfer|\s+event|\s+transaction)?|"
    r"the\s+(?:payment|transfer|event|transaction|cash-out|card\s+payment|bill\s+payment)))?"
    r"(?:\s+for\s+(?:the\s+)?analysts?(?:\s+to\s+(?:review|look\s+at))?)?", re.I)
REASON_RE = re.compile(
    r"\b(?:(?:as|for|with\s+the\s+reason|reason(?:\s+is)?|because\s+of|citing)\s+)?(?:an?\s+)?"
    r"(account\s+takeover|mule\s+activity|social\s+engineering\s+scam|card\s+testing|dormant\s+reactivation)\b"
    r"|\b(?:with\s+|giving\s+|and\s+)?no\s+fraud\s+reason\b", re.I)
FREEZE_RE = re.compile(r"\bfreez(?:e|es|ing)\s+(?:the|this|their|its|the\s+customer's)\s+account\b"
                       r"|\bthe\s+account\s+(?:is|gets|should\s+be)\s+frozen\b", re.I)
STOP_RE = re.compile(r"\b(?:don'?t|do\s+not|never)\s+check\s+any\s+(?:further|more|other|later)\s+rules?\b"
                     r"|\bcheck\s+no\s+(?:further|more|other)\s+rules\b"
                     r"|\bno\s+further\s+rules\s+(?:are|get|should\s+be)\s+checked\b"
                     r"|\bwithout\s+checking\s+any\s+(?:further|more|other)\s+rules\b", re.I)
CONT_RE = re.compile(r"\b(?:keep(?:s|ing)?|continue[sd]?|go\s+on|carry\s+on)\s+checking\s+the\s+rest(?:\s+of\s+the\s+rules)?\b", re.I)
GLUE_RE = re.compile(r"\bonce\s+(?:that|this|it|the\s+rule)\s+matches\b|\bif\s+(?:that|this|it)\s+matches\b", re.I)
REASONS = {"account takeover": "ACCOUNT_TAKEOVER", "mule activity": "MULE_ACTIVITY",
           "social engineering scam": "SOCIAL_ENGINEERING_SCAM", "card testing": "CARD_TESTING",
           "dormant reactivation": "DORMANT_REACTIVATION"}

EVENT_NOUNS = [
    (r"outgoing\s+payments?", "OUT"),
    (r"(?:mfs\s+)?cash[- ]?outs?", "MFS_CASHOUT"),
    (r"card\s+(?:payments?|transactions?|txns?)", "CARD_TXN"),
    (r"bill\s+payments?|bills?\s+paid|bills?", "BILL_PAY"),
    (r"(?:fund\s+|money\s+)?transfers?", "TRANSFER"),
    (r"log[- ]?ins?|logged\s+in|log\s+in|sign[- ]?ins?|signed\s+in", "LOGIN"),
]
EVENT_NOUN_RE = "(?:" + "|".join(p for p, _ in EVENT_NOUNS) + ")"

TYPE_WORDS = {
    "transfer": "TRANSFER", "mfs cash-out": "MFS_CASHOUT", "mfs cashout": "MFS_CASHOUT", "cash-out": "MFS_CASHOUT",
    "card payment": "CARD_TXN", "bill payment": "BILL_PAY", "login": "LOGIN", "device change": "DEVICE_CHANGE",
    "sim swap": "SIM_SWAP", "password reset": "PASSWORD_RESET", "beneficiary add": "BENEFICIARY_ADD",
    "salary credit": "SALARY_CREDIT", "incoming remittance": "REMITTANCE_IN", "remittance": "REMITTANCE_IN",
    "analyst verdict": "ANALYST_VERDICT",
}
SEGMENTS = {"student": "STUDENT", "students": "STUDENT", "salaried": "SALARIED", "business": "BUSINESS",
            "elderly": "ELDERLY", "expat family": "EXPAT_FAMILY", "expat families": "EXPAT_FAMILY",
            "expat-family": "EXPAT_FAMILY", "general": "GENERAL"}
ENUM_LITERALS = {"STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL", "NPSB", "BEFTN",
                 "RTGS", "INTERNAL", "ONLINE", "POS", "FRAUD", "LEGIT", "18-25", "26-35", "36-45", "46-59", "60+",
                 "TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY", "LOGIN", "DEVICE_CHANGE", "SIM_SWAP",
                 "PASSWORD_RESET", "BENEFICIARY_ADD", "SALARY_CREDIT", "REMITTANCE_IN", "ANALYST_VERDICT"}

PLAIN_ENUM = [
    (r"expat\s+famil(?:y|ies)", "EXPAT_FAMILY"), (r"students?", "STUDENT"), (r"salaried", "SALARIED"),
    (r"business", "BUSINESS"), (r"elderly", "ELDERLY"), (r"general", "GENERAL"),
    (r"npsb", "NPSB"), (r"beftn", "BEFTN"), (r"rtgs", "RTGS"), (r"internal", "INTERNAL"),
    (r"online", "ONLINE"), (r"point\s+of\s+sale|pos", "POS"), (r"fraud", "FRAUD"), (r"legit(?:imate)?", "LEGIT"),
    (r"mfs\s+cash-?outs?|cash-?outs?", "MFS_CASHOUT"), (r"card\s+payments?", "CARD_TXN"), (r"bill\s+payments?", "BILL_PAY"),
    (r"transfers?", "TRANSFER"), (r"logins?", "LOGIN"), (r"device\s+changes?", "DEVICE_CHANGE"), (r"sim\s+swaps?", "SIM_SWAP"),
    (r"password\s+resets?", "PASSWORD_RESET"), (r"beneficiary\s+adds?", "BENEFICIARY_ADD"),
    (r"salary\s+credits?", "SALARY_CREDIT"), (r"incoming\s+remittances?", "REMITTANCE_IN"),
    (r"analyst\s+verdicts?", "ANALYST_VERDICT"),
]
PLAIN_ENUM_RE = r"(?i:(?:an?\s+)?(?:" + "|".join(p for p, _ in PLAIN_ENUM) + r")\b)"


def plain_enum(text):
    t = re.sub(r"^(?:an?|the)\s+", "", text.strip().lower())
    for pat, val in PLAIN_ENUM:
        if re.fullmatch(pat, t):
            return val
    return None


UNIT = r"(?:\s+(?:taka|tk|minutes?|mins?|ago|times?|days?|hours?|percent|%|payments?|transfers?|logins?|cash-outs?))"


class Ctx:
    def __init__(self):
        self.slots = []

    def slot(self, kind, value, text=""):
        self.slots.append((kind, value, text))
        return f" ⟪{len(self.slots) - 1}⟫ "

    def get(self, tok):
        m = re.fullmatch(r"⟪(\d+)⟫", tok)
        return self.slots[int(m.group(1))] if m else None


SLOT_RE = re.compile(r"⟪(\d+)⟫")


# --------------------------------------------------------------------------
def normalize(text):
    t = text.replace("“", '"').replace("”", '"').replace("’", "'").replace("‘", "'")
    t = t.replace("–", "-").replace("—", " - ")
    return re.sub(r"\s+", " ", t).strip()


GUESS = {"on": False}


def parse_rule(text, guess=False):
    """guess=True: a fact phrase matching no keyword becomes an undefined (missing) fact
    instead of failing the whole rule. Use it only when no model can be asked."""
    GUESS["on"] = guess
    try:
        return _parse_rule(text)
    except ParseFail:
        return None
    except Exception:  # noqa: BLE001 - a parser bug must never break the service
        return None
    finally:
        GUESS["on"] = False


def _slug(text):
    words = re.findall(r"[a-z]+", SLOT_RE.sub(" ", text.lower()))
    stop = {"the", "a", "an", "of", "is", "this", "that", "customer", "customer's", "s", "it", "its", "their"}
    return "_".join(w for w in words if w not in stop)[:40] or "unknown"


def _parse_rule(text):
    ctx = Ctx()
    t = normalize(text)
    # quoted strings first, so nothing inside them is read as English
    t = re.sub(r'"([^"]*)"', lambda m: ctx.slot("QSTR", m.group(1)), t)

    decisions = DECISION_RE.findall(t)
    if len(decisions) != 1:
        raise ParseFail("decision")
    word = decisions[0].lower()
    decision = "APPROVE" if word.startswith("approv") else "DECLINE" if word.startswith("declin") else "HOLD"
    reasons = REASON_RE.findall(t)
    reason_m = REASON_RE.search(t)
    if reason_m is None:
        raise ParseFail("reason")
    reason = "NONE" if reason_m.group(1) is None else REASONS[re.sub(r"\s+", " ", reason_m.group(1).lower())]
    if len(reasons) != 1:
        raise ParseFail("reason count")
    freeze = bool(FREEZE_RE.search(t))
    stop_yes, stop_no = bool(STOP_RE.search(t)), bool(CONT_RE.search(t))
    if stop_yes == stop_no:
        raise ParseFail("stop")

    residual = t
    for rx in (DECISION_RE, REASON_RE, FREEZE_RE, STOP_RE, CONT_RE, GLUE_RE):
        residual = rx.sub(" | ", residual)
    pieces = [p for p in re.split(r"\|", residual)]
    cond_text = max(pieces, key=lambda p: len(re.findall(r"\w+|⟪\d+⟫", p)))
    cond_text = clean_condition(cond_text)
    # everything else must be glue words
    glue = {"and", "then", "it", "for", "the", "analyst", "analysts", "so", "also", "too", "but", "once",
            "that", "matches", "when", "if", "this", "rule", "in", "which", "case", "is", "be", "should", "must",
            "will", "to", "we", "one", "it's", "we'll", "please", "account", "with", "as"}
    longest = max(pieces, key=lambda p: len(re.findall(r"\w+|⟪\d+⟫", p)))
    for p in pieces:
        if p is longest:
            continue
        words = re.findall(r"[a-z0-9']+|⟪\d+⟫", p.lower())
        if any(w not in glue for w in words):
            raise ParseFail(f"leftover text: {p!r}")
    when = parse_condition(cond_text, ctx)
    return {"when": when,
            "then": {"decision": decision, "reason": reason, "freeze": freeze and decision == "DECLINE"},
            "stop": stop_yes}


def clean_condition(s):
    s = s.strip(" ,.;:")
    s = re.sub(r"^(?:and\s+|,\s*)*(?:only\s+)?(?:if|when|whenever|in\s+case)\b\s*", "", s, flags=re.I)
    s = re.sub(r"[\s,;.:]*\bthen\b[\s,;.:]*$", "", s, flags=re.I)
    s = re.sub(r"\s*,?\s*\band\s*$", "", s, flags=re.I)
    return s.strip(" ,.;:")


# --------------------------------------------------------------------------
# condition structure
def premask(s, ctx):
    # parenthesised asides (often the four kinds of outgoing payment)
    s = re.sub(r"\(([^()]*)\)", lambda m: ctx.slot("PAR", m.group(1), m.group(1)), s)
    s = re.sub(r",?\s*which\s+is\s+(?:always|never)\s+(?:true|false)", "", s, flags=re.I)
    s = re.sub(r"\b(?:on\s+top\s+of\s+(?:both\s+of\s+)?(?:those|that|these|this|them)|in\s+addition|as\s+well\s+as\s+that)\b\s*,?",
               " ", s, flags=re.I)
    s = re.sub(r"\bboth\s+ends\s+of\s+the\s+window\s+included\b", " ", s, flags=re.I)
    s = re.sub(r",?\s*\b(?:not\s+counting|excluding|leaving\s+out|without)\s+this\s+(?:one|event|transfer|payment|cash-out|card\s+payment|bill\s+payment|login)(?:\s+itself)?\b,?",
               " excluding_this_one ", s, flags=re.I)
    s = re.sub(r",?\s*\b(?:counting|including)\s+this\s+(?:transfer|payment|cash-out|card\s+payment|bill\s+payment|login|one|event)(?:\s+too|\s+as\s+well|\s+itself)?(?:\s+if\s+it\s+qualifies)?\b,?"
               r"|,?\s*\bthis\s+(?:one|event|transfer|payment|cash-out|card\s+payment|bill\s+payment)\s+(?:also\s+)?(?:included|counts|counting|too)(?:\s+if\s+it\s+qualifies)?\b,?",
               " including_this_one ", s, flags=re.I)
    s = re.sub(r",\s*((?:in|during|over)\s+the\s+\d+\s+minutes\s+before\s+this\s+(?:one|event|transfer|payment))\s*,", r" \1 ", s, flags=re.I)
    s = re.sub(r"\bcontains?\s+any\s+of\s+an\s+empty\s+list(?:\s+of\s+\w+)?(?:,?\s*ignoring\s+case)?",
               lambda m: ctx.slot("OP", ("contains_any", [])), s, flags=re.I)
    s = re.sub(r",?\s*\b(?:including|counting|along\s+with|together\s+with|plus)\s+(?:this\s+one|this\s+event|the\s+current\s+(?:one|event))(?:\s+too|\s+as\s+well)?\b,?"
               r"|,?\s*\b(?:with\s+)?(?:this\s+one|the\s+current\s+event|this\s+event)\s+(?:also\s+)?(?:counts|counting|included)(?:\s+too)?\b,?",
               " including_this_one ", s, flags=re.I)
    s = re.sub(r"\bcity\s+or\s+district\b", "city_or_district", s, flags=re.I)
    s = re.sub(r"\b(?:is\s+)?missing\s+or\s+null\b", lambda m: ctx.slot("MISSING", None), s, flags=re.I)
    # value lists
    item = rf"(?:\s*⟪\d+⟫\s*|\s*\d+-\d+\s*|\s*60\+\s*|\s*-?\d+\b\s*|\s*(?:true|false|null)\b\s*|\s*{PLAIN_ENUM_RE}\s*|\s*[A-Z][A-Z0-9_+\-]*\b\s*)"
    lst = rf"{item}(?:(?:,|,?\s*or|,?\s*and){item})*"

    def mk_list(op):
        def f(m):
            vals = []
            body = m.group(1)
            for raw in re.findall(rf"⟪\d+⟫|60\+|\d+-\d+|-?\d+|\btrue\b|\bfalse\b|\bnull\b|{PLAIN_ENUM_RE}|[A-Z][A-Z0-9_+\-]*", body):
                pe = plain_enum(raw) if not re.fullmatch(r"[A-Z][A-Z0-9_+\-]*", raw.strip()) else None
                vals.append(pe if pe else raw.strip())
            return ctx.slot("LIST", (op, vals))
        return f
    s = re.sub(rf"\b(?i:contains?\s+any\s+of\s+these,?\s+ignoring\s+case)\s*:\s*({lst})", mk_list("contains_any"), s)
    s = re.sub(rf"\b(?i:is\s+none\s+of)(?:\s+these)?\s*:?\s*({lst})", mk_list("not_in"), s)
    s = re.sub(rf"\b(?i:is\s+one\s+of)(?:\s+these)?\s*:?\s*({lst})", mk_list("in"), s)
    # empty lists / groups
    s = re.sub(r"\b(?:all|every\s+one)\s+of\s+an\s+empty\s+list\s+of\s+conditions(?:\s+(?:are|is)\s+met)?",
               lambda m: ctx.slot("EMPTYALL", None), s, flags=re.I)
    s = re.sub(r"\bany\s+(?:one\s+)?of\s+an\s+empty\s+list\s+of\s+conditions(?:\s+(?:is|are)\s+met)?",
               lambda m: ctx.slot("EMPTYANY", None), s, flags=re.I)
    s = re.sub(r"\b(?:is\s+)?one\s+of\s+an\s+empty\s+list(?:\s+of\s+values)?", lambda m: ctx.slot("OP", ("in", [])), s, flags=re.I)
    s = re.sub(r"\b(?:is\s+)?none\s+of\s+an\s+empty\s+list(?:\s+of\s+values)?", lambda m: ctx.slot("OP", ("not_in", [])), s, flags=re.I)
    # "N or more" style comparators
    def cmp_sub(m):
        n = int(m.group(1))
        units = m.group(2) or ""
        word = m.group(3).lower()
        op = "gte" if word in ("more", "greater", "higher", "above") else "lte"
        return ctx.slot("CMP", (op, n)) + units + " "
    s = re.sub(rf"(?<![\w.])(-?\d+)({UNIT}*)\s+or\s+(more|less|fewer|greater|lower|higher)\b", cmp_sub, s, flags=re.I)
    # lists of event kinds: "transfers or MFS cash-outs", "logins or transfers"
    s = re.sub(rf"\b({EVENT_NOUN_RE})((?:\s*,\s*|\s*,?\s*(?:or|and)\s+)(?:(?:made|sent|did|had|used|a|an)\s+){{0,2}}(?:{EVENT_NOUN_RE}))+",
               lambda m: ctx.slot("EVL", m.group(0), m.group(0)), s, flags=re.I)
    # group intros
    s = re.sub(r"\bit\s+is\s+not\s+the\s+case\s+that\b", " ⟪NOT⟫ ", s, flags=re.I)
    s = re.sub(r"\b(?:all|each)(?:\s+\w+)?\s+of\s+(?:these|the\s+following)(?:\s+(?:things|conditions))?"
               r"(?:\s+(?:hold|are\s+true|apply|come\s+together|are\s+met))?\s*:", " ⟪ALL⟫ ", s, flags=re.I)
    s = re.sub(r"\b(?:these\s+)?(?:two|three|four|five|six|\d+)\s+things(?:\s+(?:come\s+together|are\s+true|hold|all\s+hold|happen))?\s*:",
               " ⟪ALL⟫ ", s, flags=re.I)
    s = re.sub(r"\bboth\s+of\s+(?:these|the\s+following)(?:\s+(?:things|conditions))?"
               r"(?:\s+(?:hold|are\s+true|apply|are\s+met))?\s*:", " \u27eaALL\u27eb ", s, flags=re.I)
    s = re.sub(r"\b(?:either|at\s+least\s+one)\s+of\s+(?:these|the\s+following)(?:\s+(?:things|conditions))?"
               r"(?:\s+(?:holds?|is\s+true|applies|is\s+met))?\s*:", " \u27eaANY\u27eb ", s, flags=re.I)
    s = re.sub(r"\bany\s+(?:one\s+)?of\s+(?:these|the\s+following)(?:\s+(?:things|conditions))?"
               r"(?:\s+(?:holds?|is\s+true|applies|is\s+met))?\s*:", " ⟪ANY⟫ ", s, flags=re.I)
    return s


TOKEN_RE = re.compile(r"⟪(?:\d+|NOT|ALL|ANY)⟫|[^\s,;:]+|[,;:]")


def parse_condition(text, ctx):
    s = premask(text, ctx)
    toks = TOKEN_RE.findall(s)
    p = _P(toks, ctx)
    node = p.seq(group=None)
    if p.i != len(toks):
        raise ParseFail(f"trailing tokens {toks[p.i:]}")
    return node


class _P:
    SEP = {",", "and", "or", ";"}

    def __init__(self, toks, ctx):
        self.t, self.i, self.ctx = toks, 0, ctx

    def peek(self, k=0):
        j = self.i + k
        return self.t[j].lower() if j < len(self.t) else None

    def seq(self, group):
        """Items joined by commas / and / or. group: 'all', 'any' or None (decide from connectors)."""
        items = [self.item()]
        conns = set()
        while self.peek() in (",", ";", "and", "or"):
            j = self.i
            c = set()
            while self.peek() in (",", ";", "and", "or"):
                if self.peek() in ("and", "or"):
                    c.add(self.peek())
                self.i += 1
            if self.peek() is None:
                self.i = j
                break
            conns |= c
            items.append(self.item())
        if len(items) == 1:
            return items[0]
        if group is None:
            if conns == {"and"}:
                group = "all"
            elif conns == {"or"}:
                group = "any"
            else:
                raise ParseFail(f"ambiguous connectors {conns}")
        elif group == "all" and "or" in conns:
            raise ParseFail("or inside all-list")
        elif group == "any" and "and" in conns:
            raise ParseFail("and inside any-list")
        return {group: items}

    def item(self):
        tok = self.peek()
        if tok is None:
            raise ParseFail("unexpected end")
        if tok == "both":
            self.i += 1
            a = self.item()
            if self.peek() == "," and self.peek(1) == "and":
                self.i += 1
            if self.peek() != "and":
                raise ParseFail("both without and")
            self.i += 1
            b = self.item()
            return {"all": [a, b]}
        if tok == "either":
            self.i += 1
            a = self.item()
            if self.peek() == "," and self.peek(1) == "or":
                self.i += 1
            if self.peek() != "or":
                raise ParseFail("either without or")
            self.i += 1
            b = self.item()
            return {"any": [a, b]}
        if tok == "⟪not⟫":
            self.i += 1
            return {"not": self.item()}
        if tok in ("⟪all⟫", "⟪any⟫"):
            self.i += 1
            return self.seq("all" if tok == "⟪all⟫" else "any")
        slot = self.ctx.get(self.t[self.i])
        if slot and slot[0] in ("EMPTYALL", "EMPTYANY") and self.peek(1) in (None, ",", "and", "or", ";"):
            self.i += 1
            return {"all": []} if slot[0] == "EMPTYALL" else {"any": []}
        words = []
        while self.peek() is not None and self.peek() not in self.SEP:
            words.append(self.t[self.i])
            self.i += 1
        if not words:
            raise ParseFail("empty leaf")
        return parse_leaf(words, self.ctx)


# --------------------------------------------------------------------------
# leaves
def _num_word(v):
    return re.fullmatch(r"-?\d+", v) is not None


def expand(words, ctx):
    """Leaf text with PAR and EVL slots expanded (for keyword spotting)."""
    out = []
    for w in words:
        s = ctx.get(w)
        if s and s[0] in ("PAR", "EVL"):
            out.append(s[2])
        else:
            out.append(w)
    return " ".join(out)


def types_in(text):
    low = text.lower()
    found = set()
    if re.search(r"outgoing\s+payments?", low):
        found |= OUT4
        low = re.sub(r"outgoing\s+payments?", " ", low)
    for pat, typ in EVENT_NOUNS[1:]:
        if re.search(rf"\b(?:{pat})\b", low):
            if typ == "BILL_PAY" and not re.search(r"bill\s+pay|bills?\b", low):
                continue
            found.add(typ)
    # "outgoing payment" lists spelled out also name card/bill payments: fine, they are OUT4 already
    if re.search(r"\b(?:log(?:ged)?[- ]?in|login|sign(?:ed)?[- ]?in|failed\s+to\s+log)", low):
        found.add("LOGIN")
    return found


def leaf_value(words, ctx):
    """Parse a value from tokens. Returns (ok, value)."""
    if not words:
        return False, None
    j = 0
    low = [w.lower() for w in words]
    forced = None
    if low[:2] == ["the", "number"]:
        forced, j = "num", 2
    elif low[:2] == ["the", "string"]:
        forced, j = "str", 2
    rest = words[j:]
    if len(rest) == 1:
        w = rest[0]
        s = ctx.get(w)
        if s and s[0] == "QSTR":
            return True, s[1]
        lw = w.lower().rstrip(".")
        if _num_word(lw):
            return True, int(lw)
        if lw in ("true", "false"):
            return True, lw == "true"
        if lw == "null":
            return True, None
        if w in ENUM_LITERALS:
            return True, w
    rest_txt = " ".join(r.lower() for r in rest).strip(" .")
    pe = plain_enum(rest_txt)
    if pe is not None and forced is None:
        return True, pe
    rest_txt = re.sub(r"\s+(?:taka|tk|minutes|days)$", "", rest_txt)
    if _num_word(rest_txt):
        return True, int(rest_txt)
    return False, None


def list_values(vals, ctx):
    out = []
    for v in vals:
        s = ctx.get(v)
        if s and s[0] == "QSTR":
            out.append(s[1])
        elif _num_word(v):
            out.append(int(v))
        elif v in ("true", "false"):
            out.append(v == "true")
        elif v == "null":
            out.append(None)
        else:
            out.append(v)
    return out


VERB_EQ = r"(?:is\s+exactly|is\s+equal\s+to|equals|is|was|are)"
VERB_NEQ = r"(?:is\s+not\s+equal\s+to|is\s+something\s+other\s+than|does\s+not\s+equal|isn't\s+equal\s+to)"
THAN = [
    (r"\bno\s+more\s+than\s+(-?\d+)", "lte"), (r"\bno\s+fewer\s+than\s+(-?\d+)", "gte"),
    (r"\bno\s+less\s+than\s+(-?\d+)", "gte"), (r"\bat\s+least\s+(-?\d+)", "gte"), (r"\bat\s+most\s+(-?\d+)", "lte"),
    (r"\b(?:more|greater|higher|larger|bigger)\s+than\s+(-?\d+)", "gt"),
    (r"\b(?:less|fewer|lower|smaller)\s+than\s+(-?\d+)", "lt"),
]
FILTER_LEAD = r"(?:of|worth|each\s+of|each|amounting\s+to|with\s+an?\s+amount\s+of|with\s+amounts?\s+of|whose\s+amount\s+(?:is|was))"


def parse_leaf(words, ctx):
    text = " ".join(words)
    low_full = expand(words, ctx).lower()

    # ---- operator & value ----
    op, value, filt_cmp = None, None, None
    # strings for comparator search: slots as tokens
    comps = []  # (start_index_in_text, op, n, is_filter)
    for m in SLOT_RE.finditer(text):
        s = ctx.slots[int(m.group(1))]
        if s[0] == "CMP":
            before = text[:m.start()]
            is_filter = bool(re.search(rf"\b{FILTER_LEAD}\s*$", before, re.I))
            comps.append((m.start(), s[1][0], s[1][1], is_filter))
    for rx, cop in THAN:
        for m in re.finditer(rx, text, re.I):
            before = text[:m.start()]
            is_filter = bool(re.search(rf"\b{FILTER_LEAD}\s*$", before, re.I))
            comps.append((m.start(), cop, int(m.group(1)), is_filter))
    # "no more than" also matches "more than": drop overlaps
    comps.sort()
    dedup = []
    for c in comps:
        if dedup and c[0] - dedup[-1][0] <= 3 and c[2] == dedup[-1][2]:
            continue
        dedup.append(c)
    comps = dedup
    filters = [c for c in comps if c[3]]
    mains = [c for c in comps if not c[3]]
    if len(filters) > 1:
        raise ParseFail("several filters")
    if filters:
        filt_cmp = filters[0]
    if len(mains) > 1:
        raise ParseFail("several comparators")

    list_slot = None
    for w in words:
        s = ctx.get(w)
        if s and s[0] in ("LIST", "OP"):
            list_slot = s
        if s and s[0] == "MISSING":
            op, value = "is_missing", None

    if mains:
        op, value = mains[0][1], mains[0][2]
    elif list_slot is not None:
        if list_slot[0] == "OP":
            op, value = list_slot[1]
        else:
            op, value = list_slot[1][0], list_values(list_slot[1][1], ctx)

    # age band special: "aged 60 or more"
    m_age = re.search(r"\baged\s+(\d+-\d+|60\+)", text)
    if m_age:
        return {"fact": "event.customer.age_band", "op": "eq", "value": m_age.group(1)}
    if re.search(r"\baged\s+⟪\d+⟫", text) and op == "gte" and value == 60:
        return {"fact": "event.customer.age_band", "op": "eq", "value": "60+"}

    fact_words = words
    if op is None:
        # equality forms: "<fact> is not equal to <value>", "<fact> is <value>"
        joined = " ".join(words)
        m = re.match(rf"^(.*?)\s+{VERB_NEQ}\s+(.+)$", joined, re.I)
        if m:
            ok, v = leaf_value(m.group(2).split(), ctx)
            if not ok:
                raise ParseFail(f"neq value {m.group(2)!r}")
            op, value, fact_words = "neq", v, m.group(1).split()
        else:
            for m in re.finditer(rf"\s+{VERB_EQ}\s+", joined, re.I):
                ok, v = leaf_value(joined[m.end():].split(), ctx)
                if ok:
                    op, value, fact_words = "eq", v, joined[:m.start()].split()
                    break

    if op is None and words:
        last = ctx.get(words[-1])
        if last and last[0] == "QSTR" and len(words) > 1:
            op, value, fact_words = "eq", last[1], words[:-1]
    fact_words = [w for w in fact_words if not (ctx.get(w) and ctx.get(w)[0] in ("LIST", "OP", "MISSING"))]
    fact_text = expand(fact_words, ctx)
    fact = identify_fact(fact_text, low_full, op, value, filt_cmp, text)
    if isinstance(fact, dict):  # fully formed leaf (booleans spoken naturally, enums...)
        return fact
    if op is None:
        raise ParseFail(f"no operator in leaf {low_full!r}")
    leaf = {"fact": fact, "op": op, "value": value}
    if op == "is_missing":
        leaf["value"] = None
    return leaf


# --------------------------------------------------------------------------
EVENT_TYPES = {"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY", "LOGIN", "DEVICE_CHANGE", "SIM_SWAP",
               "PASSWORD_RESET", "BENEFICIARY_ADD", "SALARY_CREDIT", "REMITTANCE_IN", "ANALYST_VERDICT"}
SEGMENT_VALUES = {"STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"}


def _values(value):
    return value if isinstance(value, list) else [value]


def identify_fact(fact_text, full, op, value, filt_cmp, raw):
    low = fact_text.lower()
    subj = re.sub(r"\s+", " ", low).strip(" ,")
    if op in ("eq", "neq", "in", "not_in") and _values(value) and all(isinstance(v, str) for v in _values(value)):
        vals = set(_values(value))
        if subj in ("this", "it", "this event", "the event", "this one", "the event type", "this event's type") \
                and vals <= EVENT_TYPES:
            return "event.type"
        if subj in ("the customer", "they", "this customer", "the account holder", "the customer's segment",
                    "the segment") and vals <= SEGMENT_VALUES:
            return "event.customer.segment"
    full_l = full.lower()
    # "3 times the average": the rule language cannot compare two facts, so do not guess
    if re.search(r"\b(?:\d+\s+times|twice|double|triple|half)\s+(?:the|their|its|his|her|what|as\s+much)\b", full_l):
        raise ParseFail("compares the event with another fact")
    window_m = re.search(r"\b(?:in|during|over)\s+the\s+(?:last\s+|past\s+|previous\s+)?(\d+)\s+minutes?\b", full_l)
    window = int(window_m.group(1)) if window_m else None

    # ---- natural booleans and enums (the whole leaf) ----
    nat = natural_leaf(full_l, op, value, raw)
    if nat is not None:
        return nat

    if re.search(r"last\s+(?:active|activity|activ\w*|seen\s+active)|before\s+tonight|\binactive\b|\bdormant\b", full_l) \
            and not re.search(r"\bminutes?\b", full_l):
        return "event.customer.last_active_days"
    since = re.search(r"\bminutes?\s+(?:ago|since|have\s+passed|had\s+passed|passed|after)\b|\bsince\s+(?:the|their|its|this|that)\s+(?:customer'?s?\s+|account'?s?\s+)?(?:latest|last|most\s+recent|previous)\b", full_l)
    hist = window is not None or since or re.search(
        r"\b(?:latest|most\s+recent|last|previous|earlier)\b.*\b(?:memo|note|method|device|transfer|cash-?out|reset)", full_l)

    # ---- built-in facts that use time ----
    if re.search(r"beneficiar|added\s+(?:this|the|that)\s+payee|saved\s+(?:this|the|that)\s+payee", full_l):
        if since or "minute" in full_l:
            return "counterparty.mins_since_beneficiary_add"
    if re.search(r"first\s+paid|first\s+sent\s+money|first\s+payment\s+to", full_l) and re.search(r"\bdays?\b", full_l):
        return "counterparty.first_seen_days"

    if hist:
        return identify_feature(full_l, window, bool(since), filt_cmp)

    # ---- other built-ins ----
    if re.search(r"\bbalance\b|could\s+still\s+spend|available\s+to\s+spend|left\s+to\s+spend", full_l):
        return "account.balance"
    if re.search(r"\bpercent|percentage|%", full_l) and re.search(r"monthly|month", full_l):
        return "txn.amount_pct_of_monthly_avg"
    if re.search(r"\bhour\b|o'clock|clock", full_l):
        return "txn.hour"
    if re.search(r"average\s+monthly|monthly\s+average|avg_monthly|usually\s+sends\s+out\s+a\s+month", full_l):
        return "event.customer.avg_monthly_out"
    if re.search(r"\bnever\s+paid|new\s+payee|payee\s+is\s+new|paid\s+before", full_l):
        return "counterparty.is_new"
    if re.search(r"confirmed", full_l) and re.search(r"fraud", full_l):
        return "counterparty.confirmed_fraud"
    if re.search(r"city_or_district", full_l) and not re.search(r"usual|home|lives|normally|regular", full_l) \
            and re.search(r"where|made|happened|took\s+place|this\s+event|sent\s+from|came\s+from", full_l):
        return "event.geo"
    if re.search(r"usual\s+city|home\s+(?:city|district|area)|city_or_district|home_geo|lives", full_l):
        if re.search(r"whether|made\s+(?:in|from)|is\s+(?:in|at)|from\s+home|is\s+home", full_l) and isinstance(value, bool):
            return "txn.geo_is_home"
        return "event.customer.home_geo"
    return event_field(low, full_l)


def natural_leaf(full_l, op, value, raw):
    """Leaves said without an explicit comparison: booleans and enum values in plain words."""
    if op is not None:
        return None
    # payee never paid before
    if re.search(r"\bnever\s+(?:been\s+)?paid|\bhas\s+not\s+paid\b.*\bbefore|hasn't\s+paid\b.*\bbefore|never\s+sent\s+money", full_l):
        return {"fact": "counterparty.is_new", "op": "eq", "value": True}
    if re.search(r"\b(?:has|have|had)\s+(?:already\s+)?paid\b.*\bbefore\b|\balready\s+paid\b|paid\s+before", full_l):
        return {"fact": "counterparty.is_new", "op": "eq", "value": False}
    m = re.search(r"\bpayee\s+is\s+(not\s+)?(?:a\s+)?new(?:\s+one)?\s*$|\bpayee\s+is\s+(not\s+)?someone\s+new\s*$", full_l)
    if m:
        return {"fact": "counterparty.is_new", "op": "eq", "value": not (m.group(1) or m.group(2))}
    if re.search(r"confirmed", full_l) and re.search(r"fraud", full_l):
        neg = re.search(r"\bnot\b|n't\b|\bnever\b", full_l)
        return {"fact": "counterparty.confirmed_fraud", "op": "eq", "value": not neg}
    if re.search(r"usual\s+city|city_or_district|home\s+(?:city|district|area)", full_l) and \
            re.search(r"made|happened|sent|from|in|outside|away", full_l) and not re.search(r"⟪", raw):
        neg = re.search(r"\boutside\b|\baway\s+from\b|\bnot\b|n't\b|other\s+than|somewhere\s+else", full_l)
        return {"fact": "txn.geo_is_home", "op": "eq", "value": not neg}
    m = re.search(r"\b(?:sent|made|paid|going)\s+(?:by|over|through|via|on)\s+(?:the\s+)?(npsb|beftn|rtgs|internal)\b", full_l)
    if m:
        return {"fact": "event.rail", "op": "eq", "value": m.group(1).upper()}
    if re.search(r"\binternal\s+transfer\b", full_l):
        return {"fact": "event.rail", "op": "eq", "value": "INTERNAL"}
    m = re.search(r"\b(?:customer|they|account\s+holder)\s+(?:is|are)\s+(?:an?\s+)?(students?|salaried|business|elderly|expat\s+famil(?:y|ies)|general)\b", full_l) \
        or re.search(r"\b(students?|salaried|business|elderly|expat\s+famil(?:y|ies)|general)\s+customers?\b", full_l)
    if m:
        key = re.sub(r"\s+", " ", m.group(1))
        return {"fact": "event.customer.segment", "op": "eq", "value": SEGMENTS.get(key, SEGMENTS.get(key.rstrip("s")))}
    if re.search(r"\bonline\b", full_l) and re.search(r"card|payment|used|made|entry", full_l):
        return {"fact": "event.entry_mode", "op": "eq", "value": "ONLINE"}
    if re.search(r"point\s+of\s+sale|\bpos\b|in\s+person|at\s+a\s+(?:shop|store|terminal)", full_l):
        return {"fact": "event.entry_mode", "op": "eq", "value": "POS"}
    if re.search(r"\blogin\s+(?:worked|succeeded|was\s+successful)", full_l):
        return {"fact": "event.success", "op": "eq", "value": True}
    m = re.search(r"^(?:this(?:\s+event|\s+one)?|it|the\s+event)\s+is\s+an?\s+([a-z\- ]+?)\s*$|^it's\s+an?\s+([a-z\- ]+?)\s*$", full_l)
    if m:
        w = (m.group(1) or m.group(2)).strip()
        if w in TYPE_WORDS:
            return {"fact": "event.type", "op": "eq", "value": TYPE_WORDS[w]}
    m = re.search(r"\b(?:in\s+the\s+)?(18-25|26-35|36-45|46-59|60\+)\s+age\s+band\b", full_l)
    if m:
        return {"fact": "event.customer.age_band", "op": "eq", "value": m.group(1)}
    return None


def identify_feature(full_l, window, since, filt_cmp):
    types = types_in(full_l)
    failed = bool(re.search(r"\bfail|unsuccessful|wrong\s+password|could\s*n[o']t\s+log", full_l))
    success = bool(re.search(r"\bsuccessful(?:ly)?\b|\bsucceeded\b|\bworked\b", full_l)) and not failed

    if since:
        if re.search(r"\bsim\b", full_l):
            return "f.mins_since_sim_swap"
        if re.search(r"device\s+change|changed\s+(?:the\s+|their\s+)?device|moved\s+.*\bdevice|switched\s+.*device|new\s+device", full_l):
            return "f.mins_since_device_change"
        if re.search(r"password|reset", full_l):
            return "f.mins_since_reset"
        if types >= OUT4 or re.search(r"outgoing", full_l):
            return "f.mins_since_out"
        if "LOGIN" in types or re.search(r"log", full_l):
            return "f.mins_since_fail" if failed else "f.mins_since_login"
        raise ParseFail("since what?")

    # latest-value features
    if re.search(r"\bmemo\b|\bnote\b|free\s+text|the\s+customer\s+wrote", full_l):
        if "MFS_CASHOUT" in types:
            return "f.last_out_memo"
        return "f.last_memo"
    if re.search(r"\bmethod\b|reset\s+(?:by|with|using|through|via)", full_l) and re.search(r"reset", full_l):
        return "f.last_reset_method"
    if (re.search(r"new\s+device", full_l) and re.search(r"device\s+change|changed|moved|switch", full_l)) \
            or re.search(r"device\s+(?:that\s+)?(?:the\s+customer|they|the\s+account)\s+(?:moved|switched|changed)\s+(?:over\s+)?to", full_l):
        return "f.new_device"

    if re.search(r"\bdifferent\b|\bdistinct\b|\bunique\b|\bseparate\b", full_l):
        kind = "distinct"
    elif re.search(r"\btotal\b|\bsum\b|\bcombined\b|\badd(?:s|ed|ing)?\s+up\b|\baltogether\b|\bin\s+all\b", full_l):
        kind = "sum"
    elif re.search(r"\blargest\b|\bbiggest\b|\bhighest\b|\bmaximum\b|\bmax\b|\blargest\s+single\b", full_l):
        kind = "max"
    else:
        kind = "count"

    field = None
    if kind == "distinct":
        if re.search(r"\bagents?\b", full_l):
            field = "agent"
        elif re.search(r"\bdevices?\b(?!\s+(?:as|that|this))", full_l) and re.search(r"different\s+devices|distinct\s+devices|devices", full_l) \
                and not re.search(r"same\s+device|this\s+device|that\s+device", full_l):
            field = "device"
        elif re.search(r"\bcustomers?\b|\bpeople\b|\bpersons?\b|\busers?\b", full_l) and re.search(r"device", full_l):
            field = "customer"
        elif re.search(r"\baccounts?\b|\bsenders?\b|\bpayers?\b", full_l):
            field = "account"

    filt = None
    if failed:
        filt = "failed"
    elif success:
        filt = "success"
    if filt_cmp is not None:
        _, fop, fn, _ = filt_cmp
        if fop in ("gte",) and fn == 10000:
            filt = "big"
        elif fop in ("lte",) and fn == 100:
            filt = "small"
        else:
            raise ParseFail("unknown amount filter")
    if re.search(r"never\s+paid|new\s+payees?|payees?\s+(?:they|the\s+customer|this\s+customer)\s+(?:had|has|have)\s+never", full_l):
        filt = "newpayee"

    incl = "excluding_this_one" not in full_l and bool(re.search(r"including_this_one|\b(?:including|counting|along\s+with|together\s+with|plus)\s+(?:this|the\s+current)\b"
                          r"|\b(?:this|the\s+current)\s+(?:one|event|payment|transfer|cash-?out)\s+(?:also\s+)?counts?\b"
                          r"|\bthis\s+one\s+included\b|\bcurrent\s+(?:event|one)\s+(?:also\s+)?counts\b"
                          r"|\bas\s+well\s+as\s+this\s+one\b|\bthis\s+one\s+too\b", full_l))

    device_key = bool(re.search(r"\b(?:same|this|that|the)\s+device\b|\bfrom\s+(?:this|that|the\s+same)\s+device|on\s+(?:this|that|the\s+same)\s+device", full_l))
    payee_key = bool(re.search(r"\b(?:same|this|that)\s+payee\b|\bpayee(?:'s)?\s+account\b|\bto\s+this\s+payee|\bto\s+the\s+same\s+payee", full_l))
    card_key = bool(re.search(r"\b(?:same|this|that)\s+card\b", full_l))

    if kind == "distinct" and field == "account" and not types:
        types = {"TRANSFER"}
    if not types:
        raise ParseFail("no event types")

    cands = []
    for name, m in META.items():
        if m["kind"] != kind or m["types"] != frozenset(types):
            continue
        if (m["filt"] or None) != filt:
            continue
        if kind == "distinct" and m["field"] != field:
            continue
        if m["key"] == "device" and not device_key and len(types) == 1 and "LOGIN" in types:
            continue
        if m["key"] != "device" and device_key and m["types"] == frozenset({"LOGIN"}):
            continue
        cands.append(name)
    if not cands:
        raise ParseFail(f"no feature for {kind} {sorted(types)} filt={filt}")
    with_window = [c for c in cands if META[c]["window"] == window]
    if not with_window:
        # the table has this measure, but not for this window: the rule reads a missing fact
        if window is not None:
            return f"undefined.{kind}_{'_'.join(sorted(t.lower() for t in types))}_{window}m"
        raise ParseFail("no window")
    if len(with_window) > 1:
        with_window = [c for c in with_window if META[c]["incl"] == incl]
    if len(with_window) != 1:
        raise ParseFail(f"ambiguous feature {with_window}")
    name = with_window[0]
    meta = META[name]
    if meta["incl"] != incl and any(META[c]["window"] == window and META[c]["incl"] == incl for c in cands):
        raise ParseFail("inclusion mismatch")
    return name


EVENT_FIELDS = [
    (r"saved\s+payee'?s?\s+bank|beneficiary'?s?\s+bank", "event.beneficiary.bank"),
    (r"saved\s+payee'?s?\s+name|beneficiary'?s?\s+name", "event.beneficiary.name"),
    (r"account\s+saved\s+as\s+a\s+payee|saved\s+payee'?s?\s+account|beneficiary'?s?\s+account|account\s+(?:added|saved)\s+as\s+a\s+beneficiary", "event.beneficiary.account_id"),
    (r"\bmerchant'?s?\s+country|\bcountry\s+of\s+the\s+merchant|merchant\s+is\s+(?:based|located)", "event.merchant.country"),
    (r"merchant\s+sells|merchant'?s?\s+category|category\s+of\s+the\s+merchant|kind\s+of\s+(?:merchant|shop|store)|what\s+the\s+merchant", "event.merchant.category"),
    (r"\brisk\b|\bscore\b|\brating\b", None),
    (r"merchant'?s?\s+id\b|\bthe\s+merchant\s+is\b|which\s+merchant|merchant\s+identifier", "event.merchant.id"),
    (r"biller|kind\s+of\s+bill|bill'?s?\s+category|bill\s+is\s+for|category\s+of\s+(?:the\s+)?bill", "event.biller_category"),
    (r"remittance\s+came\s+from|source\s+country|country\s+(?:the\s+)?remittance|sent\s+from\s+abroad", "event.source_country"),
    (r"\bagent\b", "event.agent_id"),
    (r"salary|who\s+paid\s+the\s+salary", "event.source"),
    (r"entry\s+mode|how\s+the\s+card\s+was\s+used|how\s+the\s+payment\s+was\s+made", "event.entry_mode"),
    (r"\bcard\b", "event.card_id"),
    (r"payee'?s?\s+bank|bank\s+of\s+the\s+payee|receiving\s+bank", "event.counterparty.bank"),
    (r"payee'?s?\s+name|name\s+of\s+the\s+payee|payee\s+is\s+called", "event.counterparty.name"),
    (r"payee'?s?\s+account|account\s+of\s+the\s+payee", "event.counterparty.account_id"),
    (r"account\s+(?:that\s+)?(?:the\s+)?(?:payment|money|transfer|cash-?out|funds)\s+(?:comes|came|goes\s+out|is\s+sent|is\s+taken)\s+from"
     r"|account\s+(?:it|this)\s+(?:comes|is\s+sent)\s+from|sending\s+account|paying\s+account", "event.account_id"),
    (r"^(?:the\s+)?payee$|^(?:the\s+)?payee\s+account$", "event.counterparty.account_id"),
    (r"\brail\b", "event.rail"),
    (r"\bmemo\b|\bnote\b|free\s+text|the\s+customer\s+wrote|text\s+(?:the\s+customer|they)\s+(?:wrote|typed|added)", "event.memo"),
    (r"\bsegment\b", "event.customer.segment"),
    (r"age\s+band|\bage\b", "event.customer.age_band"),
    (r"account\s+(?:was\s+)?opened|account'?s?\s+age|account\s+age|age\s+of\s+the\s+account|days\s+old", "event.customer.account_age_days"),
    (r"last\s+active|inactive|dormant|since\s+.*\bactive\b", "event.customer.last_active_days"),
    (r"\bmethod\b|password\s+was\s+reset", "event.method"),
    (r"old\s+device|device\s+before\s+the\s+change", "event.old_device_id"),
    (r"device\s+after\s+the\s+change", "event.new_device_id"),
    (r"date\s+(?:this|the)\s+customer\s+first\s+paid|first[_ ]seen", "event.counterparty.first_seen"),
    (r"login\s+worked|login\s+succeeded|whether\s+the\s+login", "event.success"),
    (r"seq\s+of\s+the\s+earlier\s+event|event\s+the\s+verdict\s+is\s+about|ref_seq", "event.ref_seq"),
    (r"new\s+device", "event.new_device_id"),
    (r"\bdevice\b", "event.device_id"),
    (r"\bevent\s+type\b|type\s+of\s+(?:the\s+)?event|kind\s+of\s+event", "event.type"),
    (r"\bverdict\b", "event.verdict"),
    (r"\bgeo\b|\bplace\b|\blocation\b|\bcity\b|\bdistrict\b|made\s+from|made\s+in|where\s+(?:this|the)", "event.geo"),
    (r"\bcustomer'?s?\s+id\b|\bcustomer\s+is\b", "event.customer.id"),
    (r"\baccount\s+id\b|\bown\s+account\b|\baccount\s+is\b", "event.account_id"),
    (r"\bamount\b|\btaka\b|\bsize\s+of\b|\bsends?\b|\bpays?\b|\bpayment\s+is\b|\btransfer\s+is\b", "event.amount"),
]


def event_field(low, full_l):
    for text in (low, full_l):
        for rx, name in EVENT_FIELDS:
            if re.search(rx, text):
                if name is None:  # something the keyword table does not define
                    if GUESS["on"]:
                        return "undefined." + _slug(low)
                    raise ParseFail(f"undefined fact {low!r}")
                return name
    if GUESS["on"]:
        return "undefined." + _slug(low)
    raise ParseFail(f"unknown fact phrase {low!r}")
