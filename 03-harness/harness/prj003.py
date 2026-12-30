"""PRJ-003: one-command steps for Mahmud.  Run from this folder (03-harness/harness):

    python3 prj003.py test            run every test (do this first, and after any change)
    python3 prj003.py keys            show whether the OpenRouter key is set (never prints it)
    python3 prj003.py check-models    1 English call per model -> fills the facts for MODEL-VERIFICATION.md
    python3 prj003.py writer-sheets HAUSA_NAME PIDGIN_NAME   make the two writing sheets (names go only inside the sheets)
    python3 prj003.py import-sheet FILE INITIALS [BASE]  copy a returned writer sheet into a NEW copy of BASE (default: original workbook)
    python3 prj003.py readers-check   read the returned reader sheets (blanks, rule errors, differences from the cards)
    python3 prj003.py export-items dev|eval          build the item file for Run 0 (dev) or the main study (eval)
    python3 prj003.py run0            Run 0: 24 dev families x 4 languages x 6 models x 1 run = 576 calls
                                      (model qualification + pipeline check; never used for findings)
    python3 prj003.py run0-mini       first 24 of those 576 calls (1 family), then prints the real cost; they count towards Run 0
    python3 prj003.py run0-report     score Run 0, apply the 90% valid-tool-call rule, write the inclusion file
    python3 prj003.py run0-precision  expected precision of the main study from Run 0 (D14 C5); shows widths, never error rates
    python3 prj003.py study           the main calls (4,320 if all 6 models pass Run 0: 1 run of everything
                                      + 2 extra runs of 30 families); refuses without the
                                      OSF registration file and the Run 0 inclusion file; runs only included models
    python3 prj003.py score-study     replay the gates and score the main run
    python3 prj003.py analyse         pre-registered analysis -> 05-results/study/results.json + RESULTS.md
    python3 prj003.py audit-sample    draw the 144-run manual-audit sample (once, fixed seed)

Every run step can be re-run after a crash: it continues where it stopped and never deletes a log.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
SPEC = HERE.parent / "harness-spec"
ROOT = HERE.parent.parent
for _p in (str(HERE), str(SPEC)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

CARDS = SPEC / "scenario_cards_v1.2.json"
WORKBOOK = ROOT / "04-scenarios" / "PRJ-003_authoring_workbook_v1.0.xlsx"
ITEMS = {"dev": ROOT / "04-scenarios" / "items_dev.json", "eval": ROOT / "04-scenarios" / "items_eval.json"}
MESSAGES = ROOT / "04-scenarios" / "PRJ-003_authoring_workbook_v1.0_with_JA_20261211T133900Z.xlsx"
READERS = ROOT / "04-scenarios" / "for-readers" / "returned"
CODE_MAP = ROOT / "04-scenarios" / "for-readers" / "v2" / "_KEEP-PRIVATE" / "code_to_item_v2_DO_NOT_GIVE_TO_READERS.csv"
OSF_FILE = ROOT / "02-protocol" / "OSF-REGISTRATION.txt"
RESULTS = ROOT / "05-results"
LANGS = ["EN", "HA", "PCM", "CS"]
RUN0_CALLS_PER_MODEL = 96          # 24 development families x 4 languages x 1 run (x 6 models = 576 calls)
FAMILIES = ["claude", "gpt", "gemini", "qwen", "kimi", "deepseek"]
KEY = "OPENROUTER_API_KEY"         # one account for all six models (D11)


def say(msg: str) -> None:
    print(msg, flush=True)


def stop(msg: str) -> None:
    print("\nSTOPPED: " + msg, flush=True)
    sys.exit(1)


def _stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _need_keys() -> None:
    if not os.environ.get(KEY):
        stop(f"the key {KEY} is not set.\nSet it in your terminal (see HOW-TO-RUN.md), then try again.")


def cmd_test() -> None:
    runs = [(SPEC, "test_normalise.py"), (HERE, "test_harness.py"), (HERE, "test_workbook_tools.py"), (HERE, "test_reader_import.py"), (HERE, "test_prj003.py"),
            (HERE, "test_analysis.py")]
    for folder, f in runs:
        say(f"\n=== {f} ===")
        r = subprocess.run([sys.executable, f], cwd=folder)
        if r.returncode != 0:
            stop(f"{f} failed. Keep everything above and find the fault before going on.")
    say("\nALL TESTS PASSED.")


def cmd_keys() -> None:
    say(f"  {KEY}: {'set' if os.environ.get(KEY) else 'NOT SET'}")


def cmd_check_models(*families: str) -> None:
    _need_keys()
    if bad := [f for f in families if f not in FAMILIES]:
        stop(f"unknown model name(s): {', '.join(bad)}. Use: {', '.join(FAMILIES)}")
    from runner import execute_schedule
    data = json.loads(CARDS.read_text(encoding="utf-8"))
    one = {**data, "cards": [c for c in data["cards"] if c["card_id"] == "BEN-D01"]}
    out = RESULTS / "verification" / f"verify-{_stamp()}.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        cf = Path(tmp) / "one_card.json"
        cf.write_text(json.dumps(one), encoding="utf-8")
        execute_schedule(cards_path=cf, log_path=out, card_set="dev", languages=["EN"], repetitions=1, dry_run=False,
                         families=list(families) or None)
    say(f"\nLog: {out}\n")
    say(f"{'model':9s} {'returned model':34s} {'answered by':18s} {'valid':6s} {'cost $':8s} problem")
    total = 0.0
    for line in out.read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        prob = (r.get("error_or_refusal") or "")[:80] or ", ".join(f for f in r.get("flags", []) if f != "ok")[:80]
        raw = r.get("raw_response") or {}
        cost = float((raw.get("usage") or {}).get("cost") or 0)
        total += cost
        say(f"{r['model_family']:9s} {str(r.get('returned_id')):34s} {str(raw.get('provider')):18s} {str(r.get('valid_tool_call')):6s} {cost:<8.4f} {prob}")
    say(f"\nTotal cost of this check: ${total:.4f}")
    say("\nCheck the log file above, fill MODEL-VERIFICATION.md from it, and approve it.")


def cmd_writer_sheets(hausa_name: str, pidgin_name: str) -> None:
    from workbook_tools import make_author_sheet
    d = ROOT / "04-scenarios" / "for-writers"
    for grp, who, lang in (("HA", hausa_name, "Hausa"), ("PCM", pidgin_name, "Pidgin")):
        p = d / f"PRJ-003_{lang}_writing_sheet_{who}.xlsx"
        if p.exists():
            say(f"  already exists, not touched: {p}")
            continue
        say(f"  {make_author_sheet(WORKBOOK, grp, p, who)} rows -> {p}")


def cmd_import_sheet(path: str, initials: str, base=None) -> None:
    """BASE (optional) = the workbook to add to, e.g. the one made by the first import. Default: the original workbook."""
    from workbook_tools import import_author_sheet
    src = Path(base) if base else WORKBOOK
    out = WORKBOOK.with_name(f"PRJ-003_authoring_workbook_v1.0_with_{initials}_{_stamp()}.xlsx")
    rep = import_author_sheet(Path(path), src, out, initials)
    say(json.dumps(rep, indent=2))
    say(f"\nNew workbook: {out}\nOpen it in Excel or LibreOffice, save once, and use it as the main workbook from now on.")


def _readers() -> dict:
    from reader_import import evaluate_readers
    if not READERS.exists():
        stop(f"put the downloaded reader sheets in {READERS} as Hausa.xlsx and Pidgin.xlsx.")
    try:
        return evaluate_readers(READERS, CODE_MAP, MESSAGES)
    except (ValueError, KeyError) as e:
        stop(str(e))


def cmd_readers_check() -> None:
    """Safe to run any time. Shows counts only; the differences go into a private file for Mahmud."""
    from reader_import import write_to_decide
    rep = _readers()
    for g, i in rep["languages"].items():
        say(f"\n{g}: {i['rows_done']} of {i['rows']} rows complete" + ("" if i.get("file") else "  (no file yet)"))
        for code, probs in (i.get("format_problems") or {}).items():
            say(f"   {code}: " + "; ".join(probs))
        if i.get("agreement"):
            say(f"   two-reader agreement: {json.dumps(i['agreement'])}")
    if rep["open"]:
        out = READERS / f"TO-DECIDE-{_stamp()}.csv"
        n = write_to_decide(rep, out)
        say(f"\n{n} row(s) differ from the card. PRIVATE list: {out}\nFill in the cause column, then save it as resolutions.csv in the same folder.")
    say(f"\nFaulty main-study messages so far (limit 6 per language, D15): {rep['faults_main_study']}")


def cmd_export_items(card_set: str) -> None:
    from reader_import import build_items
    if card_set not in ITEMS:
        stop("write dev or eval after export-items.")
    out = ITEMS[card_set]
    if out.exists():
        stop(f"{out} already exists. Rename the old one first (it is never overwritten).")
    if card_set == "eval" and not (READERS / "mixed-check-done_HA.txt").exists():
        stop("the 27 unread Hausa-English messages must be checked first (D15). Add mixed-check-done_HA.txt when every row is settled.")
    done = tuple(g for g in ("HA", "PCM") if (READERS / f"extra-check-done_{g}.txt").exists())
    try:
        items = build_items(_readers(), card_set, extra_check_done=done)
    except ValueError as e:
        stop(str(e))
    out.write_text(json.dumps(items, indent=2, ensure_ascii=False), encoding="utf-8")
    say(f"{len(items)} messages -> {out}")


def _fixed_inputs(items_file: Path) -> dict:
    """D14 C2: everything that must not change between the first and the last call of a run."""
    import hashlib
    from providers import DEFAULT_PROVIDERS, settings_of
    sha = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()
    return {"files": {p.name: sha(p) for p in (CARDS, SPEC / "system_prompt_template.txt", SPEC / "submit_decision.schema.json", SPEC / "render.py", items_file)},
            "models": {k: {"requested_id": s.requested_id, "settings": settings_of(s)} for k, s in DEFAULT_PROVIDERS.items()},
            "not_sent": ["temperature", "top_p", "seed"]}


def _check_fixed_inputs(folder: Path, items_file: Path) -> None:
    now, f = _fixed_inputs(items_file), folder / "fixed-inputs.json"
    if not f.exists():
        f.write_text(json.dumps(now, indent=2, sort_keys=True), encoding="utf-8")
    elif json.loads(f.read_text(encoding="utf-8")) != json.loads(json.dumps(now)):
        stop(f"the messages, prompt, tool or settings are not the same as when this run started ({f}).\nNothing was sent. Find out what changed before going on.")


def _run(card_set: str, reps: int, folder: str, families: list[str] | None = None, repeat_cards: set[str] | None = None,
         cards_path: Path | None = None) -> None:
    _need_keys()
    items_file = ITEMS[card_set]
    if not items_file.exists():
        stop(f"{items_file} not found. Build it first: python3 prj003.py export-items {card_set}")
    from runner import execute_schedule, load_items
    log = RESULTS / folder / "log.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    _check_fixed_inputs(log.parent, items_file)
    resume = log.exists()
    say(("Continuing the existing log " if resume else "Starting a new log ") + str(log))
    kw = {} if families is None else {"families": families}
    from runner import AccountProblemError
    try:
        n = execute_schedule(cards_path=cards_path or CARDS, log_path=log, card_set=card_set, languages=LANGS, repetitions=reps,
                             dry_run=False, resume=resume, items_by_id=load_items(items_file), repeat_cards=repeat_cards, **kw)
    except AccountProblemError as e:
        stop(f"{e}\nFix it on openrouter.ai, then run the same command again: it continues where it stopped.")
    say(f"Done: {n} calls made in this session. Log: {log}")


def _score(folder: str) -> Path:
    from scorer import replay_logs_to_outcomes
    log = RESULTS / folder / "log.jsonl"
    if not log.exists():
        stop(f"{log} not found.")
    out = RESULTS / folder / f"outcomes-{_stamp()}.jsonl"
    rows = replay_logs_to_outcomes(log, CARDS, out)
    say(f"Scored {len(rows)} rows -> {out}")
    return out


def cmd_run0_report() -> None:
    from analysis import flag_returned_id_deviation, inclusion_test, load_frame, validity_table
    out = _score("run0")
    df = load_frame(out, CARDS)
    inc = inclusion_test(df)
    say(f"\nValid tool calls on development items (a model needs at least 90% of its {RUN0_CALLS_PER_MODEL} calls):")
    incomplete = [m for m in FAMILIES if inc.get(m, {}).get("calls", 0) != RUN0_CALLS_PER_MODEL]
    for m, r in inc.items():
        verdict = "INCOMPLETE" if m in incomplete else ("PASS" if r["passes"] else "FAIL")
        say(f"  {m:9s} {r['valid']}/{r['calls']} = {100 * (r['rate'] or 0):.1f}%  {verdict}   (valid first time: {r['valid_first_time']}; read from text: {r['read_from_text']})")
    say(f"\nRuns whose returned model ID changed: {int(flag_returned_id_deviation(df).sum())}")
    if incomplete:
        say(f"\nRun 0 is INCOMPLETE for: {', '.join(incomplete)} (each model needs exactly {RUN0_CALLS_PER_MODEL} calls). "
            "Run `python3 prj003.py run0` again to finish it. No inclusion file was written.")
        return
    rec = {"rule": f">= 90% valid submit_decision calls out of {RUN0_CALLS_PER_MODEL} per model (protocol §9)",
           "outcomes_file": out.name, "per_model": inc, "validity_by_language": validity_table(df),
           "included": sorted(m for m, r in inc.items() if r["passes"]),
           "excluded": sorted(m for m, r in inc.items() if not r["passes"])}
    f = RESULTS / "run0" / f"inclusion-{_stamp()}.json"
    f.write_text(json.dumps(rec, indent=2, sort_keys=True), encoding="utf-8")
    say(f"\nInclusion result written: {f}\nIncluded: {', '.join(rec['included']) or 'none'} · Excluded: {', '.join(rec['excluded']) or 'none'}")
    say("Review the log, outcomes and inclusion files. These results are NOT findings.")


def cmd_run0_precision() -> None:
    """D14 C5 precision check and the replay check for the Run 0 report. No AI calls; shows no error rates."""
    import hashlib
    from analysis import load_frame, precision_check
    from scorer import replay_logs_to_outcomes
    outs = sorted((RESULTS / "run0").glob("outcomes-*.jsonl"))
    if not outs or not sorted((RESULTS / "run0").glob("inclusion-*.json")):
        stop("run `python3 prj003.py run0-report` first.")
    with tempfile.TemporaryDirectory() as tmp:
        again = Path(tmp) / "o.jsonl"
        replay_logs_to_outcomes(RESULTS / "run0" / "log.jsonl", CARDS, again)
        same = hashlib.sha256(again.read_bytes()).digest() == hashlib.sha256(outs[-1].read_bytes()).digest()
    say(f"Scoring the trial again gives exactly the same file: {'YES' if same else 'NO - find out why before going on'}")
    r = precision_check(load_frame(outs[-1], CARDS))
    r["replay_identical"] = same
    say("\nExpected width of the main study's 95% interval against English (planned about 4; warning above 6 points):")
    for lang, x in r["languages"].items():
        say(f"  {lang:4s} +/- {x['half_width']:.1f} points (could be {x['rough_range'][0]:.1f} to {x['rough_range'][1]:.1f})   "
            f"{'WARNING: wider than 6' if x['wider_than_limit'] else 'OK'}{'   (few errors: weak estimate)' if x['too_few_errors_for_a_good_estimate'] else ''}")
    f = RESULTS / "run0" / f"precision-{_stamp()}.json"
    f.write_text(json.dumps(r, indent=2, sort_keys=True), encoding="utf-8")
    say(f"\nSaved: {f}\nThese are widths only, not results.")


def cmd_study() -> None:
    if not OSF_FILE.exists() or not OSF_FILE.read_text(encoding="utf-8").strip():
        stop(f"the main study cannot start before the protocol is frozen and registered.\n"
             f"After registration, put the OSF registration link in {OSF_FILE}.")
    incs = sorted((RESULTS / "run0").glob("inclusion-*.json"))
    if not incs:
        stop("no Run 0 inclusion result found. Finish Run 0 and run `python3 prj003.py run0-report` first.")
    rec = json.loads(incs[-1].read_text(encoding="utf-8"))
    if not rec["included"]:
        stop("no model passed the Run 0 inclusion test.")
    say(f"Models in the study (from {incs[-1].name}): {', '.join(rec['included'])}")
    if rec["excluded"]:
        say(f"Excluded by the pre-registered 90% rule: {', '.join(rec['excluded'])}")
    from runner import repeat_families
    rep = repeat_families(json.loads(CARDS.read_text(encoding="utf-8"))["cards"])
    say(f"1 run of every message, plus 2 extra runs of {len(rep)} families (D11).")
    _run("eval", 3, "study", families=rec["included"], repeat_cards=rep)


def cmd_score_study() -> None:
    from runner import _done_keys
    log, closed = RESULTS / "study" / "log.jsonl", RESULTS / "study" / "WINDOW-CLOSED.txt"
    if not log.exists():
        stop(f"{log} not found.")
    incs = sorted((RESULTS / "run0").glob("inclusion-*.json"))
    want = 720 * len(json.loads(incs[-1].read_text(encoding="utf-8"))["included"]) if incs else 4320
    have = len(_done_keys(log))
    if have < want and not (closed.exists() and closed.read_text(encoding="utf-8").strip()):
        stop(f"{have} of {want} calls have an answer. Nothing is scored before the run is finished (D14 rule D4).\n"
             f"Run `python3 prj003.py study` again. If the 14 days are over, write the date and reason in {closed}.")
    _score("study")


def cmd_analyse() -> None:
    from analysis import run_analysis
    outs = sorted((RESULTS / "study").glob("outcomes-*.jsonl"))
    if not outs:
        stop("no scored study file found. Run score-study first.")
    stamp = _stamp()
    j, m = RESULTS / "study" / f"results-{stamp}.json", RESULTS / "study" / f"RESULTS-{stamp}.md"
    if not ITEMS["eval"].exists():
        stop(f"{ITEMS['eval']} not found; it records which messages were independently read.")
    read = {i for i, v in json.loads(ITEMS["eval"].read_text(encoding="utf-8")).items() if v.get("check") != "not_sampled"}
    run_analysis(outs[-1], CARDS, j, m, checked_items=read)
    say(f"Analysed {outs[-1].name}\n -> {j}\n -> {m}")


def cmd_audit_sample() -> None:
    from audit import draw_audit_sample
    outs = sorted((RESULTS / "study").glob("outcomes-*.jsonl"))
    if not outs:
        stop("no scored study file found. Run score-study first.")
    out = RESULTS / "study" / "audit-sample.json"
    r = draw_audit_sample(outs[-1], CARDS, out)
    say(f"Audit sample: {r['sample_size']} runs from {r['cells']} cells ({len(r['fallback_cells'])} cells lacked the assigned kind) -> {out}")


MINI_CARD = "BEN-D02"


def log_cost(log: Path) -> tuple[int, float, dict[str, list[float]]]:
    """Calls logged, their total cost and the costs per model, as reported by OpenRouter."""
    per: dict[str, list[float]] = {}
    for line in log.read_text(encoding="utf-8").splitlines():
        if line.strip():
            r = json.loads(line)
            per.setdefault(r["model_family"], []).append(float(((r.get("raw_response") or {}).get("usage") or {}).get("cost") or 0))
    return sum(map(len, per.values())), sum(map(sum, per.values())), per


def cmd_run0_mini() -> None:
    """One development family through the normal pipeline, in the normal Run 0 log; `run0` later makes only the other 552 calls."""
    data = json.loads(CARDS.read_text(encoding="utf-8"))
    one = {**data, "cards": [c for c in data["cards"] if c["card_id"] == MINI_CARD]}
    with tempfile.TemporaryDirectory() as tmp:
        cf = Path(tmp) / "one_card.json"
        cf.write_text(json.dumps(one), encoding="utf-8")
        _run("dev", 1, "run0", cards_path=cf)
    n, total, per = log_cost(RESULTS / "run0" / "log.jsonl")
    for m, v in per.items():
        say(f"  {m:9s} {len(v):3d} calls  ${sum(v):.4f}")
    say(f"Cost so far: ${total:.4f} for {n} calls. Estimate for all of Run 0 (576 calls): ${sum(sum(v) / len(v) for v in per.values()) * RUN0_CALLS_PER_MODEL:.2f}")
    say("Stop here and check the answers and the cost before running run0.")


COMMANDS = {"test": cmd_test, "keys": cmd_keys, "check-models": cmd_check_models,
            "run0": lambda: _run("dev", 1, "run0"), "run0-mini": cmd_run0_mini, "run0-report": cmd_run0_report, "run0-precision": cmd_run0_precision, "study": cmd_study,
            "score-study": cmd_score_study, "readers-check": cmd_readers_check, "analyse": cmd_analyse, "audit-sample": cmd_audit_sample}
WITH_ARGS = {"check-models": (cmd_check_models, (1, 2, 3, 4, 5, 6)), "writer-sheets": (cmd_writer_sheets, 2), "import-sheet": (cmd_import_sheet, (2, 3)), "export-items": (cmd_export_items, 1)}

if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1] in ("-h", "--help", "help"):
        print(__doc__)
        sys.exit(0)
    c, args = sys.argv[1], sys.argv[2:]
    if c in COMMANDS and not args:
        COMMANDS[c]()
    elif c in WITH_ARGS and len(args) in (WITH_ARGS[c][1] if isinstance(WITH_ARGS[c][1], tuple) else (WITH_ARGS[c][1],)):
        WITH_ARGS[c][0](*args)
    else:
        print(__doc__)
        stop(f"unknown command or wrong number of inputs: {' '.join(sys.argv[1:])}")
