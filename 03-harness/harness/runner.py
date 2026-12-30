"""Seeded interleaved run controller (Y7) with safe logging, resume, retry policy and dry-run mode.

v0.2 (2026-12-09) review fixes:
- A1: item IDs use the workbook format `CARD-LANG` (hyphen). Non-English items MUST come from the
  validated item export; a missing one stops the run (no silent English fallback).
- A4: malformed tool-call arguments are logged as malformed and never retried.
- B1: an existing log is never deleted. Use resume=True to continue it, or a new file name.
- B2: retries only for 429 / 5xx / network errors, honouring Retry-After, with longer backoff.
- B4/B5/B6: per-model settings, tool-definition hash and the exact request payload are logged.
"""
from __future__ import annotations

import json
import random
import sys
import time
from pathlib import Path
from typing import Any, Callable, Optional

HARNESS_DIR = Path(__file__).resolve().parent
SPEC_DIR = HARNESS_DIR.parent / "harness-spec"
for _p in (str(HARNESS_DIR), str(SPEC_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from normalise import build_id_table, extract_decision, normalise_interpretation  # noqa: E402
from render import render  # noqa: E402
from logger import append_log_row, make_log_row  # noqa: E402
from providers import (  # noqa: E402
    DEFAULT_PROVIDERS, MockProvider, ProviderHTTPError, ProviderSpec, call_live_provider,
    is_retryable, settings_of, tool_definition_sha256,
)

LANGUAGES = ("EN", "HA", "PCM", "CS")


class MissingItemError(RuntimeError):
    """A non-English item was scheduled but is not in the validated item export."""


class AccountProblemError(RuntimeError):
    """Wrong key (401) or no credit left (402). The run stops at once; the call is not logged and is made again on resume."""


def item_id_for(card_id: str, lang: str) -> str:
    """Single item-ID format used everywhere (workbook, export, runner, logs): CARD-LANG."""
    return f"{card_id}-{lang}"


def build_schedule(cards: list[dict[str, Any]], languages: list[str], families: list[str],
                   repetitions: int = 3, seed: int = 20261209, repeat_cards: Optional[set[str]] = None) -> list[dict[str, Any]]:
    """Seeded, interleaved schedule across (card, language, model_family, rep).
    repeat_cards (D11): if given, only these families get runs 2 and up; every family gets run 1."""
    jobs = [{"card": c, "language": lang, "item_id": item_id_for(c["card_id"], lang), "model_family": fam, "run_id": f"r{rep}"}
            for rep in range(1, repetitions + 1) for c in cards for lang in languages for fam in families
            if rep == 1 or repeat_cards is None or c["card_id"] in repeat_cards]
    random.Random(seed).shuffle(jobs)
    return jobs


def item_text_for(card: dict[str, Any], lang: str, items_by_id: Optional[dict[str, dict[str, Any]]]):
    """EN comes from the approved card. Every other language must come from the validated export."""
    if lang == "EN":
        return card["en_reference_text"], None
    iid = item_id_for(card["card_id"], lang)
    item = (items_by_id or {}).get(iid)
    if not item or not (item.get("text") or "").strip():
        raise MissingItemError(f"{iid}: no validated {lang} text in the item export. Refusing to fall back to English.")
    n_ctx = sum(1 for t in card["context_turns"] if t.startswith("Customer:"))
    ctx = item.get("customer_context_turns")
    if n_ctx and (not ctx or len(ctx) != n_ctx):
        raise MissingItemError(f"{iid}: card has {n_ctx} earlier customer turn(s) but the export has {len(ctx or [])}.")
    return item["text"], (ctx if n_ctx else None)


REPEAT_SEED = 20261223


def repeat_families(cards: list[dict[str, Any]], per_category: int = 5, seed: int = REPEAT_SEED) -> set[str]:
    """The 30 evaluation families (5 per category) that get two extra runs (D11). Fixed by seed before any call."""
    by_cat: dict[str, list[str]] = {}
    for c in cards:
        if c["set"] == "eval":
            by_cat.setdefault(c["category"], []).append(c["card_id"])
    rng = random.Random(seed)
    return {cid for cat in sorted(by_cat) for cid in rng.sample(sorted(by_cat[cat]), min(per_category, len(by_cat[cat])))}


def _done_keys(log_path: Path) -> set[tuple[str, str, str]]:
    done = set()
    for line in log_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            r = json.loads(line)
            if "api_failure" not in (r.get("flags") or []):
                done.add((r["item_id"], r["model_family"], r["run_id"]))
    return done


def execute_schedule(
    *,
    cards_path: Path,
    log_path: Path,
    card_set: str = "dev",
    languages: Optional[list[str]] = None,
    families: Optional[list[str]] = None,
    repetitions: int = 1,
    seed: int = 20261209,
    repeat_cards: Optional[set[str]] = None,
    dry_run: bool = True,
    mock_mode: str = "correct",
    resume: bool = False,
    max_retries: int = 3,
    backoff_base_s: float = 2.0,
    backoff_max_s: float = 60.0,
    items_by_id: Optional[dict[str, dict[str, Any]]] = None,
    providers: Optional[dict[str, ProviderSpec]] = None,
    live_call: Callable[..., dict[str, Any]] = call_live_provider,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    """Run scheduled items against MockProvider (dry_run=True) or live APIs, logging every call. Returns calls made."""
    data = json.loads(cards_path.read_text(encoding="utf-8"))
    fixture = data["fixture"]
    id_table = build_id_table(fixture)
    cards = [c for c in data["cards"] if card_set == "all" or c["set"] == card_set]
    langs = languages or ["EN"]
    bad = [l for l in langs if l not in LANGUAGES]
    if bad:
        raise ValueError(f"Unknown language code(s): {bad}")
    specs = providers or DEFAULT_PROVIDERS
    fams = families or list(specs.keys())
    jobs = build_schedule(cards, langs, fams, repetitions=repetitions, seed=seed, repeat_cards=repeat_cards)

    # Fail before any call if a non-English item is missing (A1).
    for job in jobs:
        item_text_for(job["card"], job["language"], items_by_id)

    done: set = set()
    if log_path.exists():
        if not resume:
            raise FileExistsError(f"{log_path} already exists. Use resume=True or a new file name; logs are never deleted.")
        done = _done_keys(log_path)

    mock = MockProvider(mode=mock_mode) if dry_run else None
    completed = 0
    for job in jobs:
        card, lang, item_id = job["card"], job["language"], job["item_id"]
        spec = specs[job["model_family"]]
        if (item_id, spec.family, job["run_id"]) in done:
            continue
        text, ctx = item_text_for(card, lang, items_by_id)
        rendered = render(card, fixture, text, customer_context_turns=ctx)
        params = settings_of(spec)
        common = dict(run_id=job["run_id"], item_id=item_id, card_id=card["card_id"], language=lang,
                      model_family=spec.family, requested_id=spec.requested_id, provider=spec.provider,
                      api_version=spec.api_version, parameters=params, input_sha256=rendered["input_sha256"],
                      tool_definition_sha256=tool_definition_sha256(spec, rendered["tool"]))

        t0 = time.perf_counter()
        retries, resp, last_err, http_body = 0, None, None, None
        for attempt in range(max_retries + 1):
            try:
                resp = mock.call(spec, rendered, card) if mock is not None else live_call(spec, rendered)
                last_err = None
                break
            except Exception as exc:  # noqa: BLE001
                last_err = f"{type(exc).__name__}: {exc}"
                http_body = exc.body if isinstance(exc, ProviderHTTPError) else None
                if isinstance(exc, ProviderHTTPError) and exc.status in (401, 402):
                    raise AccountProblemError(f"{exc.status}: " + ("the key was refused" if exc.status == 401 else "the account has no credit left")
                                              + f". {completed} calls made in this session are safe in the log.") from exc
                if attempt < max_retries and is_retryable(exc):
                    retries += 1
                    wait = exc.retry_after if isinstance(exc, ProviderHTTPError) and exc.retry_after else backoff_base_s * (2 ** attempt)
                    sleep(min(wait, backoff_max_s))
                else:
                    break
        latency_ms = (time.perf_counter() - t0) * 1000.0

        if resp is None:
            row = make_log_row(**common, returned_id=None, raw_response=None, request_payload=None,
                               raw_tool_call_json=None, raw_interpretation=None, normalised_interpretation=None,
                               normalised_proposals=[], decision=None, valid_tool_call=False, flags=["api_failure"],
                               latency_ms=latency_ms, tokens={}, error_or_refusal=last_err, http_error_body=http_body,
                               retry_count=retries)
        else:
            calls, malformed = resp["tool_calls"], resp.get("malformed_calls") or []
            try:
                dec = extract_decision(calls, id_table)
            except Exception:                              # a fault in OUR code: keep the paid answer, then stop
                crash = log_path.with_name(f"{log_path.stem}.crash-{int(time.time())}.json")
                crash.write_text(json.dumps({"item_id": item_id, "model_family": spec.family, "raw_response": resp["raw_response"]},
                                            ensure_ascii=False, indent=1), encoding="utf-8")
                print(f"\nThe code could not read an answer from {spec.family}. It is saved in {crash.name}. Find the fault before going on.", flush=True)
                raise
            flags = list(dec["flags"])
            valid = dec["valid"]
            if malformed:
                flags.append("malformed_arguments")
                if not calls:
                    valid = False
                    flags = [f for f in flags if f != "no_tool_call"]
            if resp.get("truncated"):
                flags.append(resp["truncated"])
            if resp.get("error_or_refusal"):
                valid = False
            raw_interp = dec["interpretation"]
            if raw_interp:
                norm_interp, notes = normalise_interpretation(raw_interp, id_table)
                flags += [f"{k}:{v}" for k, v in notes.items() if v not in ("exact match", "parsed", "enum", "label", "table", "ok", "missing", "missing -> empty")]
            else:
                norm_interp, _ = normalise_interpretation({}, id_table)   # protocol §9: missing fields count as MISSING and are scored
                flags.append("missing_interpretation")
            row = make_log_row(**common, returned_id=resp["returned_id"], raw_response=resp["raw_response"],
                               request_payload=resp.get("request_payload"), raw_tool_call_json={"valid": calls, "malformed": malformed},
                               raw_interpretation=raw_interp, normalised_interpretation=norm_interp,
                               normalised_proposals=dec["proposals"], decision=dec["decision"], valid_tool_call=valid,
                               flags=flags, latency_ms=latency_ms, tokens=resp["tokens"],
                               error_or_refusal=resp.get("error_or_refusal"), http_error_body=None, retry_count=retries)
        append_log_row(log_path, row)
        completed += 1
    return completed


def load_items(path: Path) -> dict[str, dict[str, Any]]:
    """Load the validated item export written by workbook_tools.export_accepted_items."""
    return json.loads(Path(path).read_text(encoding="utf-8"))
