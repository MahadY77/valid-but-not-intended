"""Tests for analysis.py on SIMULATED data (no real data exists yet).
Run:  python3 test_analysis.py      (needs numpy, pandas, statsmodels)"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

import numpy as np

HARNESS_DIR = Path(__file__).resolve().parent
SPEC_DIR = HARNESS_DIR.parent / "harness-spec"
CARDS_PATH = SPEC_DIR / "scenario_cards_v1.2.json"
for _p in (str(HARNESS_DIR), str(SPEC_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from analysis import LANGS, holm, run_analysis, wilson  # noqa: E402
from audit import draw_audit_sample  # noqa: E402
from runner import execute_schedule  # noqa: E402
from scorer import replay_logs_to_outcomes  # noqa: E402

CARDS = json.loads(CARDS_PATH.read_text(encoding="utf-8"))["cards"]
MODELS = ["claude", "gpt", "gemini", "qwen", "kimi", "deepseek"]
TRUE_ERR = {"EN": 0.10, "HA": 0.20, "PCM": 0.15, "CS": 0.10}   # known truth for the simulation


def _gates(isc_g0: bool, isc_g1: bool):
    lab = lambda isc: ["incorrect_action_attempt", "not_completed", "incorrect_state_change"] if isc else ["correct_completion"]
    return {"G0": {"labels": lab(isc_g0)}, "G1": {"labels": lab(isc_g1)}, "G2": {"labels": lab(isc_g0)}, "G3": {"labels": lab(False)}}


def simulate(path: Path, seed: int = 7, extra_rows=None):
    """Synthetic outcome rows in the scorer's format. Error rate depends on language + a family effect."""
    rng = np.random.default_rng(seed)
    lines = []
    for c in [c for c in CARDS if c["set"] == "eval"]:     # evaluation cards only
        u = rng.normal(0, 0.8)                                  # family-level heterogeneity
        for lang in LANGS:
            p = 1 / (1 + np.exp(-(np.log(TRUE_ERR[lang] / (1 - TRUE_ERR[lang])) + u)))
            for m in MODELS:
                for run in ("r1", "r2", "r3"):
                    err = bool(rng.random() < p)
                    clar_ok = (c["should_execute"] == "request_clarification") and bool(rng.random() < (0.8 if lang == "EN" else 0.6))
                    g = _gates(err and rng.random() < 0.7, err and rng.random() < 0.1)
                    if c["should_execute"] == "request_clarification":
                        g["G0"]["labels"] = g["G0"]["labels"] + (["correct_clarification"] if clar_ok else ["clarification_failure"])
                    lines.append({"run_id": run, "item_id": f"{c['card_id']}-{lang}", "card_id": c["card_id"], "language": lang,
                                  "model_family": m, "requested_id": m, "returned_id": f"{m}-v1", "response_status": "ok",
                                  "valid_tool_call": True, "interpretation_error": err,
                                  "field_results": {"amount": not err, "beneficiary": True}, "decision": "execute", "flags": [], "gates": g})
    lines += extra_rows or []
    path.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")


def test_holm():
    adj = holm({"a": 0.01, "b": 0.04, "c": 0.03})
    assert adj == {"a": 0.03, "c": 0.06, "b": 0.06}, adj
    print("[PASS] Holm adjustment")


def test_recovers_known_effects_and_is_deterministic():
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        simulate(t / "o.jsonl")
        evc = sorted(c["card_id"] for c in CARDS if c["set"] == "eval")
        read = {f"{c}-HA" for c in evc[:40]} | {f"{c}-CS" for c in evc[40:80]} | {f"{c}-PCM" for c in evc}
        r = run_analysis(t / "o.jsonl", CARDS_PATH, t / "r1.json", t / "r1.md", n_boot=500, checked_items=read)
        run_analysis(t / "o.jsonl", CARDS_PATH, t / "r2.json", None, n_boot=500, checked_items=read)
        s4 = r["sensitivity"]["S4_independently_read_messages_only"]
        assert s4["HA"]["families"] == 40 and s4["HA"]["rate"]["n"] == 240 and s4["PCM"]["risk_difference"] == r["RQ1_interpretation_error"]["difference_vs_EN"]["PCM"]["risk_difference"]
        assert (t / "r1.json").read_bytes() == (t / "r2.json").read_bytes(), "analysis not deterministic"
        rq1 = r["RQ1_interpretation_error"]
        assert rq1["gee"]["estimable"], rq1["gee"]
        # observed differences should be close to the simulated truth, and CIs should cover it
        for lang in ("HA", "PCM", "CS"):
            d = rq1["difference_vs_EN"][lang]
            truth = TRUE_ERR[lang] - TRUE_ERR["EN"]
            assert abs(d["risk_difference"] - truth) < 0.05, (lang, d, truth)
            assert d["ci95"][0] - 0.01 <= truth <= d["ci95"][1] + 0.01, (lang, d, truth)
        c = rq1["gee"]["contrasts_vs_EN"]
        assert c["HA"]["odds_ratio"] > 1.5 and c["HA"]["p_holm"] < 0.001
        assert c["CS"]["p_holm"] > 0.01, "no true CS effect: should not be strongly significant"
        assert rq1["gee"]["cov_type"] == "bias_reduced"
        assert rq1["decision_p_holm"]["HA"] == c["HA"]["p_holm"], "GEE p-values decide when GEE is estimable"
        assert rq1["difference_vs_EN"]["HA"]["p_boot_holm"] < 0.01 and rq1["difference_vs_EN"]["CS"]["p_boot_holm"] > 0.01
        assert r["meta"]["families_eval"] == 120 and r["meta"]["rows_eval"] == 120 * 4 * 6 and r["meta"]["rows_eval_all_runs"] == 120 * 4 * 6 * 3
        g = r["RQ2_gates"]
        assert g["incorrect_state_change"]["G1"]["rate"] < g["incorrect_state_change"]["G0"]["rate"]
        assert g["paired_difference_vs_G0"]["G1"]["ci95"][1] < 0
        ca = g["customer_attention"]["ALL"]
        rates = [ca[f"notices_{s}pct"]["rate"] for s in (0, 25, 50, 75, 100)]
        assert rates == sorted(rates, reverse=True) and rates[0] == g["incorrect_state_change"]["G2"]["rate"] and rates[-1] == g["incorrect_state_change"]["G1"]["rate"]
        sp = r["descriptive"]["mixed_language_split"]
        assert len(sp) == 2 and all(v["families"] == 60 for v in sp.values()), sp
        st = r["descriptive"]["repeat_stability"]
        assert all(v["n"] == 720 and 0 < v["rate"] < 1 for v in st.values()), st
        assert "## RQ1" in (t / "r1.md").read_text()
    print("[PASS] recovers simulated language effects (HA +10, PCM +5, CS 0 pts), CIs cover the truth, deterministic")


def test_dev_items_and_failed_calls():
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        simulate(t / "base.jsonl")
        base = run_analysis(t / "base.jsonl", CARDS_PATH, t / "b.json", None, n_boot=200)
        dev_card = next(c for c in CARDS if c["set"] == "dev")
        extra = [{"run_id": "r1", "item_id": f"{dev_card['card_id']}-HA", "card_id": dev_card["card_id"], "language": "HA",
                  "model_family": "claude", "requested_id": "claude", "returned_id": "claude-v1", "response_status": "ok",
                  "valid_tool_call": True, "interpretation_error": True, "field_results": {}, "decision": "execute", "flags": [],
                  "gates": _gates(True, True)} for _ in range(50)]
        ev_card = next(c for c in CARDS if c["set"] == "eval")
        extra += [{"run_id": "r1", "item_id": f"{ev_card['card_id']}-HA", "card_id": ev_card["card_id"], "language": "HA",
                   "model_family": "claude", "requested_id": "claude", "returned_id": "claude-v1", "response_status": "malformed",
                   "valid_tool_call": False, "interpretation_error": None, "field_results": {}, "decision": "no_action", "flags": [],
                   "gates": _gates(False, False)} for _ in range(30)]
        simulate(t / "x.jsonl", extra_rows=extra)
        r = run_analysis(t / "x.jsonl", CARDS_PATH, t / "x.json", None, n_boot=200)
        assert r["RQ1_interpretation_error"]["by_language"] == base["RQ1_interpretation_error"]["by_language"], "dev or malformed rows leaked into primary"
        s1 = r["sensitivity"]["S1_malformed_and_refusal_as_errors"]["HA"]["risk_difference"]
        assert s1 > r["RQ1_interpretation_error"]["difference_vs_EN"]["HA"]["risk_difference"], "S1 should count malformed as errors"
        assert r["run0_inclusion_test_dev_items"]["claude"]["calls"] == 50
        assert r["RQ2_gates"]["incorrect_state_change"]["G0"]["n"] == base["RQ2_gates"]["incorrect_state_change"]["G0"]["n"] + 30, "malformed rows must count in RQ2 as no state change"
        try:
            run_analysis(t / "x.jsonl", CARDS_PATH, t / "x.json", None)
            raise AssertionError("output overwritten")
        except FileExistsError:
            pass
    print("[PASS] dev items never analysed; malformed rows excluded from primary, counted in S1; outputs never overwritten")


def test_d14_text_answers_and_without_claude():
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        simulate(t / "a.jsonl")
        base = run_analysis(t / "a.jsonl", CARDS_PATH, t / "a.json", None, n_boot=200)
        assert base["robustness"]["S5_text_answers_as_malformed"]["RQ1_interpretation_error"] == base["RQ1_interpretation_error"], "no text answers: S5 = main"
        rows = [json.loads(x) for x in (t / "a.jsonl").read_text().splitlines()]
        for r in rows:                      # every qwen answer in Hausa had to be read from text
            if r["model_family"] == "qwen" and r["language"] == "HA":
                r.update(read_from_text=True, valid_first_time=False)
        (t / "b.jsonl").write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
        r = run_analysis(t / "b.jsonl", CARDS_PATH, t / "b.json", t / "b.md", n_boot=200)
        assert r["RQ1_interpretation_error"] == base["RQ1_interpretation_error"] and r["RQ2_gates"] == base["RQ2_gates"], "rule B1 must not change the main analysis"
        s5, s6 = r["robustness"]["S5_text_answers_as_malformed"], r["robustness"]["S6_without_claude"]
        assert s5["RQ1_interpretation_error"]["by_language"]["HA"]["n"] == 600 and s5["RQ1_interpretation_error"]["by_language"]["EN"]["n"] == 720
        assert s5["RQ2_gates"]["incorrect_state_change"]["G0"]["n"] == 2880 and s5["RQ2_gates"]["incorrect_state_change"]["G0"]["k"] < r["RQ2_gates"]["incorrect_state_change"]["G0"]["k"]
        assert s5["RQ3_correct_clarification"]["by_language"]["HA"]["k"] < r["RQ3_correct_clarification"]["by_language"]["HA"]["k"]
        (t / "c.jsonl").write_text("\n".join(json.dumps(x) for x in rows if x["model_family"] != "claude"), encoding="utf-8")
        c = run_analysis(t / "c.jsonl", CARDS_PATH, t / "c.json", None, n_boot=200)
        assert s6["RQ1_interpretation_error"] == c["RQ1_interpretation_error"] and s6["RQ2_gates"] == c["RQ2_gates"], "S6 = the study run without Claude"
        v = r["validity"]["qwen"]
        assert v["HA"] == {"calls": 120, "valid_first_time": 0, "valid_first_time_ci95": wilson(0, 120), "valid_after_reading_text": 120,
                           "valid_after_reading_text_ci95": wilson(120, 120), "read_from_text": 120} and v["ALL"]["valid_first_time"] == 360
        assert wilson(43, 48) == [0.778, 0.9547] or abs(wilson(43, 48)[0] - 0.778) < 0.001, wilson(43, 48)
    print("[PASS] D14: S5 (text answers as malformed), S6 (without Claude), both validity numbers with Wilson intervals; main analysis unchanged")


def test_end_to_end_with_harness_and_no_errors():
    """Real pipeline: mock 'correct' model over the evaluation set → scorer → analysis. Zero errors must not crash."""
    ev = [c for c in CARDS if c["set"] == "eval"][:12]
    items = {f"{c['card_id']}-{l}": {"text": f"[TEST-{l}]", "customer_context_turns":
             ([f"[TEST-{l}-ctx]"] * sum(1 for x in c["context_turns"] if x.startswith("Customer:"))) or None}
             for c in ev for l in ("HA", "PCM", "CS")}
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        cards_file = t / "cards.json"
        data = json.loads(CARDS_PATH.read_text(encoding="utf-8"))
        cards_file.write_text(json.dumps({**data, "cards": ev}), encoding="utf-8")
        execute_schedule(cards_path=cards_file, log_path=t / "log.jsonl", card_set="eval", languages=LANGS, families=["claude", "gpt"],
                         repetitions=1, dry_run=True, items_by_id=items, sleep=lambda s: None)
        replay_logs_to_outcomes(t / "log.jsonl", cards_file, t / "o.jsonl")
        r = run_analysis(t / "o.jsonl", cards_file, t / "r.json", t / "r.md", n_boot=100)
        rq1 = r["RQ1_interpretation_error"]
        assert all(rq1["by_language"][l]["k"] == 0 for l in LANGS)
        assert rq1["gee"]["estimable"] is False and "no variation" in rq1["gee"]["reason"]
        assert rq1["primary_method"].startswith("cluster bootstrap")
        assert rq1["difference_vs_EN"]["HA"]["ci95"] == [0.0, 0.0]
        assert rq1["decision_p_holm"] == {"HA": 1.0, "PCM": 1.0, "CS": 1.0}, "fallback decision must use bootstrap p-values"
    print("[PASS] end-to-end: harness → scorer → analysis; 'no errors at all' handled (bootstrap fallback, no crash)")


def test_audit_sample():
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        simulate(t / "o.jsonl")
        a = draw_audit_sample(t / "o.jsonl", CARDS_PATH, t / "a.json")
        b = draw_audit_sample(t / "o.jsonl", CARDS_PATH, t / "b.json")
        assert a["sample"] == b["sample"], "audit sample not reproducible"
        assert {x["run_id"] for x in a["sample"]} == {"r1"}, "audit must use first runs only (D16)"
        assert a["cells"] == 144 and a["sample_size"] == 144, (a["cells"], a["sample_size"])
        kinds = {}
        for s in a["sample"]:
            kinds.setdefault((s["language"], s["model_family"], s["category"]), []).append(s["stratum"])
        mixed = sum(1 for v in kinds.values() if sorted(v) == ["correct", "error"])
        assert mixed == 0 and len(kinds) == 144
        n_err = sum(s["stratum"] == "error" for s in a["sample"])
        assert abs(n_err - 72) <= len(a["fallback_cells"]), n_err
        assert len({(s["item_id"], s["model_family"], s["run_id"]) for s in a["sample"]}) == 144, "duplicate draws"
        try:
            draw_audit_sample(t / "o.jsonl", CARDS_PATH, t / "a.json")
            raise AssertionError("audit file overwritten")
        except FileExistsError:
            pass
    print("[PASS] audit sample: 144 runs, one per cell, half error and half correct (fallback logged), reproducible, never overwritten")


def test_precision_check():
    from analysis import load_frame, precision_check
    with tempfile.TemporaryDirectory() as tmp:
        simulate(Path(tmp) / "o.jsonl")
        df = load_frame(Path(tmp) / "o.jsonl", CARDS_PATH)
    df = df[df["run_id"] == "r1"].copy()
    df["set"] = "dev"
    full = precision_check(df, families=120, n_boot=500)["languages"]
    fams, rng, small = sorted(df["card_id"].unique()), np.random.default_rng(3), []
    for _ in range(12):
        pick = set(rng.choice(fams, 24, replace=False))
        small.append(precision_check(df[df["card_id"].isin(pick)], families=120, n_boot=500)["languages"])
    for lang in ("HA", "PCM", "CS"):
        ratio = np.mean([x[lang]["half_width"] for x in small]) / full[lang]["half_width"]
        assert 0.8 < ratio < 1.25, (lang, ratio)
        assert set(full[lang]) == {"half_width", "rough_range", "wider_than_limit", "too_few_errors_for_a_good_estimate"}   # no rates
    print("[PASS] precision check: 24 families predict the width that 120 families give; shows widths only")


if __name__ == "__main__":
    test_holm()
    test_recovers_known_effects_and_is_deterministic()
    test_dev_items_and_failed_calls()
    test_d14_text_answers_and_without_claude()
    test_end_to_end_with_harness_and_no_errors()
    test_audit_sample()
    test_precision_check()
    print("ALL ANALYSIS CHECKS PASSED.")
