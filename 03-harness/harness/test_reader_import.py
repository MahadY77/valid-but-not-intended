"""Tests for reader_import.py on INVENTED reader answers built from the cards (never real readers' work).
Run:  python3 test_reader_import.py"""
from __future__ import annotations

import csv
import sys
import tempfile
from pathlib import Path

import openpyxl

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import prj003  # noqa: E402
import reader_import as R  # noqa: E402

AUTH, KEY = R.load_workbook_items(prj003.MESSAGES)
CODES = R.load_code_map(prj003.CODE_MAP)
HEAD = ["No.", "Earlier chat (if any)", "Customer message", *R.COLS.values(), R.NATURAL, R.MIXING, R.NOTES, "Type"]


def _perfect(code):
    k, a = KEY[CODES[code]], AUTH[CODES[code]]
    row = {"No.": code, "Customer message": a["customer MESSAGE in this language"], R.NATURAL: "Y", "Type": "Hausa", R.MIXING: "—"}
    if a["language"] == "CS":
        row.update({"Type": "Hausa–English mix", R.MIXING: "Y"})
    for f, col in R.COLS.items():
        row[col] = k[f]
    if str(k["action"]).upper() == "UNRESOLVED":
        row[R.COLS["action"]] = "unclear"
    if str(k["action"]) in ("info_query", "none"):
        row.update({R.COLS["beneficiary"]: "n/a", R.COLS["destination"]: "n/a", R.COLS["source"]: "n/a", R.COLS["amount"]: None})
    return row


def _write(path, prefix, edit=None, only=None):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Label here"
    ws.append(HEAD)
    for code in [c for c in CODES if c.startswith(prefix)]:
        row = _perfect(code)
        if only is not None and code not in only:
            row = {k: row[k] for k in ("No.", "Customer message", "Type")}
        if edit and code in edit:
            row.update(edit[code])
        ws.append([row.get(h) for h in HEAD])
    wb.save(path)


def _code(prefix, card_set, pred=lambda k: True, n=0):
    return [c for c, i in CODES.items() if c.startswith(prefix) and str(AUTH[i]["set"]) == card_set and pred(KEY[i])][n]


def _ev(t):
    return R.evaluate_readers(t, prj003.CODE_MAP, prj003.MESSAGES)


def _fails(fn, text):
    try:
        fn()
    except ValueError as e:
        assert text in str(e), (text, str(e))
        return
    raise AssertionError(f"should have stopped: {text}")


def _res(t, rows):
    with open(t / "resolutions.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=R.RES_COLS)
        w.writeheader()
        w.writerows(rows)


def test_perfect_readers():
    with tempfile.TemporaryDirectory() as d:
        t = Path(d)
        _write(t / "Hausa.xlsx", "HS")
        _write(t / "Pidgin.xlsx", "PS")
        rep = _ev(t)
        assert all(i["rows_done"] == i["matched"] == 96 and not i["format_problems"] for i in rep["languages"].values()), rep["languages"]
        dev, ev = R.build_items(rep, "dev"), R.build_items(rep, "eval")
        assert len(dev) == 72 and len(ev) == 360, (len(dev), len(ev))
        assert sum(v["check"] == "ok" for v in dev.values()) == 72 and sum(v["check"] == "ok" for v in ev.values()) == 120
        assert sum(v["check"] == "not_sampled" for v in ev.values()) == 240
    print("[PASS] one reader per language: 96+96 rows accepted; 72 development and 360 main-study messages exported; unsampled ones marked")


def test_dev_first_while_reading_continues():
    with tempfile.TemporaryDirectory() as d:
        t = Path(d)
        for f, p in (("Hausa.xlsx", "HS"), ("Pidgin.xlsx", "PS")):
            _write(t / f, p, only=[c for c, i in CODES.items() if c.startswith(p) and str(AUTH[i]["set"]) == "dev"])
        rep = _ev(t)
        assert len(R.build_items(rep, "dev")) == 72
        _fails(lambda: R.build_items(rep, "eval"), "120 unread")
    print("[PASS] the first 36 rows are enough for Run 0; the main-study file is refused until all rows are read")


def test_mismatch_and_resolutions():
    c = _code("HS", "eval", lambda k: k["handling"] == "execute" and k["action"] == "transfer")
    iid = CODES[c]
    with tempfile.TemporaryDirectory() as d:
        t = Path(d)
        _write(t / "Hausa.xlsx", "HS", edit={c: {R.COLS["amount"]: 1}})
        _write(t / "Pidgin.xlsx", "PS")
        rep = _ev(t)
        assert [o["code"] for o in rep["open"]] == [c] and "amount" in rep["open"][0]["problem"]
        _fails(lambda: R.build_items(rep, "eval"), "1 undecided")
        _res(t, [{"item_id": iid, "cause": "message_fault", "new_text": "SABO"}])
        _fails(lambda: R.build_items(_ev(t), "eval"), "undecided")
        _res(t, [{"item_id": iid, "cause": "message_fault", "new_text": "SABO", "rechecked_by_reader": "Y"}])
        rep = _ev(t)
        it = R.build_items(rep, "eval")[iid]
        assert it["text"] == "SABO" and it["check"] == "ok_rewritten" and rep["faults_main_study"] == {"HA": 1, "PCM": 0}
        _res(t, [{"item_id": iid, "cause": "reader_slip"}])
        rep = _ev(t)
        assert R.build_items(rep, "eval")[iid]["check"] == "ok_reader_slip" and rep["faults_main_study"]["HA"] == 0
        _res(t, [{"item_id": iid, "cause": "maybe"}])
        _fails(lambda: _ev(t), "cause must be")
    print("[PASS] a difference stops the export until Mahmud decides; rewritten messages need a re-read; faults are counted")


def test_card_kept():
    c = _code("HS", "dev", lambda k: k["handling"] == "execute" and k["action"] == "transfer")
    m = [x for x, i in CODES.items() if x.startswith("HS") and AUTH[i]["language"] == "CS" and str(AUTH[i]["set"]) == "dev"][0]
    with tempfile.TemporaryDirectory() as d:
        t = Path(d)
        _write(t / "Pidgin.xlsx", "PS")
        _write(t / "Hausa.xlsx", "HS", edit={c: {R.COLS["amount"]: 1}})
        _res(t, [{"item_id": CODES[c], "cause": "card_kept"}])
        _fails(lambda: _ev(t), "needs a note")
        _res(t, [{"item_id": CODES[c], "cause": "card_kept", "note": "history not shown"}])
        rep = _ev(t)
        it = R.build_items(rep, "dev")[CODES[c]]
        assert it["check"] == "ok_card_kept" and it["text"] == str(AUTH[CODES[c]]["customer MESSAGE in this language"]).strip()
        assert rep["faults_main_study"] == {"HA": 0, "PCM": 0}
        _write(t / "Hausa.xlsx", "HS", edit={c: {R.NATURAL: "N", R.NOTES: "x"}})
        _fails(lambda: R.build_items(_ev(t), "dev"), "1 undecided")
        _write(t / "Hausa.xlsx", "HS", edit={m: {R.MIXING: "N", R.NOTES: "x"}})
        _res(t, [{"item_id": CODES[m], "cause": "card_kept", "note": "history not shown"}])
        _fails(lambda: R.build_items(_ev(t), "dev"), "1 undecided")
        _res(t, [{"item_id": CODES[m], "cause": "card_kept", "note": "other reader confirmed the mixing"}])
        assert len(R.build_items(_ev(t), "dev")) == 72
    print("[PASS] card_kept keeps card and message, needs a reason, and cannot hide a not-natural or unexplained mixing mark")


def test_fault_limit():
    cs = [_code("PS", "eval", n=i) for i in range(6)]
    with tempfile.TemporaryDirectory() as d:
        t = Path(d)
        _write(t / "Hausa.xlsx", "HS")
        _write(t / "Pidgin.xlsx", "PS", edit={c: {R.NATURAL: "N", R.NOTES: "x"} for c in cs})
        _res(t, [{"item_id": CODES[c], "cause": "message_fault", "new_text": "new", "rechecked_by_reader": "Y"} for c in cs])
        rep = _ev(t)
        _fails(lambda: R.build_items(rep, "eval"), "limit 6")
        assert len(R.build_items(rep, "eval", extra_check_done=("PCM",))) == 360
        _write(t / "Pidgin.xlsx", "PS", edit={c: {R.NATURAL: "N", R.NOTES: "x"} for c in cs[:5]})
        _res(t, [{"item_id": CODES[c], "cause": "message_fault", "new_text": "new", "rechecked_by_reader": "Y"} for c in cs[:5]])
        assert len(R.build_items(_ev(t), "eval")) == 360  # five is under the limit
    print("[PASS] 6 faulty main-study messages in a language block the export until the other 120 are read")


def test_format_rules_and_wrong_files():
    c = _code("HS", "dev", lambda k: k["action"] == "transfer" and k["beneficiary"] == "musa_garba")
    good = _perfect(c)
    assert R.format_problems(good) == []
    for edit, text in (({R.COLS["source"]: "n/a"}, "SAV or CUR"), ({R.COLS["handling"]: None}, "blank"), ({R.NATURAL: "N"}, "needs a note"),
                       ({R.COLS["destination"]: "new_account"}, "one account"), ({R.COLS["beneficiary"]: "aisha_yusuf"}, "two accounts")):
        assert any(text in p for p in R.format_problems({**good, **edit})), (edit, R.format_problems({**good, **edit}))
    with tempfile.TemporaryDirectory() as d:
        t = Path(d)
        _write(t / "Hausa.xlsx", "PS")
        _write(t / "Pidgin.xlsx", "PS")
        _fails(lambda: _ev(t), "do not match")
        _write(t / "Hausa.xlsx", "HS", edit={c: {"Customer message": "changed"}})
        _fails(lambda: _ev(t), "message differs")
    print("[PASS] blanks and rule errors found without looking at the key; swapped files and edited messages are refused")


def test_second_reader_agreement():
    c = _code("PS", "dev")
    with tempfile.TemporaryDirectory() as d:
        t = Path(d)
        _write(t / "Hausa.xlsx", "HS")
        _write(t / "Pidgin.xlsx", "PS")
        _write(t / "Pidgin_second.xlsx", "PS", edit={c: {R.COLS["amount"]: 1}})
        ag = _ev(t)["languages"]["PCM"]["agreement"]
        assert ag["rows_read_by_both"] == 96 and ag["action"]["raw"] == 1.0 and ag["amount"]["raw"] == round(95 / 96, 4)
    print("[PASS] an optional second reader adds an agreement score and changes nothing else")



def test_two_readers_both_complete():
    # Reader B differs from the card on one HS eval row; with both second files complete, that row must be checked.
    c = _code("HS", "eval", lambda k: k["handling"] == "execute" and k["action"] == "transfer")
    with tempfile.TemporaryDirectory() as d:
        t = Path(d)
        _write(t / "Hausa.xlsx", "HS")
        _write(t / "Pidgin.xlsx", "PS")
        _write(t / "Hausa_second.xlsx", "HS", edit={c: {R.COLS["amount"]: 1}})
        _write(t / "Pidgin_second.xlsx", "PS")
        rep = _ev(t)
        assert rep["two_readers_used_for_inclusion"] is True
        assert rep["languages"]["HA"]["second_reader"] == "used for inclusion"
        assert [o["code"] for o in rep["open"]] == [c] and "reader B" in rep["open"][0]["problem"]
        _fails(lambda: R.build_items(rep, "eval"), "1 undecided")
    print("[PASS] two readers per language: a row where EITHER reader differs from the card is held for a decision")


def test_two_readers_incomplete_not_used_for_inclusion():
    # A second file present but not complete -> second reader is agreement-only; the main reader alone decides.
    c = _code("HS", "eval", lambda k: k["handling"] == "execute" and k["action"] == "transfer")
    dev_ps = [x for x, i in CODES.items() if x.startswith("PS") and str(AUTH[i]["set"]) == "dev"]
    with tempfile.TemporaryDirectory() as d:
        t = Path(d)
        _write(t / "Hausa.xlsx", "HS")
        _write(t / "Pidgin.xlsx", "PS")
        _write(t / "Hausa_second.xlsx", "HS", edit={c: {R.COLS["amount"]: 1}})
        _write(t / "Pidgin_second.xlsx", "PS", only=dev_ps)   # second Pidgin reader not finished
        rep = _ev(t)
        assert rep["two_readers_used_for_inclusion"] is False
        assert rep["open"] == [] and rep["languages"]["HA"]["second_reader"] == "agreement only"
        assert len(R.build_items(rep, "eval")) == 360
    print("[PASS] second-reader answers are not used for inclusion until BOTH languages' second readers are complete")


if __name__ == "__main__":
    for _n, _f in list(globals().items()):
        if _n.startswith("test_"):
            _f()
    print("ALL READER IMPORT CHECKS PASSED.")
