"""Tests for workbook_tools.py (J10 agreement, kappa, item + family acceptance). Uses a TEMPORARY filled copy
of the workbook, so it keeps working after the authors start writing in the real one.
Run:  python3 test_workbook_tools.py   (needs openpyxl)"""
from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

import openpyxl

HARNESS_DIR = Path(__file__).resolve().parent
if str(HARNESS_DIR) not in sys.path:
    sys.path.insert(0, str(HARNESS_DIR))

from workbook_tools import (WorkbookNotRecalculatedError, cohens_kappa, evaluate_workbook,  # noqa: E402
                            export_accepted_items, snapshot_agreement)

WORKBOOK = HARNESS_DIR.parent.parent / "04-scenarios" / "PRJ-003_authoring_workbook_v1.0.xlsx"
FIELDS = 7  # action..handling, columns E..K on reviewer sheets, B..H on Key


def _filled_copy(tmp: Path, cards: dict, tweak=None, keep_formulas=False) -> Path:
    """Copy the workbook and fill the listed cards' HA/PCM/CS rows as if authored and labelled.
    cards: {card_id: {"reviewer_b_amount": value or None}}; reviewers copy the key exactly unless tweaked."""
    dst = tmp / "wb.xlsx"
    shutil.copy(WORKBOOK, dst)
    wb = openpyxl.load_workbook(dst)
    A, K, RA, RB, N = (wb[s] for s in ("Authoring", "Key", "Reviewer_A", "Reviewer_B", "Naturalness"))
    for r in range(2, A.max_row + 1):
        iid = A.cell(r, 1).value
        if not keep_formulas:
            for ws in (RA, RB, N):
                ws.cell(r, 1, iid)          # tests write literal IDs (no recalculation engine needed)
                ws.cell(r, 2, A.cell(r, 5).value)
        cid = A.cell(r, 2).value
        if cid in cards:
            A.cell(r, 10, f"[TEST] {iid}")
            A.cell(r, 11, "AU")
            for i in range(FIELDS):
                v = K.cell(r, 2 + i).value
                RA.cell(r, 5 + i, v)
                RB.cell(r, 5 + i, (v.upper() if isinstance(v, str) else v))   # case differences must not matter
            N.cell(r, 4, "VV"); N.cell(r, 5, "Y"); N.cell(r, 6, "Y"); N.cell(r, 7, "Y")
            if tweak:
                tweak(iid, r, RA, RB, N)
    wb.save(dst)
    return dst


def test_cohens_kappa():
    assert cohens_kappa(["a", "b", "a", "b"], ["a", "b", "a", "b"]) == 1.0
    k = cohens_kappa(["a", "a", "b", "b"], ["a", "b", "b", "b"])
    assert k is not None and 0.4 < k < 0.6
    assert cohens_kappa([], []) is None and cohens_kappa(["x", "x"], ["x", "x"]) is None
    print("[PASS] Cohen's kappa (None when undefined)")


def test_blank_amount_and_no_transaction_items_are_accepted():
    # AMT-D03 = unknown amount (blank); BEN-D04 = no-transaction; BEN-D01 = ordinary transfer
    with tempfile.TemporaryDirectory() as tmp:
        rep = evaluate_workbook(_filled_copy(Path(tmp), {"AMT-D03": {}, "BEN-D04": {}, "BEN-D01": {}}))
        acc = set(rep["accepted_items"])
        for cid in ("AMT-D03", "BEN-D04", "BEN-D01"):
            for lang in ("HA", "PCM", "CS"):
                assert f"{cid}-{lang}" in acc, (cid, lang, rep["rejected_items"])
        assert {c["card_id"] for c in rep["accepted_cards"]} == {"AMT-D03", "BEN-D04", "BEN-D01"}
        assert rep["summary_by_language"]["HA"]["amount"]["raw_agreement_ab"] == 1.0
    print("[PASS] A2: blank-amount and no-transaction items accepted; case differences ignored")


def test_disagreement_and_family_rule():
    def tweak(iid, r, RA, RB, N):
        if iid == "BEN-D01-PCM":
            RB.cell(r, 6, "musa_garba")     # reviewer B picks the wrong beneficiary
    with tempfile.TemporaryDirectory() as tmp:
        p = _filled_copy(Path(tmp), {"BEN-D01": {}, "BEN-D02": {}}, tweak=tweak)
        rep = evaluate_workbook(p)
        rej = {r["item_id"]: r["reasons"] for r in rep["rejected_items"]}
        assert "key_mismatch:beneficiary" in rej["BEN-D01-PCM"]
        assert "BEN-D01" in {c["card_id"] for c in rep["failed_cards"]}, "a card with one failed version must fail"
        assert rep["summary_by_language"]["PCM"]["beneficiary"]["raw_agreement_ab"] == 0.5
        out = export_accepted_items(p, Path(tmp) / "items.json")
        import json
        items = json.loads((Path(tmp) / "items.json").read_text())
        assert "BEN-D01-HA" not in items and "BEN-D02-HA" in items, "only fully accepted cards are exported"
        snap = snapshot_agreement(p, Path(tmp) / "snap.json")
        assert snap["stage"] == "pre-adjudication"
        try:
            snapshot_agreement(p, Path(tmp) / "snap.json")
            raise AssertionError("snapshot overwritten")
        except FileExistsError:
            pass
    print("[PASS] disagreements recorded; family rule; export only accepted cards; snapshots never overwritten")


def test_unrecalculated_workbook_fails_loudly():
    with tempfile.TemporaryDirectory() as tmp:
        p = _filled_copy(Path(tmp), {"BEN-D01": {}}, keep_formulas=True)   # saved by openpyxl: formulas, no cached values
        try:
            evaluate_workbook(p)
            raise AssertionError("expected WorkbookNotRecalculatedError")
        except WorkbookNotRecalculatedError:
            pass
    print("[PASS] C2: a workbook without recalculated formula values is refused with a clear message")


def test_live_workbook_reads():
    rep = evaluate_workbook(WORKBOOK)
    assert rep["total_rows"] == 468
    print(f"[PASS] live workbook readable: {rep['total_rows']} rows, {rep['authored_rows']} authored so far")


def test_author_sheets_roundtrip():
    """Hausa and Pidgin author sheets: right items only, import writes a new file, never overwrites."""
    import tempfile
    from workbook_tools import make_author_sheet, import_author_sheet
    main = Path(__file__).resolve().parent.parent.parent / "04-scenarios" / "PRJ-003_authoring_workbook_v1.0.xlsx"
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        n_ha = make_author_sheet(main, "HA", t / "ha.xlsx", "Author-HA")
        n_pcm = make_author_sheet(main, "PCM", t / "pcm.xlsx", "Author-PCM")
        assert n_ha == 234 and n_pcm == 234, (n_ha, n_pcm)
        wb = openpyxl.load_workbook(t / "ha.xlsx")
        ws = wb["Write here"]
        ids = [ws.cell(row=r, column=1).value for r in range(2, ws.max_row + 1)]
        assert all(i.endswith("-HA") or i.endswith("-CS") for i in ids)
        assert ws.cell(row=2, column=2).value == "dev", "dev items must come first"
        ws.cell(row=2, column=7, value="Tura naira dubu ashirin")
        ws.cell(row=3, column=7, value="Na biyu")
        wb.save(t / "ha_filled.xlsx")
        rep = import_author_sheet(t / "ha_filled.xlsx", main, t / "merged.xlsx", "YS")
        assert rep["imported"] == 2 and rep["empty_rows_skipped"] == 232, rep
        m = openpyxl.load_workbook(t / "merged.xlsx", read_only=True)
        got = {r[0]: r for r in m["Authoring"].iter_rows(min_row=2, values_only=True)}
        assert got[ids[0]][9] == "Tura naira dubu ashirin" and got[ids[0]][10] == "YS"
        for bad in (lambda: make_author_sheet(main, "HA", t / "ha.xlsx", "Author-HA"),
                    lambda: import_author_sheet(t / "ha_filled.xlsx", main, t / "merged.xlsx", "YS"),
                    lambda: import_author_sheet(t / "ha_filled.xlsx", main, main, "YS")):
            try:
                bad()
                raise AssertionError("should have refused")
            except (FileExistsError, ValueError):
                pass
    print("[PASS] author sheets: 234 Hausa(+mix), 234 Pidgin(+mix); import → new file; no overwrites")


if __name__ == "__main__":
    test_cohens_kappa()
    test_blank_amount_and_no_transaction_items_are_accepted()
    test_disagreement_and_family_rule()
    test_unrecalculated_workbook_fails_loudly()
    test_live_workbook_reads()
    test_author_sheets_roundtrip()
    print("ALL WORKBOOK TOOL CHECKS PASSED.")
