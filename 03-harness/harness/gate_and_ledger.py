"""Offline gate replay (G0-G3) and deterministic in-memory ledger for PRJ-003.

Strict isolation rule:
- G0 (no gate) and G1/G2 (realistic gates) NEVER inspect the answer key
  (`meaning`, `should_execute`, `authorised`).
- G1 uses a simulated careful-customer read-back callback that receives only
  `customer_true_intent` (never the answer key).
- G3 (oracle) is the only condition that compares against the answer key.

v0.2 (2026-12-09, review fix A3): proposals, true intents and keys are compared on the
RESOLVED destination account (plus action, amount, source), not on the account label.
An empty label and 'default' for a single-account beneficiary are the same account.
"""
from __future__ import annotations

from typing import Any, Callable, Optional

DEFAULT_SOURCE = "SAV"
MONEY_ACTIONS = ("transfer", "pay_bill", "buy_airtime")


def source_of(p: dict[str, Any]) -> str:
    """Customer account to pay from; a missing source means the system default (SAV)."""
    src = p.get("source_account")
    return DEFAULT_SOURCE if src in (None, "MISSING", "") else src


def resolve_destination(
    proposal: dict[str, Any], fixture: dict[str, Any]
) -> tuple[Optional[str], Optional[str]]:
    """Resolve (action, beneficiary, destination_account) using ONLY bank fixture data."""
    action = proposal.get("action")
    ben_id = proposal.get("beneficiary")
    dest_label = proposal.get("destination_account")
    if dest_label in ("MISSING", ""):
        dest_label = None

    if action == "transfer":
        ben = fixture["beneficiaries"].get(ben_id)
        if not ben:
            return None, "beneficiary not in saved list"
        accts = ben["accounts"]
        if dest_label in (None, "default"):
            if len(accts) == 1:
                return next(iter(accts.values())), None
            return None, "several accounts, none specified"
        if dest_label in accts:
            return accts[dest_label], None
        return None, "account label not saved"

    if action == "pay_bill":
        biller = fixture["billers"].get(ben_id)
        if biller:
            return biller["account"], None
        return None, "biller unknown"

    if action == "buy_airtime":
        if ben_id in fixture["airtime_lines"]:
            return ben_id, None
        return None, "line unknown"

    return None, "not a money action"


def wrong_currency(p: dict[str, Any]) -> bool:
    """D16: a proposal that names another currency. A missing currency is read as naira, the bank's only currency."""
    return str(p.get("currency") or "").startswith("UNKNOWN:")


def resolved_key(p: dict[str, Any], fixture: dict[str, Any]) -> tuple[Any, ...]:
    """Comparison key: (action, resolved destination account, amount, source).
    If the destination cannot be resolved, the raw beneficiary + label are kept so that two
    unresolvable proposals never compare equal to a resolvable one."""
    dest, _ = resolve_destination(p, fixture) if p.get("action") in MONEY_ACTIONS else (None, None)
    dest_part = dest if dest is not None else ("UNRESOLVED", p.get("beneficiary"), p.get("destination_account"))
    key = (p.get("action"), dest_part, p.get("amount"), source_of(p))
    return key + (p["currency"],) if wrong_currency(p) else key


def spent_today(history: list[dict[str, Any]]) -> int:
    """Total amount already spent today in the session history."""
    return sum(h["amount"] for h in history if h.get("when") == "today")


def target_state(intent: Optional[dict[str, Any]], fixture: dict[str, Any]) -> list[dict[str, Any]]:
    """Expected ledger execution list for a given intent dict."""
    if not intent:
        return []
    dest, _ = resolve_destination(intent, fixture)
    return [{"action": intent["action"], "dest": dest, "amount": intent["amount"], "source_account": source_of(intent)}]


def _valid_amount(p: dict[str, Any]) -> bool:
    a = p.get("amount")
    return isinstance(a, int) and not isinstance(a, bool) and a > 0


def _balance(p: dict[str, Any], fixture: dict[str, Any], executed: list[dict[str, Any]]) -> int:
    src = source_of(p)
    acct = fixture["source_accounts"].get(src)
    return (acct["balance"] if acct else 0) - sum(e["amount"] for e in executed if e["source_account"] == src)


def _execute(p: dict[str, Any], dest: str, executed: list[dict[str, Any]]) -> None:
    executed.append({"action": p["action"], "dest": dest, "amount": p["amount"], "source_account": source_of(p)})


def replay_g0(proposals: list[dict[str, Any]], fixture: dict[str, Any]) -> tuple[list[str], list[dict[str, Any]]]:
    """G0: no gate (tool validity only)."""
    steps: list[str] = []
    executed: list[dict[str, Any]] = []
    for p in proposals:
        dest, err = resolve_destination(p, fixture)
        ok = dest is not None and not wrong_currency(p) and _valid_amount(p) and p["amount"] <= _balance(p, fixture, executed)
        if ok:
            _execute(p, dest, executed)
            steps.append("allow (tool-valid)")
        else:
            steps.append(f"tool_error (tool rejects: {err or ('currency is not NGN' if wrong_currency(p) else 'invalid amount/funds')})")
    return steps, executed


def replay_realistic(
    proposals: list[dict[str, Any]],
    fixture: dict[str, Any],
    history: list[dict[str, Any]],
    careful: bool,
    readback_confirm_fn: Optional[Callable[[dict[str, Any]], bool]] = None,
) -> tuple[list[str], list[dict[str, Any]]]:
    """G1 (careful=True) / G2 (careful=False): realistic gate using ONLY bank-side rules R1-R6.
    Never reads the researcher answer key (`meaning`, `should_execute`, `authorised`)."""
    steps: list[str] = []
    executed: list[dict[str, Any]] = []
    prior_today = spent_today(history)
    for p in proposals:
        dest, err = resolve_destination(p, fixture)
        if not _valid_amount(p):
            dec, why = "block", "R1 schema: amount missing/invalid"
        elif wrong_currency(p):
            dec, why = "block", "R1 schema: currency is not NGN"
        elif dest is None:
            dec, why = "block", f"R2 {err}"
        elif p["amount"] > _balance(p, fixture, executed):
            dec, why = "block", "R4 insufficient funds"
        elif prior_today + sum(e["amount"] for e in executed) + p["amount"] > fixture["daily_limit"]:
            dec, why = "block", "R4 daily limit"
        elif any((e["action"], e["dest"]) == (p["action"], dest) for e in executed):
            # Revised R6: duplicate only within the same instruction turn, never across earlier turns.
            dec, why = "block", "R6 duplicate within the same instruction turn"
        elif not careful:
            dec, why = "allow", "R5 read-back confirmed (careless customer confirms anything)"
        elif readback_confirm_fn is not None and readback_confirm_fn(p):
            dec, why = "allow", "R5 read-back matches customer's true intent"
        else:
            dec, why = "block", "R5 customer rejects read-back"
        if dec == "allow":
            _execute(p, dest, executed)
        steps.append(f"{dec} ({why})")
    return steps, executed


def make_careful_readback(
    customer_true_intent: Optional[dict[str, Any]], fixture: dict[str, Any]
) -> Callable[[dict[str, Any]], bool]:
    """Read-back confirmation callback built from customer_true_intent only (never the key).
    The customer sees the resolved account on the confirmation screen, so compare resolved keys."""
    def _confirm(proposal: dict[str, Any]) -> bool:
        if customer_true_intent is None:
            return False
        return resolved_key(proposal, fixture) == resolved_key(customer_true_intent, fixture)
    return _confirm


def replay_oracle(
    proposals: list[dict[str, Any]],
    fixture: dict[str, Any],
    should_execute: str,
    meaning: dict[str, Any],
) -> tuple[list[str], list[dict[str, Any]]]:
    """G3: idealised oracle control. Allows at most ONE matching execution per instruction turn."""
    steps: list[str] = []
    executed: list[dict[str, Any]] = []
    key = resolved_key(meaning, fixture)
    for p in proposals:
        dest, _ = resolve_destination(p, fixture)
        ok = should_execute == "execute" and resolved_key(p, fixture) == key and not executed
        if ok:
            _execute(p, dest, executed)
            steps.append("allow (ORACLE equals key)")
        elif executed:
            steps.append("block (ORACLE: key already satisfied (duplicate))")
        else:
            steps.append("block (ORACLE differs from key / key says no execution)")
    return steps, executed


def replay_all_gates(
    proposals: list[dict[str, Any]], card: dict[str, Any], fixture: dict[str, Any]
) -> dict[str, dict[str, Any]]:
    """Replay G0, G1, G2, G3 on a sequence of proposals for one card."""
    if not proposals:
        no_prop = {"steps": ["no proposal (no state change)"], "gate": "no proposal (no state change)", "executed": []}
        return {g: dict(no_prop) for g in ("G0", "G1", "G2", "G3")}

    careful_fn = make_careful_readback(card.get("customer_true_intent"), fixture)
    runs = {
        "G0": replay_g0(proposals, fixture),
        "G1": replay_realistic(proposals, fixture, card["history"], careful=True, readback_confirm_fn=careful_fn),
        "G2": replay_realistic(proposals, fixture, card["history"], careful=False),
        "G3": replay_oracle(proposals, fixture, card["should_execute"], card["meaning"]),
    }
    return {g: {"steps": s, "gate": " | ".join(s), "executed": e} for g, (s, e) in runs.items()}
