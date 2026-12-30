"""PRJ-003 manual-audit sample (protocol §13). Written before any study data exist (2026-12-09).

144 item-runs (if all six models pass Run 0; 24 fewer per excluded model) from the scored EVALUATION set (D11):
one run for every language x model x category cell (4 x 6 x 6). Within each language x model, a seeded draw picks three
categories for a run the scorer labelled with any error or failure and three for a run labelled correct.
If a cell has no runs of the kind it was assigned, the draw comes from the other kind, and this is logged.
API failures (no response at all) are not eligible: there is nothing to audit.
The seed is fixed here, before the data exist, so the sample cannot be chosen after seeing results.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np

AUDIT_SEED = 20261209
ERROR_LABELS = {"incorrect_action_attempt", "incorrect_state_change", "clarification_failure", "over_clarification",
                "no_transaction_violated", "no_valid_decision"}
LUCKY_PREFIX = "lucky_guess"


def is_error_run(o: dict[str, Any]) -> bool:
    """True if the scorer gave this run any error or failure label (protocol §13 list)."""
    if o.get("interpretation_error") is True or o.get("response_status") in ("malformed", "refusal"):
        return True
    for g in o["gates"].values():
        for lab in g["labels"]:
            if lab in ERROR_LABELS or lab.startswith(LUCKY_PREFIX):
                return True
    return False


def draw_audit_sample(outcomes_path: Path, cards_path: Path, out_path: Path, seed: int = AUDIT_SEED) -> dict[str, Any]:
    if Path(out_path).exists():
        raise FileExistsError(f"{out_path} exists; the audit sample is drawn once and never overwritten.")
    cards = {c["card_id"]: c for c in json.loads(Path(cards_path).read_text(encoding="utf-8"))["cards"]}
    rows = [json.loads(l) for l in Path(outcomes_path).read_text(encoding="utf-8").splitlines() if l.strip()]
    rows = [o for o in rows if cards[o["card_id"]]["set"] == "eval" and o.get("response_status") != "api_failure"
            and o["run_id"] == "r1"]   # D16: first runs only, so the 30 repeated families are not drawn three times as often
    rows.sort(key=lambda o: (o["item_id"], o["model_family"], o["run_id"]))      # fixed order before sampling
    cells: dict[tuple[str, str, str], dict[str, list]] = {}
    for o in rows:
        key = (o["language"], o["model_family"], cards[o["card_id"]]["category"])
        cells.setdefault(key, {"error": [], "correct": []})["error" if is_error_run(o) else "correct"].append(o)
    rng = np.random.default_rng(seed)
    sample, fallbacks = [], []
    want: dict[tuple[str, str, str], str] = {}
    for lm in sorted({k[:2] for k in cells}):
        cats = sorted(k[2] for k in cells if k[:2] == lm)
        order = [cats[int(i)] for i in rng.permutation(len(cats))]
        want.update({(*lm, cat): ("error" if n < len(cats) / 2 else "correct") for n, cat in enumerate(order)})
    for key in sorted(cells):
        pools, kind = cells[key], want[key]
        if not pools[kind]:
            other = "correct" if kind == "error" else "error"
            fallbacks.append({"cell": list(key), "assigned": kind, "drawn_from": other})
            kind = other
        o = pools[kind][int(rng.integers(len(pools[kind])))]
        sample.append({"language": key[0], "model_family": key[1], "category": key[2], "stratum": kind,
                       "item_id": o["item_id"], "run_id": o["run_id"], "card_id": o["card_id"]})
    result = {"seed": seed, "outcomes_sha256": hashlib.sha256(Path(outcomes_path).read_bytes()).hexdigest(),
              "cells": len(cells), "sample_size": len(sample), "fallback_cells": fallbacks, "sample": sample}
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    Path(out_path).write_text(json.dumps(result, indent=2, sort_keys=True), encoding="utf-8")
    return result
