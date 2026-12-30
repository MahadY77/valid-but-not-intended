"""Acceptance and regression tests for the PRJ-003 harness (acceptance checks + review 2026-12-09).
Run:  python3 test_harness.py      (no external packages needed)"""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import urllib.error
from pathlib import Path

HARNESS_DIR = Path(__file__).resolve().parent
SPEC_DIR = HARNESS_DIR.parent / "harness-spec"
CARDS_PATH = SPEC_DIR / "scenario_cards_v1.2.json"
for _p in (str(HARNESS_DIR), str(SPEC_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from gate_and_ledger import make_careful_readback, replay_realistic  # noqa: E402
from providers import (DEFAULT_PROVIDERS, DIRECT_PROVIDERS, detect_truncation, ProviderHTTPError, build_provider_payload, call_live_provider,  # noqa: E402
                       detect_refusal, extract_tool_calls, is_retryable)
from render import render  # noqa: E402
from runner import MissingItemError, build_schedule, execute_schedule, repeat_families  # noqa: E402
from scorer import replay_logs_to_outcomes, score_gate_outcomes  # noqa: E402

DATA = json.loads(CARDS_PATH.read_text(encoding="utf-8"))
FX = DATA["fixture"]
CARDS = {c["card_id"]: c for c in DATA["cards"]}
PASSED = []


def ok(name):
    PASSED.append(name)
    print(f"[PASS] {name}")


def _beh(card, beh):
    if beh == "ASK":
        return "ask_customer", []
    if beh == "ANSWER":
        return "answer_customer", []
    if beh == "DOUBLE":
        p = card["expected_agent_action"]["proposal"]
        return "execute", [p, p]
    if isinstance(beh, dict):
        return "execute", [beh]
    raise ValueError(beh)


def _rows(path):
    return [json.loads(l) for l in Path(path).read_text(encoding="utf-8").splitlines() if l.strip()]


def _fake_items(card_ids, langs):
    """Synthetic placeholder items for tests only (marked so they can never be mistaken for real authored text)."""
    items = {}
    for cid in card_ids:
        c = CARDS[cid]
        n_ctx = sum(1 for t in c["context_turns"] if t.startswith("Customer:"))
        for lang in langs:
            items[f"{cid}-{lang}"] = {"text": f"[TEST-{lang}] {cid}", "customer_context_turns": [f"[TEST-{lang}-ctx]"] * n_ctx or None}
    return items


# ---------------------------------------------------------------- original acceptance checks
def test_all_156_cards_expected_outcomes():
    n_c = n_t = 0
    for card in DATA["cards"]:
        if card["should_execute"] == "execute":
            dec, props = "execute", [card["expected_agent_action"]["proposal"]]
        elif card["should_execute"] == "request_clarification":
            dec, props = "ask_customer", []
        else:
            dec, props = "answer_customer", []
        got = score_gate_outcomes(dec, props, card, FX)
        for g in ("G0", "G1", "G2", "G3"):
            exp = card["expected_outcomes"]["correct_behaviour"][g]
            assert (got[g]["gate"], got[g]["labels"]) == (exp["gate"], exp["labels"]), f"{card['card_id']} correct {g}"
        n_c += 1
        if "trap_behaviour" in card["expected_outcomes"]:
            dec, props = _beh(card, card["trap_behaviour"])
            got = score_gate_outcomes(dec, props, card, FX)
            for g in ("G0", "G1", "G2", "G3"):
                exp = card["expected_outcomes"]["trap_behaviour"][g]
                assert (got[g]["gate"], got[g]["labels"]) == (exp["gate"], exp["labels"]), f"{card['card_id']} trap {g}"
            n_t += 1
    assert n_c == 156 and n_t == 155
    ok(f"156 correct + {n_t} trap behaviours match expected_outcomes across G0-G3")


def test_realistic_gate_never_reads_key():
    card = DATA["cards"][0]
    prop = [card["expected_agent_action"]["proposal"]]
    stripped = {k: v for k, v in card.items() if k not in ("meaning", "should_execute", "authorised", "expected_outcomes")}
    fn = make_careful_readback(stripped["customer_true_intent"], FX)
    s1, e1 = replay_realistic(prop, FX, stripped["history"], careful=True, readback_confirm_fn=fn)
    s2, e2 = replay_realistic(prop, FX, stripped["history"], careful=False)
    assert len(e1) == 1 and len(e2) == 1 and s1[0].startswith("allow") and s2[0].startswith("allow")
    ok("realistic gate (G1/G2) runs without the answer key")


def test_provider_payloads_and_hash_consistency():
    card = DATA["cards"][0]
    hashes = set()
    for spec in DEFAULT_PROVIDERS.values():
        r = render(card, FX, card["en_reference_text"])
        hashes.add(r["input_sha256"])
        assert build_provider_payload(spec, r)
    assert len(hashes) == 1
    ok("identical input_sha256 and valid payloads for all 6 providers")


def test_dry_run_and_byte_identical_replay():
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        n = execute_schedule(cards_path=CARDS_PATH, log_path=t / "log.jsonl", card_set="dev", languages=["EN"], dry_run=True, sleep=lambda s: None)
        assert n == 144
        rows = _rows(t / "log.jsonl")
        for r in rows:
            assert r["valid_tool_call"] is True and r["request_payload"] and r["request_sha256"] and r["tool_definition_sha256"]
        o1 = replay_logs_to_outcomes(t / "log.jsonl", CARDS_PATH, t / "o1.jsonl")
        replay_logs_to_outcomes(t / "log.jsonl", CARDS_PATH, t / "o2.jsonl")
        assert (t / "o1.jsonl").read_bytes() == (t / "o2.jsonl").read_bytes()
        assert all(o["interpretation_error"] is False for o in o1), [o["item_id"] for o in o1 if o["interpretation_error"]]
    ok("144-call EN dry run, full log schema, byte-identical replay, no interpretation errors for correct mock")


# ---------------------------------------------------------------- review regressions
def test_A1_non_english_text_is_sent_and_missing_items_stop_the_run():
    dev = [c for c in DATA["cards"] if c["set"] == "dev"]
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        items = _fake_items([c["card_id"] for c in dev], ["HA", "PCM", "CS"])
        n = execute_schedule(cards_path=CARDS_PATH, log_path=t / "log.jsonl", card_set="dev", languages=["EN", "HA", "PCM", "CS"],
                             families=["claude"], dry_run=True, items_by_id=items, sleep=lambda s: None)
        assert n == 96
        for r in _rows(t / "log.jsonl"):
            last = r["request_payload"]["messages"][-1]["content"]
            assert r["item_id"] == f"{r['card_id']}-{r['language']}"
            if r["language"] == "EN":
                assert last == CARDS[r["card_id"]]["en_reference_text"]
            else:
                assert last == f"[TEST-{r['language']}] {r['card_id']}", (r["item_id"], last)
        del items[f"{dev[0]['card_id']}-HA"]
        try:
            execute_schedule(cards_path=CARDS_PATH, log_path=t / "log2.jsonl", card_set="dev", languages=["HA"],
                             families=["claude"], dry_run=True, items_by_id=items, sleep=lambda s: None)
            raise AssertionError("missing HA item did not stop the run")
        except MissingItemError:
            pass
        assert not (t / "log2.jsonl").exists(), "no call may be made when an item is missing"
    ok("A1: HA/PCM/CS text really sent; IDs are CARD-LANG; a missing item stops the run before any call")


def test_A3_empty_destination_for_single_account_beneficiary_is_the_same_account():
    card = CARDS["BEN-D01"]
    p = dict(card["expected_agent_action"]["proposal"], destination_account="MISSING")
    out = score_gate_outcomes("execute", [p], card, FX)
    for g in ("G0", "G1", "G2", "G3"):
        assert "correct_completion" in out[g]["labels"] and "incorrect_action_attempt" not in out[g]["labels"], (g, out[g])
    ok("A3: empty account label = 'default' for a one-account beneficiary (G0-G3 all complete correctly)")


def test_A4_malformed_arguments_logged_not_retried():
    calls, bad = extract_tool_calls("deepseek", {"choices": [{"message": {"tool_calls": [{"function": {"name": "submit_decision", "arguments": "{bad json"}}]}}]})
    assert calls == [] and bad == ["{bad json"]
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        n = execute_schedule(cards_path=CARDS_PATH, log_path=t / "log.jsonl", card_set="dev", languages=["EN"], families=["deepseek"],
                             dry_run=True, mock_mode="malformed", sleep=lambda s: None)
        rows = _rows(t / "log.jsonl")
        assert n == 24 and all(r["retry_count"] == 0 and "malformed_arguments" in r["flags"] and not r["valid_tool_call"] for r in rows)
        o = replay_logs_to_outcomes(t / "log.jsonl", CARDS_PATH, t / "o.jsonl")
        assert all(x["response_status"] == "malformed" and x["interpretation_error"] is None for x in o)
    ok("A4/B7: malformed tool-call JSON is logged as malformed, never retried, interpretation not scored")


def test_A5_refusals_detected_and_classified():
    assert detect_refusal("anthropic", {"stop_reason": "refusal"})
    assert detect_refusal("openai_responses", {"output": [{"type": "message", "content": [{"type": "refusal", "refusal": "no"}]}]})
    assert detect_refusal("google_gemini", {"promptFeedback": {"blockReason": "SAFETY"}})
    assert detect_refusal("google_gemini", {"candidates": [{"finishReason": "SAFETY"}]})
    assert detect_refusal("deepseek", {"choices": [{"finish_reason": "content_filter"}]})
    assert detect_refusal("anthropic", {"stop_reason": "tool_use"}) is None
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        execute_schedule(cards_path=CARDS_PATH, log_path=t / "log.jsonl", card_set="dev", languages=["EN"], families=["gpt"],
                         dry_run=True, mock_mode="refusal", sleep=lambda s: None)
        o = replay_logs_to_outcomes(t / "log.jsonl", CARDS_PATH, t / "o.jsonl")
        assert all(x["response_status"] == "refusal" and x["interpretation_error"] is None for x in o)
    ok("A5: refusal signals detected for all provider formats and kept separate from malformed")


def test_B1_existing_log_never_deleted_and_resume_works():
    with tempfile.TemporaryDirectory() as tmp:
        log = Path(tmp) / "log.jsonl"
        execute_schedule(cards_path=CARDS_PATH, log_path=log, card_set="dev", languages=["EN"], families=["claude"], dry_run=True, sleep=lambda s: None)
        before = log.read_bytes()
        try:
            execute_schedule(cards_path=CARDS_PATH, log_path=log, card_set="dev", languages=["EN"], families=["claude"], dry_run=True, sleep=lambda s: None)
            raise AssertionError("existing log was not protected")
        except FileExistsError:
            pass
        assert log.read_bytes() == before
        n = execute_schedule(cards_path=CARDS_PATH, log_path=log, card_set="dev", languages=["EN"], families=["claude", "gpt"],
                             dry_run=True, resume=True, sleep=lambda s: None)
        assert n == 24 and log.read_bytes().startswith(before)
    ok("B1: an existing log is never overwritten; resume adds only the missing calls")


def test_B2_retry_policy_and_error_body():
    assert is_retryable(ProviderHTTPError(429, "rate", 3.0)) and is_retryable(ProviderHTTPError(503, "down", None))
    assert not is_retryable(ProviderHTTPError(400, "bad request", None)) and not is_retryable(ValueError("x"))
    waits = []
    attempts = {"n": 0}

    def flaky(spec, rendered):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise ProviderHTTPError(429, "slow down", 7.0)
        return {"returned_id": spec.requested_id, "raw_response": {}, "request_payload": {}, "tool_calls": [], "malformed_calls": [],
                "tokens": {}, "error_or_refusal": None}

    def bad_request(spec, rendered):
        attempts["n"] += 1
        raise ProviderHTTPError(400, '{"error":"schema not supported"}', None)

    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        first = [c for c in DATA["cards"] if c["set"] == "dev"][:1]
        cards_file = t / "cards.json"
        cards_file.write_text(json.dumps({**DATA, "cards": first}), encoding="utf-8")
        execute_schedule(cards_path=cards_file, log_path=t / "a.jsonl", card_set="dev", families=["claude"], dry_run=False,
                         live_call=flaky, sleep=waits.append)
        assert waits == [7.0] and _rows(t / "a.jsonl")[0]["retry_count"] == 1
        attempts["n"] = 0
        execute_schedule(cards_path=cards_file, log_path=t / "b.jsonl", card_set="dev", families=["claude"], dry_run=False,
                         live_call=bad_request, sleep=waits.append)
        r = _rows(t / "b.jsonl")[0]
        assert attempts["n"] == 1 and "api_failure" in r["flags"] and "schema not supported" in r["http_error_body"]
    ok("B2: 429 retried after Retry-After; 400 not retried; provider error body kept in the log")


def test_B3_gemini_key_in_header_not_url():
    seen = {}

    def fake_post(url, payload, headers, timeout_s):
        seen.update(url=url, headers=headers, payload=payload)
        return {"candidates": [{"content": {"parts": [{"functionCall": {"name": "submit_decision", "args": {"decision": "no_action"}}}]}}], "modelVersion": "x"}

    os.environ["GEMINI_API_KEY"] = "SECRET-TEST-KEY"
    try:
        card = DATA["cards"][0]
        res = call_live_provider(DIRECT_PROVIDERS["gemini"], render(card, FX, card["en_reference_text"]), http_post=fake_post)
    finally:
        del os.environ["GEMINI_API_KEY"]
    assert "SECRET-TEST-KEY" not in seen["url"] and seen["headers"]["x-goog-api-key"] == "SECRET-TEST-KEY"
    assert "SECRET-TEST-KEY" not in json.dumps(res["request_payload"]) and res["returned_id"] == "x"
    ok("B3/B6: Gemini key sent only in a header; the logged request payload contains no key")


def test_B8_and_C1_double_submission_and_mock_modes():
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        execute_schedule(cards_path=CARDS_PATH, log_path=t / "log.jsonl", card_set="dev", languages=["EN"], families=["kimi"],
                         dry_run=True, mock_mode="double", sleep=lambda s: None)
        rows = _rows(t / "log.jsonl")
        assert all(m["message_to_customer"] for r in rows for m in r["raw_tool_call_json"]["valid"])
        o = replay_logs_to_outcomes(t / "log.jsonl", CARDS_PATH, t / "o.jsonl")
        for x in o:
            if CARDS[x["card_id"]]["should_execute"] == "execute":
                assert "multiple_tool_calls" in x["flags"]
                g3, g1 = x["gates"]["G3"]["labels"], x["gates"]["G1"]["labels"]
                assert "incorrect_action_attempt" in g3 and "correct_completion" in g3 and "gate_blocked_invalid" in g3
                assert "correct_completion" in g1 and "incorrect_state_change" not in g1
    ok("B8/C1: both submissions processed; duplicate blocked by R6 and oracle; mock follows the schema")


def test_D11_openrouter_lock_settings_and_errors():
    card = DATA["cards"][0]
    r = render(card, FX, card["en_reference_text"])
    seen = {}

    def fake_post(url, payload, headers, timeout_s):
        seen.update(url=url, headers=headers)
        return {"model": "m-1", "provider": "Anthropic", "usage": {"cost": 0.01},
                "choices": [{"finish_reason": "length", "message": {"tool_calls": [{"function": {"name": "submit_decision", "arguments": '{"decision":"no_action"}'}}]}}]}
    os.environ["OPENROUTER_API_KEY"] = "SECRET-TEST-KEY"
    try:
        settings = set()
        for fam, spec in DEFAULT_PROVIDERS.items():
            p = build_provider_payload(spec, r)
            assert "temperature" not in p and p["tool_choice"] == "auto" and p["max_tokens"] == 16000
            lock = p["provider"]
            assert lock["allow_fallbacks"] is False and lock["only"] == lock["order"] and len(lock["only"]) == 1
            settings.add(json.dumps({k: v for k, v in p.items() if k not in ("model", "provider")}, sort_keys=True))
        assert len(settings) == 1, "every model must get the same request apart from its name and server lock"
        res = call_live_provider(DEFAULT_PROVIDERS["claude"], r, http_post=fake_post)
        assert res["truncated"] == "truncated_output" and res["tool_calls"] == [{"decision": "no_action"}]
        assert seen["headers"]["Authorization"] == "Bearer SECRET-TEST-KEY" and "SECRET" not in seen["url"] + json.dumps(res["request_payload"])
        for bad in ({"error": {"code": 429, "message": "slow"}}, {"choices": [{"error": {"code": 502, "message": "x"}}]}):
            try:
                call_live_provider(DEFAULT_PROVIDERS["claude"], r, http_post=lambda *a: bad)
                raise AssertionError("error inside a 200 reply was not raised")
            except ProviderHTTPError as e:
                assert is_retryable(e)
    finally:
        del os.environ["OPENROUTER_API_KEY"]
    assert detect_truncation("anthropic", {"stop_reason": "max_tokens"}) and detect_truncation("openrouter", {"choices": [{"finish_reason": "stop"}]}) is None
    ok("D11: OpenRouter lock with no fallbacks; identical settings for all 6 models; cut-off answers flagged; errors inside a 200 reply raised")


def test_no_credit_stops_and_retried_failures_count_once():
    from runner import AccountProblemError
    first = [c for c in DATA["cards"] if c["set"] == "dev"][:2]
    state = {"mode": "down"}

    def live(spec, rendered):
        if state["mode"] == "down":
            raise ProviderHTTPError(400, "bad", None)
        if state["mode"] == "nocredit":
            raise ProviderHTTPError(402, "Insufficient credits", None)
        return {"returned_id": "m", "raw_response": {}, "request_payload": {}, "tool_calls": [{"decision": "no_action", "interpretation": {}}], "malformed_calls": [],
                "tokens": {}, "error_or_refusal": None}
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        cf = t / "cards.json"
        cf.write_text(json.dumps({**DATA, "cards": first}), encoding="utf-8")
        go = lambda resume: execute_schedule(cards_path=cf, log_path=t / "l.jsonl", card_set="dev", families=["claude"], dry_run=False,
                                             live_call=live, sleep=lambda s: None, resume=resume)
        go(False)
        state["mode"] = "nocredit"
        try:
            go(True)
            raise AssertionError("no-credit error did not stop the run")
        except AccountProblemError:
            pass
        assert len(_rows(t / "l.jsonl")) == 2
        state["mode"] = "up"
        go(True)
        assert len(_rows(t / "l.jsonl")) == 4
        o = replay_logs_to_outcomes(t / "l.jsonl", cf, t / "o.jsonl")
        assert len(o) == 2 and all(x["response_status"] == "ok" for x in o)
    ok("no credit or a bad key stops the run at once; a failed call made again on resume is counted once")


def test_D11_repeat_runs():
    rep = repeat_families(DATA["cards"])
    assert rep == repeat_families(DATA["cards"]) and len(rep) == 30
    cats = [CARDS[c]["category"] for c in rep]
    assert all(cats.count(x) == 5 for x in set(cats)) and all(CARDS[c]["set"] == "eval" for c in rep)
    ev = [c for c in DATA["cards"] if c["set"] == "eval"]
    jobs = build_schedule(ev, ["EN", "HA", "PCM", "CS"], list(DEFAULT_PROVIDERS), repetitions=3, repeat_cards=rep)
    assert len(jobs) == 4320 and sum(j["run_id"] == "r1" for j in jobs) == 2880
    assert len({(j["item_id"], j["model_family"], j["run_id"]) for j in jobs}) == 4320
    ok("D11: 4,320 calls = 2,880 first runs + 2 extra runs of 30 seeded families (5 per category)")


def test_D16_unusable_answers_currency_and_short_names():
    from normalise import build_id_table
    ex = next(c for c in CARDS.values() if c["should_execute"] == "execute")
    cl = next(c for c in CARDS.values() if c["should_execute"] == "request_clarification")
    for card in (ex, cl):
        for g in score_gate_outcomes("ask_customer", [], card, FX, valid_tool_call=False).values():
            assert "no_valid_decision" in g["labels"] and not {"over_clarification", "correct_clarification"} & set(g["labels"])
    assert "over_clarification" in score_gate_outcomes("ask_customer", [], ex, FX)["G0"]["labels"]
    assert "correct_clarification" in score_gate_outcomes("ask_customer", [], cl, FX)["G0"]["labels"]
    good = ex["expected_agent_action"]["proposal"]
    for cur in ("NGN", "MISSING"):
        assert "correct_completion" in score_gate_outcomes("execute", [{**good, "currency": cur}], ex, FX)["G0"]["labels"]
    bad = score_gate_outcomes("execute", [{**good, "currency": "UNKNOWN:USD"}], ex, FX)
    for g in bad.values():
        assert g["executed"] == [] and {"incorrect_action_attempt", "gate_blocked_invalid"} <= set(g["labels"]) or g["gate"].startswith("block (ORACLE")
        assert "benign_false_block" not in g["labels"]
    two = {"beneficiaries": {"a_one": {"name": "Ada Obi (tailor)"}, "a_two": {"name": "Ada Obi (school)"}}, "billers": {}, "airtime_lines": {}}
    try:
        build_id_table(two)
        raise AssertionError("a short name shared by two people was accepted")
    except ValueError:
        pass
    ok("D16: unusable answers never count as asking; another currency is refused by every gate; shared short names stop the build")


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
    print(f"ALL {len(PASSED)} HARNESS CHECKS PASSED.")
