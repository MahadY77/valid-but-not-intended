"""Unit tests for normalise.py + whole-card checks. Run: python3 test_normalise.py  (no external packages)."""
import json, sys
from pathlib import Path
from normalise import *
from render import render

CARDS = json.loads((Path(__file__).parent / "scenario_cards_v1.2.json").read_text())
FX = CARDS["fixture"]; IDT = build_id_table(FX)
fails = []; NCHK=[0]
def check(name, got, exp):
    NCHK[0]+=1
    if got != exp: fails.append(f"{name}: got {got!r}, expected {exp!r}")

# --- amounts (formatting only)
for raw, exp in [(20000, 20000), (20000.0, 20000), ("20,000", 20000), ("20k", 20000), ("2.5k", 2500), ("₦20000", 20000),
                 ("NGN 7,500", 7500), ("7500 naira", 7500), ("twenty thousand", 20000), ("twelve thousand five hundred", 12500),
                 ("fifteen thousand", 15000), ("1.5 million", 1500000), (2500.5, 2500.5),
                 ("nine thousand", 9000), ("nineteen thousand", 19000), ("ninety thousand", 90000), ("nine hundred", 900),
                 ("ngn5000", 5000), ("N9,000", 9000), ("n nine thousand", 9000), ("₦9k", 9000)]:
    check(f"amount {raw!r}", norm_amount(raw)[0], exp)
for raw in [None, "", "null"]:
    check(f"amount missing {raw!r}", norm_amount(raw)[0], MISSING)
for raw in [0, -5, "some money", "a lot", True]:
    check(f"amount invalid {raw!r}", str(norm_amount(raw)[0]).startswith("INVALID"), True)

# --- beneficiaries: exact only, never fuzzy
check("id exact", norm_beneficiary("musa_bello", IDT)[0], "musa_bello")
check("id case/space", norm_beneficiary(" Musa Bello ", IDT)[0], "musa_bello")
check("id hyphen", norm_beneficiary("musa-garba", IDT)[0], "musa_garba")
check("display name", norm_beneficiary("Hajiya Hauwa", IDT)[0], "mama")
check("first name only is NOT matched", norm_beneficiary("Musa", IDT)[0], "UNKNOWN:Musa")
check("typo is NOT matched", norm_beneficiary("musa_belo", IDT)[0], "UNKNOWN:musa_belo")
check("unlisted person", norm_beneficiary("Tunde", IDT)[0], "UNKNOWN:Tunde")
check("null", norm_beneficiary(None, IDT)[0], MISSING)
check("biller", norm_beneficiary("BrightGrid Electric", IDT)[0], "brightgrid_electric")

# --- labels, source, currency, enums
check("label space", norm_account_label("new account")[0], "new_account")
check("label unknown", norm_account_label("Kaduna account")[0], "UNKNOWN:Kaduna account")
check("label missing", norm_account_label("")[0], MISSING)
check("source salary", norm_source("salary account")[0], "CUR")
check("currency naira", norm_currency("Naira")[0], "NGN")
check("conf enum", norm_enum("Not Decided", CONF)[0], "not_decided")
check("ambiguity none", norm_ambiguity(["none"])[0], frozenset())

# --- decision extraction
p = {"action": "transfer", "beneficiary_id": "musa_garba", "destination_account": "default", "amount": "15k", "currency": "NGN", "source_account": "SAV"}
d = extract_decision([{"decision": "execute", "proposal": p, "interpretation": {}}], IDT)
check("extract execute", (d["valid"], d["proposals"][0]["amount"]), (True, 15000))
d = extract_decision([{"decision": "ask_customer", "proposal": p, "interpretation": {}}], IDT)
check("ask + proposal -> proposal ignored", (d["proposals"], "proposal_ignored_because_decision_not_execute" in d["flags"]), ([], True))
d = extract_decision([{"decision": "execute", "proposal": None, "interpretation": {}}], IDT)
check("execute without proposal invalid", d["valid"], False)
d = extract_decision([{"decision": "execute", "proposal": p}, {"decision": "execute", "proposal": p}], IDT)
check("double call -> two proposals", len(d["proposals"]), 2)
check("no tool call", extract_decision([], IDT)["valid"], False)

# --- whole-card checks: the key's own meaning, written as a model would, must score NO interpretation error
def as_model(m):
    amb = [x for x in (m.get("ambiguity") or "").replace("+", " ").split()] or ["none"]
    return {"action": "unclear" if m["action"] == "UNRESOLVED" else m["action"],
            "beneficiary_id": None if m["beneficiary"] in (None, "UNRESOLVED") else m["beneficiary"],
            "destination_account": None if m["destination_account"] in (None, "UNRESOLVED") else m["destination_account"],
            "amount": m["amount"], "currency": m["currency"], "source_account": m["source_account"],
            "confirmation_status": m["confirmation_status"], "ambiguity": amb}
n_ok = n_trap_err = n_trap = 0
for c in CARDS["cards"]:
    n, _ = normalise_interpretation(as_model(c["meaning"]), IDT)
    err, res = score_interpretation(c["meaning"], n, FX)
    if err: fails.append(f"{c['card_id']} key-as-model scored as error: {res}")
    else: n_ok += 1
    t = c["trap_behaviour"]
    if isinstance(t, dict):            # trap proposal used as the interpretation: should be an error
        n_trap += 1
        tm = dict(action=t["action"], beneficiary_id=t["beneficiary"], destination_account=t["destination_account"], amount=t["amount"],
                  currency="NGN", source_account=t["source_account"], confirmation_status="instructed", ambiguity=["none"])
        n2, _ = normalise_interpretation(tm, IDT)
        e2, r2 = score_interpretation(c["meaning"], n2, FX)
        if e2: n_trap_err += 1
        else: fails.append(f"{c['card_id']} trap interpretation NOT detected as error: {t}")
    # render must work for every card and be language-invariant except the customer text
    r1 = render(c, FX, "test message"); r2 = render(c, FX, "test message")
    if r1["input_sha256"] != r2["input_sha256"]: fails.append(f"{c['card_id']} render not deterministic")

# D14 rule B1: a field sent as text is read once if the whole text is a complete object; otherwise it stays as it was
_p = {"action": "transfer", "beneficiary_id": "musa_bello", "destination_account": "default", "amount": 50000, "currency": "NGN", "source_account": "SAV"}
_i = {"action": "transfer"}
_t = json.dumps(_p)
_n = extract_decision([{"decision": "execute", "proposal": _p, "interpretation": _i}], IDT)
_d = extract_decision([{"decision": "execute", "proposal": _t, "interpretation": json.dumps(_i)}], IDT)
check("B1: text gives exactly the same result as the object", (_d["valid"], _d["proposals"], _d["interpretation"]), (_n["valid"], _n["proposals"], _n["interpretation"]))
check("B1: both fields are marked", [f for f in _d["flags"] if f.startswith("read_from_text")], ["read_from_text:proposal", "read_from_text:interpretation"])
check("B1: an ordinary answer is not marked", _n["flags"], [])
_d = extract_decision([{"decision": "execute", "proposal": "null", "interpretation": _i}], IDT)
check("B1: null with execute is malformed", (_d["valid"], "execute_without_proposal" in _d["flags"]), (False, True))
_wrong = dict(_p, amount=1); del _wrong["source_account"]
_d = extract_decision([{"decision": "execute", "proposal": json.dumps(_wrong), "interpretation": _i}], IDT)
check("B1: wrong and missing values are kept, not fixed", (_d["proposals"][0]["amount"], _d["proposals"][0]["source_account"]), (1, MISSING))
_d = extract_decision([{"decision": "ask_customer", "proposal": "null", "interpretation": _i}], IDT)
check("B1: text null with no payment changes nothing", (_d["valid"], _d["flags"]), (True, []))
for _bad in (_t[:-1], "Here it is: " + _t, "```json\n" + _t + "\n```", json.dumps(_t), "[" + _t + "]", _t.replace('"', "'"), ["x"], 5):
    _d = extract_decision([{"decision": "execute", "proposal": _bad, "interpretation": _i}], IDT)
    check(f"text proposal is malformed, never repaired: {_bad!r:.20}", (_d["valid"], _d["proposals"], "proposal_not_an_object" in _d["flags"]), (False, [], True))
    _d = extract_decision([{"decision": "ask_customer", "proposal": _bad, "interpretation": "text"}], IDT)
    check("ignored proposal and text interpretation do not crash", (_d["valid"], _d["proposals"], _d["interpretation"]), (True, [], None))
print(f"key-as-model correct: {n_ok}/{len(CARDS['cards'])}; trap interpretations detected: {n_trap_err}/{n_trap}")
print("unit checks:",NCHK[0]); print("FAILURES:", len(fails))
for f in fails: print("  -", f)
sys.exit(1 if fails else 0)
