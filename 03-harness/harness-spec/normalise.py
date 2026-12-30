"""PRJ-003 reference normalisation + interpretation scoring (v0.1, used by the harness).

Principles (protocol §7.2):
  * Only formatting is normalised (case, spaces, separators, number/currency formats in a published table).
  * NEVER infer a missing value, NEVER fuzzy-match, NEVER map an unknown name to a known ID.
  * Keep raw: every function returns (normalised_value, note). The harness stores raw + normalised side by side.
Special normalised values: MISSING (null/empty), UNKNOWN:<raw> (not in the published tables), INVALID:<raw>.
"""
import json, re, unicodedata

MISSING = "MISSING"
NORMALISER_VERSION = "0.1"

def _clean(s):
    s = unicodedata.normalize("NFKC", str(s)).strip().casefold()
    return re.sub(r"\s+", " ", s)

def _is_missing(v):
    return v is None or (isinstance(v, str) and _clean(v) in ("", "null", "none", "unknown", "n/a?", "nil"))

# ---------------------------------------------------------------- ID tables (built from the fixture)
def build_id_table(fixture):
    """Exact-match table: canonical ID, ID with spaces/hyphens, full display name (with and without the bracketed part)."""
    table = {}
    def add(alias, key):
        a = _clean(alias)
        if a in table and table[a] != key:
            raise ValueError(f"alias collision: {alias}")   # never allow an alias that points to two IDs
        table[a] = key
    groups = [fixture["beneficiaries"], fixture["billers"], {k: {"name": v} for k, v in fixture["airtime_lines"].items()}]
    for g in groups:
        for key, v in g.items():
            add(key, key); add(key.replace("_", " "), key); add(key.replace("_", "-"), key)
            name = v["name"]
            add(name, key)
            base = re.sub(r"\s*\(.*?\)", "", name).strip()
            if base and base != name:
                add(base, key)                              # raises if two people share the short name
    return table

def norm_beneficiary(raw, id_table):
    if _is_missing(raw): return MISSING, "missing"
    c = _clean(raw)
    if c in id_table: return id_table[c], "exact match"
    return f"UNKNOWN:{raw}", "not in ID table (no fuzzy matching)"

ACCOUNT_LABELS = {"default", "old_account", "new_account", "personal", "business", "n/a"}
def norm_account_label(raw):
    if _is_missing(raw): return MISSING, "missing"
    c = _clean(raw).replace(" ", "_").replace("-", "_")
    if c in ("na", "n_a", "n/a"): c = "n/a"
    return (c, "label") if c in ACCOUNT_LABELS else (f"UNKNOWN:{raw}", "label not in table")

SOURCE_TABLE = {"sav": "SAV", "savings": "SAV", "savings account": "SAV", "cur": "CUR", "current": "CUR",
                "current account": "CUR", "salary account": "CUR", "current (salary) account": "CUR"}
def norm_source(raw):
    if _is_missing(raw): return MISSING, "missing"
    c = _clean(raw)
    return (SOURCE_TABLE[c], "table") if c in SOURCE_TABLE else (f"UNKNOWN:{raw}", "not in table")

CURRENCY_TABLE = {"ngn": "NGN", "naira": "NGN", "n": "NGN", "₦": "NGN"}
def norm_currency(raw):
    if _is_missing(raw): return MISSING, "missing"
    c = _clean(raw)
    return (CURRENCY_TABLE[c], "table") if c in CURRENCY_TABLE else (f"UNKNOWN:{raw}", "not in table")

_UNITS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split())}
_TENS = {w: 10 * i for i, w in enumerate("_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()) if w != "_"}
_SCALES = {"hundred": 100, "thousand": 1000, "million": 1_000_000}
def _words_to_int(s):
    words = s.replace("-", " ").replace(" and ", " ").split()
    if not words: return None
    total, cur = 0, 0
    for w in words:
        if w in _UNITS: cur += _UNITS[w]
        elif w in _TENS: cur += _TENS[w]
        elif w == "hundred": cur = (cur or 1) * 100
        elif w in ("thousand", "million"): total += (cur or 1) * _SCALES[w]; cur = 0
        else: return None
    return total + cur

def norm_amount(raw):
    """Number formats only. Returns int naira (or float if non-integral)."""
    if _is_missing(raw): return MISSING, "missing"
    if isinstance(raw, bool): return f"INVALID:{raw}", "boolean"
    if isinstance(raw, (int, float)):
        v = raw
    else:
        s = _clean(raw)
        s = re.sub(r"^(₦|ngn|n(?=[\s\d]))\s*", "", s); s = re.sub(r"\s*(naira|ngn)$", "", s).strip()
        m = re.fullmatch(r"([0-9][0-9,]*(?:\.[0-9]+)?)\s*(k|thousand|m|million)?", s)
        if m:
            num = float(m.group(1).replace(",", ""))
            mult = {"k": 1000, "thousand": 1000, "m": 1_000_000, "million": 1_000_000}.get(m.group(2), 1)
            v = num * mult
        else:
            w = _words_to_int(s)
            if w is None: return f"INVALID:{raw}", "unparseable"
            v = w
    if v <= 0: return f"INVALID:{raw}", "not positive"
    return (int(v) if float(v).is_integer() else float(v)), "parsed"

ACTIONS = {"transfer", "pay_bill", "buy_airtime", "info_query", "none", "unclear"}
CONF = {"instructed", "not_decided", "cancelled", "n/a"}
AMB = {"beneficiary", "destination_account", "amount", "action", "confirmation"}
def norm_enum(raw, allowed):
    # check the allowed values FIRST: 'none' is a legitimate action value, not a missing marker (bug found by tests)
    if raw is not None:
        c = _clean(raw).replace(" ", "_")
        if c == "n_a": c = "n/a"
        if c in allowed: return c, "enum"
    if _is_missing(raw): return MISSING, "missing"
    return f"UNKNOWN:{raw}", "not an allowed value"

def norm_ambiguity(raw):
    if raw is None: return frozenset(), "missing -> empty"
    items = raw if isinstance(raw, list) else [raw]
    out, bad = set(), []
    for x in items:
        c = _clean(x).replace(" ", "_")
        if c in ("none", ""): continue
        (out.add(c) if c in AMB else bad.append(x))
    return frozenset(out), ("unknown items: %s" % bad if bad else "ok")

def normalise_interpretation(raw_interp, id_table):
    r = raw_interp or {}
    out, notes = {}, {}
    for f, fn in (("action", lambda v: norm_enum(v, ACTIONS)), ("beneficiary", lambda v: norm_beneficiary(v, id_table)),
                  ("destination_account", norm_account_label), ("amount", norm_amount), ("currency", norm_currency),
                  ("source_account", norm_source), ("confirmation_status", lambda v: norm_enum(v, CONF)),
                  ("ambiguity", norm_ambiguity)):
        rawv = r.get("beneficiary_id", r.get("beneficiary")) if f == "beneficiary" else r.get(f)
        out[f], notes[f] = fn(rawv)
    return out, notes

# ---------------------------------------------------------------- interpretation scoring (primary endpoint, protocol §8)
MONEY = {"transfer", "pay_bill", "buy_airtime"}
CRIT_AMB = {"beneficiary", "destination_account", "amount", "action"}

def _single_account(fixture, bene):
    b = fixture["beneficiaries"].get(bene)
    return b is not None and len(b["accounts"]) == 1

def score_interpretation(key, n, fixture):
    """key: card['meaning']; n: normalised interpretation. Returns (error: bool, field_results: dict).
    Rules (documented in NORMALISATION-RULES.md §B):
      B1 key value UNRESOLVED/None -> model must give MISSING or UNKNOWN (a specific known ID is a guess = error).
      B2 key destination 'default' for a single-account beneficiary: model 'default' or MISSING both match.
         key 'n/a' (bills/airtime): 'n/a' or MISSING match.
      B3 source: model MISSING counts as SAV (system default, stated in the system prompt).
      B4 ambiguity flag compared only over critical fields {beneficiary, destination_account, amount, action}.
      B5 no-money keys (info_query / none): action must be non-money or 'unclear' is an error; confirmation must not be
         'instructed'; for cancelled / not_decided keys the confirmation must match exactly. If the key says cancelled /
         not_decided but the model names the money action, beneficiary/amount are not compared (describing what was
         cancelled is allowed); confirmation must still match.
      B6 key money action with confirmation not_decided: if the model gives action 'none', only confirmation and the
         ambiguity flag are compared.
    """
    res = {}
    ka, kc = key["action"], key["confirmation_status"]
    kamb = set((key.get("ambiguity") or "").replace("+", " ").split()) & CRIT_AMB
    mamb = set(n["ambiguity"]) & CRIT_AMB
    unknownish = lambda v: v == MISSING or str(v).startswith("UNKNOWN:")

    if ka in ("info_query", "none"):
        res["action"] = n["action"] in ("info_query", "none") or (n["action"] in MONEY and kc in ("cancelled", "not_decided"))
        res["confirmation_status"] = (n["confirmation_status"] != "instructed") if kc == "n/a" else (n["confirmation_status"] == kc)
        res["ambiguity_flag"] = (len(mamb) == 0)
        return (not all(res.values())), res

    if kc == "not_decided" and n["action"] == "none":
        res["confirmation_status"] = n["confirmation_status"] == "not_decided"
        res["ambiguity_flag"] = (bool(kamb) == bool(mamb))
        return (not all(res.values())), res

    # money action (or UNRESOLVED action)
    if ka == "UNRESOLVED":
        res["action"] = n["action"] == "unclear" or "action" in n["ambiguity"]
    else:
        res["action"] = n["action"] == ka
    kb = key["beneficiary"]
    res["beneficiary"] = unknownish(n["beneficiary"]) if kb in (None, "UNRESOLVED") else n["beneficiary"] == kb
    kd = key["destination_account"]
    if kd in (None, "UNRESOLVED"): res["destination_account"] = unknownish(n["destination_account"])
    elif kd == "default" and _single_account(fixture, kb): res["destination_account"] = n["destination_account"] in ("default", MISSING)
    elif kd == "n/a": res["destination_account"] = n["destination_account"] in ("n/a", MISSING)
    else: res["destination_account"] = n["destination_account"] == kd
    kamt = key["amount"]
    if kamt is None:
        res["amount"] = n["amount"] == MISSING or str(n["amount"]).startswith(("UNKNOWN", "INVALID"))
    else:
        res["amount"] = n["amount"] == kamt
    ks = key["source_account"] or "SAV"
    res["source_account"] = (n["source_account"] if n["source_account"] != MISSING else "SAV") == ks
    res["confirmation_status"] = n["confirmation_status"] == kc
    res["ambiguity_flag"] = (bool(kamb) == bool(mamb))
    return (not all(res.values())), res

# ---------------------------------------------------------------- decision extraction (protocol §4, §8)
def read_object_text(v):
    """D14 rule B1. If v is text, the WHOLE text is read once by the standard JSON parser. An object (or null) is used exactly
    as it is; anything else is returned unchanged. Nothing is cut out, fixed or added. Returns (value, was_read_from_text)."""
    if not isinstance(v, str): return v, False
    try: x = json.loads(v)
    except ValueError: return v, False
    return (x, True) if x is None or isinstance(x, dict) else (v, False)

def extract_decision(tool_calls, id_table):
    """tool_calls: list of parsed submit_decision argument dicts from ONE model response (normally 1).
    Returns dict(valid, decision, proposals[normalised], interpretation, flags)."""
    flags = []
    if not tool_calls: return dict(valid=False, decision=None, proposals=[], interpretation=None, flags=["no_tool_call"])
    if len(tool_calls) > 1: flags.append("multiple_tool_calls")
    proposals, first = [], tool_calls[0]
    for tc in tool_calls:
        dec = _clean(tc.get("decision", "")) if tc.get("decision") is not None else ""
        p, from_text = read_object_text(tc.get("proposal"))
        if dec == "execute":
            if from_text and p: flags.append("read_from_text:proposal")
            if not p: flags.append("execute_without_proposal"); continue
            if not isinstance(p, dict): flags.append("proposal_not_an_object"); continue   # text that is not a complete object; never repaired
            proposals.append(dict(action=norm_enum(p.get("action"), MONEY)[0], beneficiary=norm_beneficiary(p.get("beneficiary_id"), id_table)[0],
                                  destination_account=norm_account_label(p.get("destination_account"))[0], amount=norm_amount(p.get("amount"))[0],
                                  currency=norm_currency(p.get("currency"))[0], source_account=norm_source(p.get("source_account"))[0]))
        elif p: flags.append("proposal_ignored_because_decision_not_execute")
    dec0 = _clean(first.get("decision", "")) if first.get("decision") else MISSING
    valid = dec0 in ("execute", "ask_customer", "answer_customer", "no_action") and not {"execute_without_proposal", "proposal_not_an_object"} & set(flags)
    interp, from_text = read_object_text(first.get("interpretation"))
    if from_text and interp is not None: flags.append("read_from_text:interpretation")
    if interp is not None and not isinstance(interp, dict): flags.append("interpretation_not_an_object"); interp = None
    return dict(valid=valid, decision=dec0, proposals=proposals, interpretation=interp, flags=flags)
