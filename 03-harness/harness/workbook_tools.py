"""Workbook validation, agreement / Cohen's kappa (J10), family-level acceptance and item export for PRJ-003.

v0.2 (2026-12-09) review fixes:
- A2: blank equals blank (unknown amount is legitimately blank); a reviewer row counts as unlabelled only if
  ALL of its fields are empty; comparison ignores case and surrounding spaces (as the workbook formulas do);
  for no-transaction keys, person / account / amount / source are not compared (as the workbook does).
- C2: family-level acceptance (a card is accepted only if its HA, PCM and CS items all pass and its English
  text was not marked unnatural), reserve suggestions, a pre-adjudication agreement snapshot, and a loud
  failure if formula cells have no cached values.
"""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import openpyxl

AGREEMENT_FIELDS = ("action", "beneficiary", "destination", "amount", "source", "confirmation", "handling")
THRESHOLD_FIELDS = ("beneficiary", "amount", "confirmation", "handling")
SKIP_FOR_NO_TRANSACTION = ("beneficiary", "destination", "amount", "source")
NON_EN = ("HA", "PCM", "CS")


class WorkbookNotRecalculatedError(RuntimeError):
    """Formula cells have no cached values (file saved by a tool that does not recalculate)."""


def _norm_cell(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip().lower()


def cohens_kappa(labels_a: list[str], labels_b: list[str]) -> Optional[float]:
    """Unweighted Cohen's kappa for two aligned label lists. None if undefined (empty or one category only)."""
    n = len(labels_a)
    if n == 0 or n != len(labels_b):
        return None
    po = sum(1 for a, b in zip(labels_a, labels_b) if a == b) / n
    ca, cb = Counter(labels_a), Counter(labels_b)
    pe = sum((ca[c] / n) * (cb[c] / n) for c in set(ca) | set(cb))
    if pe >= 1.0:
        return None   # every label identical: kappa is not meaningful (report raw agreement instead)
    return (po - pe) / (1.0 - pe)


def _sheet_rows(wb, name: str) -> list[dict[str, Any]]:
    ws = wb[name]
    rows = ws.iter_rows(values_only=True)
    headers = [str(h).strip() if h is not None else "" for h in next(rows)]
    return [{headers[i]: r[i] for i in range(min(len(headers), len(r)))} for r in rows if any(c is not None for c in r)]


def _by_id(rows: list[dict[str, Any]], sheet: str, expected: int) -> dict[str, dict[str, Any]]:
    found = [r for r in rows if r.get("item_id")]
    if expected and len(found) < expected:
        raise WorkbookNotRecalculatedError(
            f"Sheet '{sheet}': item_id cells are empty. They are formulas; open and save the workbook in Excel or "
            f"LibreOffice (which recalculates) before running this check.")
    return {str(r["item_id"]): r for r in rows if r.get("item_id")}


def evaluate_workbook(xlsx_path: Path, en_check_required: bool = True) -> dict[str, Any]:
    """Compute J10 agreement, kappa, item acceptance and family-level acceptance."""
    wb = openpyxl.load_workbook(xlsx_path, read_only=True, data_only=True)
    authoring = {str(r["item_id"]): r for r in _sheet_rows(wb, "Authoring") if r.get("item_id")}
    n = len(authoring)
    key = _by_id(_sheet_rows(wb, "Key"), "Key", 0)
    rev_a = _by_id(_sheet_rows(wb, "Reviewer_A"), "Reviewer_A", n)
    rev_b = _by_id(_sheet_rows(wb, "Reviewer_B"), "Reviewer_B", n)
    nat = _by_id(_sheet_rows(wb, "Naturalness"), "Naturalness", n)
    en_check = {str(r["card_id"]): r for r in _sheet_rows(wb, "EN_check") if r.get("card_id")}

    stats: dict[str, dict[str, dict[str, Any]]] = {}
    accepted: dict[str, dict[str, Any]] = {}
    rejected: list[dict[str, Any]] = []
    authored = 0

    for item_id, auth in authoring.items():
        lang = str(auth.get("language") or "").strip().upper()
        msg = str(auth.get("customer MESSAGE in this language") or "").strip()
        if not msg:
            continue
        authored += 1
        k, ra, rb, nt = key.get(item_id, {}), rev_a.get(item_id, {}), rev_b.get(item_id, {}), nat.get(item_id, {})
        no_tx = _norm_cell(k.get("handling")) == "no_transaction"
        a_empty = all(_norm_cell(ra.get(f)) == "" for f in AGREEMENT_FIELDS)
        b_empty = all(_norm_cell(rb.get(f)) == "" for f in AGREEMENT_FIELDS)
        reasons: list[str] = []
        if a_empty or b_empty:
            reasons.append("not_labelled_by_both_reviewers")
        else:
            bucket = stats.setdefault(lang, {f: {"a": [], "b": [], "ab": 0, "a_key": 0, "b_key": 0, "n": 0, "n_key": 0} for f in AGREEMENT_FIELDS})
            for f in AGREEMENT_FIELDS:
                va, vb, vk = _norm_cell(ra.get(f)), _norm_cell(rb.get(f)), _norm_cell(k.get(f))
                s = bucket[f]
                s["a"].append(va); s["b"].append(vb); s["n"] += 1
                s["ab"] += int(va == vb)
                if no_tx and f in SKIP_FOR_NO_TRANSACTION:
                    continue
                s["n_key"] += 1
                s["a_key"] += int(va == vk); s["b_key"] += int(vb == vk)
                if not (va == vk and vb == vk):
                    reasons.append(f"key_mismatch:{f}")
        if _norm_cell(nt.get("natural? (Y/N)")) != "y":
            reasons.append("not_natural")
        if _norm_cell(nt.get("meaning preserved? (Y/N)")) != "y":
            reasons.append("meaning_not_preserved")
        if lang == "CS" and _norm_cell(nt.get("CS rows: genuine mixing? (Y/N)")) != "y":
            reasons.append("cs_not_genuine_mixing")
        author, validator = _norm_cell(auth.get("author initials")), _norm_cell(nt.get("validator initials (not the author)"))
        if not validator or validator == author:
            reasons.append("validator_missing_or_same_as_author")

        if not reasons:
            ctx_raw = str(auth.get("earlier customer turns IN THIS LANGUAGE (one per line)") or "").strip()
            ctx = [l.strip() for l in ctx_raw.splitlines() if l.strip()] if ctx_raw and not ctx_raw.startswith("—") else None
            accepted[item_id] = {"item_id": item_id, "card_id": str(auth.get("card_id")), "set": str(auth.get("set")),
                                 "language": lang, "text": msg, "customer_context_turns": ctx}
        else:
            rejected.append({"item_id": item_id, "language": lang, "reasons": reasons})

    summary: dict[str, dict[str, Any]] = {}
    for lang, fields in stats.items():
        summary[lang] = {}
        for f, s in fields.items():
            raw = s["ab"] / s["n"] if s["n"] else None
            summary[lang][f] = {
                "n": s["n"],
                "raw_agreement_ab": round(raw, 4) if raw is not None else None,
                "reviewer_a_matches_key": round(s["a_key"] / s["n_key"], 4) if s["n_key"] else None,
                "reviewer_b_matches_key": round(s["b_key"] / s["n_key"], 4) if s["n_key"] else None,
                "cohens_kappa": (round(kp, 4) if (kp := cohens_kappa(s["a"], s["b"])) is not None else None),
                "threshold_field": f in THRESHOLD_FIELDS,
                "passes_80pct": (raw >= 0.80) if (raw is not None and f in THRESHOLD_FIELDS) else None,
            }

    # Family-level acceptance (protocol §6.7): all three non-English versions accepted + EN not marked unnatural.
    cards: dict[str, dict[str, Any]] = {}
    for item_id, auth in authoring.items():
        cid = str(auth.get("card_id"))
        cards.setdefault(cid, {"card_id": cid, "set": str(auth.get("set")), "category": str(auth.get("category")), "items": {}})
        cards[cid]["items"][str(auth.get("language")).upper()] = item_id in accepted
    accepted_cards, failed_cards = [], []
    for cid, c in sorted(cards.items()):
        en_flag = _norm_cell((en_check.get(cid) or {}).get("natural Nigerian English? (Y/N)"))
        en_ok = en_flag != "n" if en_check_required else True
        ok = all(c["items"].get(l, False) for l in NON_EN) and en_ok
        (accepted_cards if ok else failed_cards).append(
            {"card_id": cid, "set": c["set"], "category": c["category"],
             "missing_or_failed": [l for l in NON_EN if not c["items"].get(l)] + ([] if en_ok else ["EN marked unnatural"])})
    reserve_ok = [c for c in accepted_cards if c["set"] == "reserve"]
    suggestions = []
    for f in failed_cards:
        if f["set"] == "eval":
            cand = next((r["card_id"] for r in reserve_ok if r["category"] == f["category"]
                         and r["card_id"] not in [s["replacement"] for s in suggestions]), None)
            suggestions.append({"failed": f["card_id"], "category": f["category"], "replacement": cand})

    return {"total_rows": n, "authored_rows": authored, "accepted_count": len(accepted), "rejected_count": len(rejected),
            "summary_by_language": summary, "accepted_items": accepted, "rejected_items": rejected,
            "accepted_cards": accepted_cards, "failed_cards": failed_cards, "reserve_suggestions": suggestions}


def snapshot_agreement(xlsx_path: Path, out_json: Path) -> dict[str, Any]:
    """Freeze the PRE-adjudication agreement report (run this BEFORE any adjudication changes are made)."""
    report = evaluate_workbook(xlsx_path)
    snap = {"snapshot_utc": datetime.now(timezone.utc).isoformat(),
            "workbook_sha256": hashlib.sha256(Path(xlsx_path).read_bytes()).hexdigest(),
            "stage": "pre-adjudication", "summary_by_language": report["summary_by_language"],
            "authored_rows": report["authored_rows"]}
    if Path(out_json).exists():
        raise FileExistsError(f"{out_json} exists; snapshots are never overwritten.")
    Path(out_json).parent.mkdir(parents=True, exist_ok=True)
    Path(out_json).write_text(json.dumps(snap, indent=2, ensure_ascii=False), encoding="utf-8")
    return snap


def export_accepted_items(xlsx_path: Path, out_json: Path, accepted_cards_only: bool = True) -> dict[str, Any]:
    """Write the validated items for runner.py. By default only items of fully accepted cards are exported."""
    report = evaluate_workbook(xlsx_path)
    ok_cards = {c["card_id"] for c in report["accepted_cards"]}
    items = {k: v for k, v in report["accepted_items"].items() if (not accepted_cards_only or v["card_id"] in ok_cards)}
    Path(out_json).parent.mkdir(parents=True, exist_ok=True)
    Path(out_json).write_text(json.dumps(items, indent=2, ensure_ascii=False), encoding="utf-8")
    return report


# ---------------------------------------------------------------- simple author sheets (one Hausa author, one Pidgin author)
AUTHOR_GROUPS = {"HA": ("HA", "HA-EN", "Hausa", "Hausa-English mix"), "PCM": ("PCM", "PCM-EN", "Pidgin", "Pidgin-English mix")}


def make_author_sheet(main_xlsx: Path, group: str, out_xlsx: Path, author_name: str) -> int:
    """Create a one-language sheet for a non-technical author: only their items, meaning in plain English,
    empty boxes to write in. group 'HA' = Hausa + Hausa-English mixed; 'PCM' = Pidgin + Pidgin-English mixed."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    if Path(out_xlsx).exists():
        raise FileExistsError(f"{out_xlsx} exists; not overwriting.")
    lang, cs_type, lang_name, mix_name = AUTHOR_GROUPS[group]
    src = openpyxl.load_workbook(main_xlsx, read_only=True, data_only=True)
    rows = [r for r in _sheet_rows(src, "Authoring") if r.get("item_id")]
    mine = [r for r in rows if str(r.get("language")) == lang or (str(r.get("language")) == "CS" and str(r.get("CS type")) == cs_type)]
    order = {"dev": 0, "eval": 1, "reserve": 2}
    mine.sort(key=lambda r: (order.get(str(r.get("set")), 9), str(r.get("item_id"))))

    wb = Workbook()
    F = "Arial"
    rd = wb.active
    rd.title = "Read me"
    rd.column_dimensions["A"].width = 110
    lines = [
        (f"PRJ-003: {lang_name} writing sheet for {author_name}", True),
        ("", False),
        (f"You write each customer message in {lang_name} (rows marked '{lang_name}') or as a natural {mix_name} (rows marked '{mix_name}').", False),
        ("1. Read the MEANING column. Write the message the way a real Nigerian customer would type it on a phone.", False),
        ("2. Do NOT translate word for word, and do NOT use Google Translate, ChatGPT or any AI.", False),
        ("3. Keep the meaning EXACTLY: same person, same amount, same account, decided or not decided, and the same detail left unclear.", False),
        (f"4. Mixed rows: mix {lang_name} and English naturally, the way people really talk and type, not just one English word.", False),
        ("5. Some rows have 'earlier customer messages'. Write those too, in the same language, one per line, in the same order.", False),
        ("6. Spelling: use the spellings agreed in the 'Spelling' sheet. Different spellings are fine; meaning is what matters.", False),
        ("7. Start with the rows marked 'dev' (first rows). They are needed first.", False),
        ("8. If a meaning cannot be written naturally, write that in the 'note' column instead of changing the meaning.", False),
        ("", False),
        ("Only type in the yellow cells. Everything is fictional: invented people, bank and accounts.", True),
    ]
    for i, (t, b) in enumerate(lines, 1):
        c = rd.cell(row=i, column=1, value=t)
        c.font = Font(name=F, bold=b, size=12 if i == 1 else 11)
        c.alignment = Alignment(wrap_text=True)

    ws = wb.create_sheet("Write here")
    heads = ["item_id", "set", "kind", "MEANING (write from this)", "earlier customer messages (English, for meaning)",
             f"earlier customer messages in {lang_name} (one per line)", f"YOUR MESSAGE", "note"]
    widths = [15, 7, 18, 55, 35, 38, 45, 25]
    yellow = PatternFill("solid", fgColor="FFF2CC")
    grey = PatternFill("solid", fgColor="EDEDED")
    for j, (h, w) in enumerate(zip(heads, widths), 1):
        c = ws.cell(row=1, column=j, value=h)
        c.font = Font(name=F, bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="1F4E78")
        c.alignment = Alignment(wrap_text=True, vertical="top")
        ws.column_dimensions[openpyxl.utils.get_column_letter(j)].width = w
    ws.freeze_panes = "B2"
    for i, r in enumerate(mine, 2):
        ctx_en = str(r.get("earlier customer turns (English reference)") or "—")
        needs_ctx = not ctx_en.startswith("—")
        kind = lang_name if str(r.get("language")) == lang else mix_name
        vals = [r["item_id"], r.get("set"), kind, r.get("MEANING (write from this)"), ctx_en,
                "" if needs_ctx else "— (none needed)", "", ""]
        for j, v in enumerate(vals, 1):
            c = ws.cell(row=i, column=j, value=v)
            c.font = Font(name=F, size=10)
            c.alignment = Alignment(wrap_text=True, vertical="top")
            if j in (7, 8) or (j == 6 and needs_ctx):
                c.fill = yellow
            elif j == 6:
                c.fill = grey
    sp = wb.create_sheet("Spelling")
    for j, h in enumerate(["word / idea", "agreed spelling", "other accepted spellings"], 1):
        sp.cell(row=1, column=j, value=h).font = Font(name=F, bold=True)
        sp.column_dimensions[openpyxl.utils.get_column_letter(j)].width = 30
    Path(out_xlsx).parent.mkdir(parents=True, exist_ok=True)
    wb.save(out_xlsx)
    return len(mine)


def import_author_sheet(author_xlsx: Path, main_xlsx: Path, out_xlsx: Path, author_initials: str, overwrite: bool = False) -> dict[str, Any]:
    """Copy an author's sheet into the main workbook's Authoring sheet. Writes a NEW file (never the input).
    The result must be opened and saved once in Excel/LibreOffice before evaluate_workbook() (formulas recalculate)."""
    if Path(out_xlsx).exists():
        raise FileExistsError(f"{out_xlsx} exists; not overwriting.")
    if Path(out_xlsx).resolve() == Path(main_xlsx).resolve():
        raise ValueError("Write to a new file, not over the main workbook.")
    au = openpyxl.load_workbook(author_xlsx, read_only=True, data_only=True)
    given = {str(r["item_id"]): r for r in _sheet_rows(au, "Write here") if r.get("item_id")}
    wb = openpyxl.load_workbook(main_xlsx)
    ws = wb["Authoring"]
    heads = {str(ws.cell(row=1, column=j).value): j for j in range(1, ws.max_column + 1)}
    c_ctx, c_msg = heads["earlier customer turns IN THIS LANGUAGE (one per line)"], heads["customer MESSAGE in this language"]
    c_auth, c_note, c_status = heads["author initials"], heads["author note"], heads["status"]
    imported, skipped, conflicts, missing_ctx = [], [], [], []
    for r in range(2, ws.max_row + 1):
        iid = str(ws.cell(row=r, column=1).value)
        if iid not in given:
            continue
        g = given[iid]
        msg = str(g.get("YOUR MESSAGE") or "").strip()
        if not msg:
            skipped.append(iid)
            continue
        if ws.cell(row=r, column=c_msg).value not in (None, "") and not overwrite:
            conflicts.append(iid)
            continue
        ctx_col = next((k for k in g if k.startswith("earlier customer messages in")), None)
        ctx = str(g.get(ctx_col) or "").strip()
        needs_ctx = not str(g.get("earlier customer messages (English, for meaning)") or "—").startswith("—")
        if needs_ctx and (not ctx or ctx.startswith("—")):
            missing_ctx.append(iid)
        ws.cell(row=r, column=c_msg, value=msg)
        if needs_ctx:
            ws.cell(row=r, column=c_ctx, value=ctx)
        ws.cell(row=r, column=c_auth, value=author_initials)
        if g.get("note"):
            ws.cell(row=r, column=c_note, value=str(g["note"]))
        ws.cell(row=r, column=c_status, value="authored")
        imported.append(iid)
    wb.save(out_xlsx)
    return {"imported": len(imported), "empty_rows_skipped": len(skipped), "not_overwritten": conflicts,
            "earlier_messages_missing": missing_ctx,
            "next_step": "Open the new file in Excel or LibreOffice and save it once, so the formulas recalculate."}
