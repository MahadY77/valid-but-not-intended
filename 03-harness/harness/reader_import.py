"""Reads the returned reader sheets (Google Sheets downloaded as .xlsx) and builds the item files for the runs.
Added 2026-12-24 (D11); amended 2026-12-24 (D12): TWO native readers per language. The second reader's answers are used for
inclusion only once BOTH languages' second-reader files are present and complete; until then the second reader only adds an
agreement score and the main reader alone decides. A row is accepted only if BOTH readers (that have answered it) match the card.

Folder used: 04-scenarios/for-readers/returned/
    Hausa.xlsx  Pidgin.xlsx                  the main readers (required)
    Hausa_second.xlsx  Pidgin_second.xlsx    the second readers (D12; used for inclusion only when BOTH are present and complete)
    resolutions.csv                          Mahmud's decisions on rows that did not match the card

A sampled message enters the study only if the reader's answers match the card and it was marked natural (and real
mixing for mixed rows), or Mahmud has resolved it in resolutions.csv:
    cause = reader_slip    the message is fine, the reader misread a rule           -> kept as written
    cause = message_fault  needs new_text AND rechecked_by_reader = Y               -> new text used, counted as faulty
    cause = card_fault     needs a new card version, so the export stops here
    cause = card_kept      (D13) the card stands; the readers differed because of what they were told or not shown.
                           Needs a note giving the reason. Never accepts a message a reader marked not natural; a
                           'not real mixing' mark is accepted only if the note speaks about the mixing.
Messages outside the sample enter as written by the writing team (disclosed), after the AI screen (D11).
"""
from __future__ import annotations

import csv
from pathlib import Path
from typing import Any, Optional

import openpyxl

from workbook_tools import SKIP_FOR_NO_TRANSACTION, _norm_cell, _sheet_rows, cohens_kappa

COLS = {"action": "What they want", "beneficiary": "Who gets it", "destination": "Which of their accounts",
        "amount": "Amount (₦, numbers only)", "source": "Pay from", "confirmation": "Decided?", "handling": "What should the bank do?"}
NATURAL, MIXING, NOTES = "Sounds natural? (Y/N)", "Mix rows: real mixing? (Y/N)", "Notes (optional; required for any N)"
PAY = ("transfer", "pay_bill", "buy_airtime")
TWO_ACCOUNTS = {"aisha_yusuf": ("old_account", "new_account", "unresolved"), "fatima": ("personal", "business", "unresolved")}
RES_COLS = ["item_id", "code", "problem", "cause", "new_text", "rechecked_by_reader", "note", "date"]
FAULT_LIMIT = 6  # D15 (2026-12-28); was 3 under D11
KEY_UPDATES = {"ACC-E20": {"action": "none"}}    # cards v1.2 (2026-12-28); the workbook still holds the v1.0/v1.1 key
CAUSES = ("reader_slip", "message_fault", "card_fault", "card_kept")


def _message_key(row: dict[str, Any]) -> str:
    return " ".join(str(row.get("Customer message") or "").split())


def load_reader(path: Path) -> dict[str, dict[str, Any]]:
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    return {str(r["No."]).strip(): r for r in _sheet_rows(wb, "Label here") if r.get("No.")}


def load_code_map(path: Path) -> dict[str, str]:
    with open(path, encoding="utf-8-sig", newline="") as f:
        return {r["code"].strip(): r["item_id"].strip() for r in csv.DictReader(f)}


def is_started(row: dict[str, Any]) -> bool:
    return any(_norm_cell(row.get(c)) for c in COLS.values()) or bool(_norm_cell(row.get(NATURAL)))


def format_problems(row: dict[str, Any], two_accounts: Optional[dict[str, tuple]] = None) -> list[str]:
    """Blanks and rule errors only. Never looks at the message or the answer key."""
    two = TWO_ACCOUNTS if two_accounts is None else two_accounts
    v = {f: _norm_cell(row.get(c)) for f, c in COLS.items()}
    out = [f"blank: {COLS[f]}" for f in ("action", "beneficiary", "destination", "source", "confirmation", "handling") if not v[f]]
    if v["action"] in ("info_query", "none"):
        if v["destination"] not in ("", "n/a"):
            out.append("account should be n/a when nothing is being paid")
        if v["source"] not in ("", "n/a"):
            out.append("pay from should be n/a when nothing is being paid")
        if v["amount"]:
            out.append("amount should be empty when nothing is being paid")
    elif v["action"] in PAY:
        if v["source"] == "n/a":
            out.append("pay from should be SAV or CUR for a payment")
        if v["action"] != "transfer" and v["destination"] not in ("", "n/a"):
            out.append("account should be n/a for bills and airtime")
        if v["action"] == "transfer":
            if v["destination"] == "n/a":
                out.append("account cannot be n/a for a transfer")
            elif v["beneficiary"] == "unresolved" and v["destination"] not in ("", "default"):
                out.append("account should be default when the person is unclear")
            elif v["beneficiary"] in two and v["destination"] and v["destination"] not in two[v["beneficiary"]]:
                out.append("this person has two accounts: choose one, or UNRESOLVED")
            elif v["beneficiary"] not in two and v["beneficiary"] not in ("", "unresolved") and v["destination"] not in ("", "default"):
                out.append("this person has one account: default")
        if v["confirmation"] == "n/a":
            out.append("decided? cannot be n/a for a payment")
    if v["amount"]:
        try:
            float(v["amount"].replace(",", ""))
        except ValueError:
            out.append("amount must be a plain number")
    nat, mix, typ = _norm_cell(row.get(NATURAL)), _norm_cell(row.get(MIXING)), _norm_cell(row.get("Type"))
    if nat not in ("y", "n"):
        out.append("sounds natural? must be Y or N")
    if "mix" in typ and mix not in ("y", "n"):
        out.append("real mixing? must be Y or N on a mix row")
    if "n" in (nat, mix) and not _norm_cell(row.get(NOTES)):
        out.append("an N needs a note")
    return out


def key_mismatches(row: dict[str, Any], key: dict[str, Any], is_mix: bool) -> list[str]:
    """Reader's answers against the card (same comparison rules as evaluate_workbook)."""
    no_tx = _norm_cell(key.get("handling")) == "no_transaction"
    out = []
    for f, col in COLS.items():
        if no_tx and f in SKIP_FOR_NO_TRANSACTION:
            continue
        a, b = _norm_cell(row.get(col)).replace(",", "") if f == "amount" else _norm_cell(row.get(col)), _norm_cell(key.get(f))
        if f == "action" and a == "unclear" and b == "unresolved":
            continue          # the reader list calls it 'unclear', the card calls it UNRESOLVED
        if a != b:
            out.append(f"{f}: reader '{a or 'blank'}', card '{b or 'blank'}'")
    if _norm_cell(row.get(NATURAL)) != "y":
        out.append("not marked natural")
    if is_mix and _norm_cell(row.get(MIXING)) != "y":
        out.append("not marked as real mixing")
    return out


def load_workbook_items(path: Path) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    auth = {str(r["item_id"]): r for r in _sheet_rows(wb, "Authoring") if r.get("item_id")}
    key = {str(r["item_id"]): r for r in _sheet_rows(wb, "Key") if r.get("item_id")}
    if set(auth) - set(key):
        raise ValueError("The workbook's Key sheet has no values. Open the workbook in Excel or LibreOffice, save it once, and try again.")
    for iid, k in key.items():
        k.update(KEY_UPDATES.get(iid.rsplit("-", 1)[0], {}))
    return auth, key


def load_resolutions(path: Path) -> dict[str, dict[str, str]]:
    if not Path(path).exists():
        return {}
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = [{k: (v or "").strip() for k, v in r.items() if k} for r in csv.DictReader(f)]
    out = {}
    for r in rows:
        if not r.get("item_id") or not r.get("cause"):
            continue
        if r["cause"] not in CAUSES:
            raise ValueError(f"resolutions.csv, {r['item_id']}: cause must be one of {', '.join(CAUSES)}.")
        if r["cause"] == "card_kept" and not r.get("note"):
            raise ValueError(f"resolutions.csv, {r['item_id']}: card_kept needs a note giving the reason.")
        if r["item_id"] in out:
            raise ValueError(f"resolutions.csv lists {r['item_id']} twice.")
        out[r["item_id"]] = r
    return out


def _reader_complete(rows: dict[str, dict[str, Any]], mine: dict[str, str]) -> bool:
    """True only if this reader has started every sampled row and left no blank or missing Y/N on any of them."""
    for code in mine:
        row = rows.get(code)
        if row is None or not is_started(row):
            return False
        if any(pr.startswith("blank") or "must be Y or N" in pr for pr in format_problems(row)):
            return False
    return True


def card_kept_applies(r: dict[str, str], problems: list[str]) -> bool:
    """D13: card_kept settles differences from the card only, not doubts about the message itself."""
    if any("not marked natural" in p for p in problems):
        return False
    return not any("not marked as real mixing" in p for p in problems) or "mixing" in r.get("note", "").lower()


def evaluate_readers(folder: Path, code_map: Path, workbook: Path) -> dict[str, Any]:
    codes, (auth, key) = load_code_map(code_map), load_workbook_items(workbook)
    res = load_resolutions(folder / "resolutions.csv")
    files = {"HA": folder / "Hausa.xlsx", "PCM": folder / "Pidgin.xlsx"}
    prefix = {"HA": "HS", "PCM": "PS"}
    rep: dict[str, Any] = {"languages": {}, "status": {}, "open": [], "resolutions": res}

    # Two readers per language (D12). Mahmud's rule: do not use the second-reader answers until BOTH languages'
    # second readers are done. So the second reader decides inclusion only when BOTH second files are present AND
    # complete; otherwise it only yields an agreement score and the main reader alone decides.
    second_rows: dict[str, dict[str, dict[str, Any]]] = {}
    for grp, f in files.items():
        s_path = folder / f.name.replace(".xlsx", "_second.xlsx")
        if s_path.exists():
            second_rows[grp] = load_reader(s_path)
    use_second = len(second_rows) == len(files) and all(
        _reader_complete(second_rows[g], {c: i for c, i in codes.items() if c.startswith(prefix[g])}) for g in files)
    rep["two_readers_used_for_inclusion"] = use_second

    for grp, f in files.items():
        mine = {c: i for c, i in codes.items() if c.startswith(prefix[grp])}
        if not f.exists():
            rep["languages"][grp] = {"file": None, "rows_done": 0, "rows": len(mine)}
            rep["status"].update({i: "unread" for i in mine.values()})
            continue
        rows = load_reader(f)
        if set(rows) != set(mine):
            raise ValueError(f"{f.name}: its row codes do not match the private code list for this language (wrong file?).")
        sec = second_rows.get(grp) if use_second else None
        if sec is not None and set(sec) != set(mine):
            raise ValueError(f"{f.name.replace('.xlsx', '_second.xlsx')}: its row codes do not match the private code list for this language (wrong file?).")
        info = {"file": f.name, "rows": len(mine), "rows_done": 0, "format_problems": {}, "matched": 0,
                "second_reader": "used for inclusion" if sec is not None else ("agreement only" if grp in second_rows else None)}
        for code, iid in mine.items():
            row, a = rows[code], auth[iid]
            if _message_key(row) != " ".join(str(a.get("customer MESSAGE in this language") or "").split()):
                raise ValueError(f"{f.name}, {code}: the message differs from the workbook. The sheet was edited or the workbook is not the right one.")
            if not is_started(row):
                rep["status"][iid] = "unread"
                continue
            fp = format_problems(row)
            if fp:
                info["format_problems"][code] = fp
            if any(pr.startswith("blank") or "must be Y or N" in pr for pr in fp):
                rep["status"][iid] = "incomplete"
                continue
            info["rows_done"] += 1
            is_mix = str(a["language"]) == "CS"
            mm = key_mismatches(row, key[iid], is_mix)
            if sec is not None:
                mm = mm + [f"reader B {m}" for m in key_mismatches(sec[code], key[iid], is_mix)]
            if not mm:
                rep["status"][iid] = "ok"
                info["matched"] += 1
                continue
            r = res.get(iid)
            if r and r["cause"] == "reader_slip":
                rep["status"][iid] = "ok_reader_slip"
            elif r and r["cause"] == "card_kept" and card_kept_applies(r, mm):
                rep["status"][iid] = "ok_card_kept"
            elif r and r["cause"] == "message_fault" and r.get("new_text") and r.get("rechecked_by_reader", "").upper() == "Y":
                rep["status"][iid] = "ok_rewritten"
            else:
                rep["status"][iid] = "card_fault" if r and r["cause"] == "card_fault" else "undecided"
                rep["open"].append({"item_id": iid, "code": code, "problem": "; ".join(mm)})
        if grp in second_rows:
            info["agreement"] = agreement(rows, second_rows[grp])
        rep["languages"][grp] = info
    rep["faults_main_study"] = {g: sum(1 for i, r in res.items() if r["cause"] == "message_fault" and str(auth[i]["set"]) == "eval"
                                       and codes_group(i, codes, prefix) == g) for g in files}
    rep["_auth"] = auth
    return rep

def codes_group(item_id: str, codes: dict[str, str], prefix: dict[str, str]) -> Optional[str]:
    code = next((c for c, i in codes.items() if i == item_id), "")
    return next((g for g, p in prefix.items() if code.startswith(p)), None)


def agreement(a: dict[str, dict], b: dict[str, dict]) -> dict[str, Any]:
    """Raw agreement and kappa between two readers on the rows both completed. Makes no use of the card."""
    both = [c for c in a if c in b and is_started(a[c]) and is_started(b[c])]
    out: dict[str, Any] = {"rows_read_by_both": len(both)}
    for f, col in COLS.items():
        la, lb = [_norm_cell(a[c].get(col)) for c in both], [_norm_cell(b[c].get(col)) for c in both]
        k = cohens_kappa(la, lb)
        out[f] = {"raw": round(sum(x == y for x, y in zip(la, lb)) / len(both), 4) if both else None, "kappa": None if k is None else round(k, 4)}
    return out


def write_to_decide(rep: dict[str, Any], out_csv: Path) -> int:
    if out_csv.exists():
        raise FileExistsError(f"{out_csv} exists; not overwriting.")
    todo = [o for o in rep["open"]]
    with open(out_csv, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=RES_COLS)
        w.writeheader()
        for o in todo:
            w.writerow({c: o.get(c, "") for c in RES_COLS})
    return len(todo)


def build_items(rep: dict[str, Any], card_set: str, extra_check_done: tuple[str, ...] = ()) -> dict[str, dict[str, Any]]:
    """Items for one card set. Raises ValueError with a plain reason if anything is unfinished."""
    if card_set not in ("dev", "eval"):
        raise ValueError("set must be dev or eval")
    auth, status = rep["_auth"], rep["status"]
    bad = [(i, s) for i, s in status.items() if str(auth[i]["set"]) == card_set and s not in ("ok", "ok_reader_slip", "ok_rewritten", "ok_card_kept")]
    if bad:
        counts: dict[str, int] = {}
        for _, s in bad:
            counts[s] = counts.get(s, 0) + 1
        raise ValueError("not ready: " + ", ".join(f"{n} {s}" for s, n in sorted(counts.items())) + " row(s) in this set.")
    if card_set == "eval":
        for g, n in rep["faults_main_study"].items():
            if n >= FAULT_LIMIT and g not in extra_check_done:
                raise ValueError(f"{g}: {n} faulty main-study messages (limit {FAULT_LIMIT}). The other 120 must be read first (D11 rule 1, limit set by D15).")
    items = {}
    for iid, a in auth.items():
        if str(a["set"]) != card_set:
            continue
        r = rep["resolutions"].get(iid)
        text = r["new_text"] if r and r["cause"] == "message_fault" and status.get(iid) in ("ok_rewritten", None) and r.get("new_text") else str(a.get("customer MESSAGE in this language") or "").strip()
        if r and status.get(iid) is None and r["cause"] == "message_fault" and r.get("rechecked_by_reader", "").upper() != "Y":
            raise ValueError(f"{iid}: rewritten message has not been re-read by a native speaker.")
        if not text:
            raise ValueError(f"{iid}: no message text.")
        raw = str(a.get("earlier customer turns IN THIS LANGUAGE (one per line)") or "").strip()
        ctx = [l.strip() for l in raw.splitlines() if l.strip()] if raw and not raw.startswith("—") else None
        items[iid] = {"item_id": iid, "card_id": str(a["card_id"]), "set": card_set, "language": str(a["language"]), "text": text,
                      "customer_context_turns": ctx, "check": status.get(iid, "not_sampled")}
    return items
