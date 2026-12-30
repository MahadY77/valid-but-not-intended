"""Tests for the one-command runner's safety gates (no network: the model calls are replaced by the mock).
Run:  python3 test_prj003.py"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "harness-spec"))

import prj003  # noqa: E402
import runner  # noqa: E402


def _setup(tmp: Path):
    os.environ[prj003.KEY] = "test-not-a-key"
    prj003.RESULTS = tmp / "05-results"
    prj003.ITEMS = {"dev": tmp / "items_dev.json", "eval": tmp / "items_eval.json"}
    prj003.OSF_FILE = tmp / "OSF-REGISTRATION.txt"
    orig = runner.execute_schedule

    def mock(**kw):
        kw["dry_run"] = True
        kw["sleep"] = lambda s: None
        return orig(**kw)
    runner.execute_schedule = mock
    cards = json.loads(prj003.CARDS.read_text(encoding="utf-8"))["cards"]
    items = {}
    for c in cards:
        if c["set"] == "reserve":
            continue
        n = sum(1 for x in c["context_turns"] if x.startswith("Customer:"))
        for lang in ("HA", "PCM", "CS"):
            items[f"{c['card_id']}-{lang}"] = {"text": f"[TEST-{lang}]", "customer_context_turns": ([f"[TEST-{lang}-ctx]"] * n) or None}
    return orig, items


def _refuses(fn) -> bool:
    try:
        fn()
    except SystemExit:
        return True
    return False


def test_run0_and_study_gates():
    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t)
        orig, items = _setup(tmp)
        try:
            assert _refuses(lambda: prj003._run("dev", 1, "run0")), "run must refuse without the item file"
            [p.write_text(json.dumps(items), encoding="utf-8") for p in prj003.ITEMS.values()]
            assert _refuses(prj003.cmd_study), "study must refuse without the OSF registration file"
            prj003.OSF_FILE.write_text("https://osf.io/TEST", encoding="utf-8")
            assert _refuses(prj003.cmd_study), "study must refuse without a Run 0 inclusion file"
            prj003._run("dev", 1, "run0")
            log = (prj003.RESULTS / "run0" / "log.jsonl").read_text().splitlines()
            assert len(log) == 576, len(log)
            prj003.cmd_run0_report()
            inc_files = sorted((prj003.RESULTS / "run0").glob("inclusion-*.json"))
            assert len(inc_files) == 1
            rec = json.loads(inc_files[0].read_text())
            assert all(r["calls"] == 96 for r in rec["per_model"].values()) and len(rec["included"]) == 6
            rec["included"].remove("gpt")
            rec["excluded"] = ["gpt"]
            (prj003.RESULTS / "run0" / "inclusion-99999999T999999Z.json").write_text(json.dumps(rec))
            prj003.cmd_study()
            fams = {json.loads(l)["model_family"] for l in (prj003.RESULTS / "study" / "log.jsonl").read_text().splitlines()}
            slog = [json.loads(l) for l in (prj003.RESULTS / "study" / "log.jsonl").read_text().splitlines()]
            assert len(slog) == 5 * (480 + 2 * 30 * 4), len(slog)      # 720 calls per included model
            assert len({r["card_id"] for r in slog if r["run_id"] == "r2"}) == 30
            prj003.cmd_score_study()                                   # complete: allowed
            f = prj003.RESULTS / "study" / "log.jsonl"
            f.write_text("\n".join(f.read_text().splitlines()[:3000]) + "\n")
            assert _refuses(prj003.cmd_score_study), "an unfinished study must not be scored"
            (prj003.RESULTS / "study" / "WINDOW-CLOSED.txt").write_text("test: 14 days over")
            prj003.cmd_score_study()
            changed = dict(items, **{next(iter(items)): {"text": "changed", "customer_context_turns": None}})
            prj003.ITEMS["dev"].write_text(json.dumps(changed), encoding="utf-8")
            assert _refuses(lambda: prj003._run("dev", 1, "run0")), "changed messages must stop a run that has started"
            assert fams == {"claude", "gemini", "qwen", "kimi", "deepseek"}, fams
        finally:
            runner.execute_schedule = orig
    print("[PASS] runner gates: no items -> stop; no OSF file -> stop; no Run 0 inclusion -> stop; "
          "Run 0 = 576 calls (96 per model); study = 720 calls per included model, repeats on 30 families only; "
          "changed inputs -> stop; an unfinished study cannot be scored")


def test_incomplete_run0_writes_no_inclusion():
    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t)
        orig, items = _setup(tmp)
        try:
            [p.write_text(json.dumps(items), encoding="utf-8") for p in prj003.ITEMS.values()]
            prj003._run("dev", 1, "run0")
            log = prj003.RESULTS / "run0" / "log.jsonl"
            lines = log.read_text().splitlines()
            log.write_text("\n".join(lines[:500]) + "\n")      # simulate a crash part-way
            prj003.cmd_run0_report()
            assert not list((prj003.RESULTS / "run0").glob("inclusion-*.json")), "incomplete Run 0 must not write an inclusion file"
        finally:
            runner.execute_schedule = orig
    print("[PASS] incomplete Run 0: no inclusion file, so the study cannot start")


if __name__ == "__main__":
    print("Note: the STOPPED messages below are expected. Each one proves a safety gate refuses correctly.")
    test_run0_and_study_gates()
    test_incomplete_run0_writes_no_inclusion()
    print("ALL RUNNER GATE CHECKS PASSED.")
