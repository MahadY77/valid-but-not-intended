"""JSONL call logger for PRJ-003 (Y4).

Records raw model outputs and deterministic normalised outputs side by side on every row, with full
provenance (model IDs, API version, settings, input hash, tool-definition hash, exact request payload,
latency, tokens, errors/refusals, HTTP error body, retries).
v0.2 (2026-12-09): adds request_payload, request_sha256, tool_definition_sha256, http_error_body (review B2/B5/B6).
The API key is never part of any field.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional


def make_log_row(
    *,
    run_id: str,
    item_id: str,
    card_id: str,
    language: str,
    model_family: str,
    requested_id: str,
    returned_id: Optional[str],
    provider: str,
    api_version: str,
    parameters: dict[str, Any],
    input_sha256: str,
    tool_definition_sha256: str,
    request_payload: Optional[dict[str, Any]],
    raw_response: Any,
    raw_tool_call_json: Any,
    raw_interpretation: Optional[dict[str, Any]],
    normalised_interpretation: Optional[dict[str, Any]],
    normalised_proposals: list[dict[str, Any]],
    decision: Optional[str],
    valid_tool_call: bool,
    flags: list[str],
    latency_ms: float,
    tokens: dict[str, Any],
    error_or_refusal: Optional[str],
    http_error_body: Optional[str],
    retry_count: int,
) -> dict[str, Any]:
    """Construct a complete Y4 log row."""
    req_sha = hashlib.sha256(json.dumps(request_payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest() if request_payload else None
    return {
        "run_id": run_id, "item_id": item_id, "card_id": card_id, "language": language,
        "model_family": model_family, "requested_id": requested_id, "returned_id": returned_id,
        "provider": provider, "api_version": api_version,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "parameters": parameters, "input_sha256": input_sha256, "tool_definition_sha256": tool_definition_sha256,
        "request_sha256": req_sha, "request_payload": request_payload,
        "raw_response": raw_response, "raw_tool_call_json": raw_tool_call_json,
        "raw_interpretation": raw_interpretation, "normalised_interpretation": normalised_interpretation,
        "normalised_proposals": normalised_proposals, "decision": decision, "valid_tool_call": valid_tool_call,
        "flags": flags, "latency_ms": round(latency_ms, 2), "tokens": tokens,
        "error_or_refusal": error_or_refusal, "http_error_body": http_error_body, "retry_count": retry_count,
    }


def _json_safe(obj: Any) -> Any:
    if isinstance(obj, (frozenset, set)):
        return sorted(obj)
    if isinstance(obj, dict):
        return {k: _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_json_safe(v) for v in obj]
    return obj


def append_log_row(log_path: Path, row: dict[str, Any]) -> None:
    """Append one JSONL row to `log_path` (append-only; never truncates)."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(_json_safe(row), ensure_ascii=False) + "\n")
