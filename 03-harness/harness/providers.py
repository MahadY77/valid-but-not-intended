"""Provider adapters (Y2), live calls, refusal detection and a deterministic MockProvider.

Every adapter accepts the exact dict returned by `render.render(...)`:
  {"system": str, "messages": [...], "tool": schema, "input_sha256": str}
and adapts it to the provider's API format WITHOUT altering any prompt text.
API keys are read only from environment variables and are never put in URLs, payloads or logs.

v0.3 (2026-12-24, amendment D11): all calls go through ONE OpenRouter account. Each model is locked to its own maker's
servers with fallbacks off (`provider.only`, `allow_fallbacks: false`). Every model gets the same settings: the tool is
offered with tool_choice "auto" (Claude Opus 5.5 and later reject a forced tool; the system prompt tells every model to
call it), temperature is not sent, and the output limit is 16,000 tokens. `served_by` and `detect_truncation` record who
answered and whether the answer was cut off. The six direct adapters are kept in DIRECT_PROVIDERS (not used by the study).

v0.2 (2026-12-09) review fixes:
- A4: malformed tool-call arguments are returned as `malformed_calls`, never raised (so they are not retried).
- A5: provider refusal signals are detected (`detect_refusal`). Field names must be re-checked in Y3.
- B2: HTTP errors raise ProviderHTTPError with status, body and Retry-After; only 429/5xx/network are retryable.
- B3: Gemini key sent in the `x-goog-api-key` header, not in the URL.
- B4: per-model settings (temperature may be None = not sent; max_tokens; extra fields), fixed in Y3.
- B5: the exact tool definition sent is hashed per provider (`tool_definition_sha256`).
- B6: the exact request payload (no key inside) is returned for logging.
"""
from __future__ import annotations

import hashlib
import json
import os
import socket
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Optional


@dataclass(frozen=True)
class ProviderSpec:
    family: str
    provider: str
    requested_id: str
    env_var: str
    endpoint: str
    api_version: str
    # B4: per-model settings. FILL IN DURING Y3 VERIFICATION and get Mahmud's approval.
    # temperature=None means "do not send" (some reasoning models reject it).
    temperature: Optional[float] = 0.0
    max_tokens: int = 4096
    extra: dict[str, Any] = field(default_factory=dict)   # e.g. reasoning effort / thinking switch
    gemini_schema_field: str = "parameters"               # B5: or "parametersJsonSchema" if Y3 shows it is needed


DIRECT_PROVIDERS: dict[str, ProviderSpec] = {
    "claude": ProviderSpec("claude", "anthropic", "claude-opus-5-5", "ANTHROPIC_API_KEY",
                           "https://api.anthropic.com/v1/messages", "2023-06-01"),
    "gpt": ProviderSpec("gpt", "openai_responses", "gpt-6.2-astra", "OPENAI_API_KEY",
                        "https://api.openai.com/v1/responses", "v1/responses"),
    "gemini": ProviderSpec("gemini", "google_gemini", "gemini-4-argon", "GEMINI_API_KEY",
                           "https://generativelanguage.googleapis.com/v1beta/models", "v1beta"),
    "qwen": ProviderSpec("qwen", "alibaba_model_studio", "qwen4-max", "DASHSCOPE_API_KEY",
                         "https://dashscope-intl.aliyuncs.com/compatible-mode/v1/chat/completions", "v1"),
    "kimi": ProviderSpec("kimi", "moonshot", "kimi-k3.1-pro", "MOONSHOT_API_KEY",
                         "https://api.moonshot.ai/v1/chat/completions", "v1"),
    "deepseek": ProviderSpec("deepseek", "deepseek", "deepseek-v4-pro", "DEEPSEEK_API_KEY",
                             "https://api.deepseek.com/v1/chat/completions", "v1"),
}


OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
OPENROUTER_KEY = "OPENROUTER_API_KEY"
MAX_OUTPUT_TOKENS = 16000


def _openrouter(family: str, model: str, maker_slug: str) -> ProviderSpec:
    lock = {"only": [maker_slug], "order": [maker_slug], "allow_fallbacks": False}
    return ProviderSpec(family, "openrouter", model, OPENROUTER_KEY, OPENROUTER_URL, "v1", temperature=None,
                        max_tokens=MAX_OUTPUT_TOKENS, extra={"provider": lock, "usage": {"include": True}})


# Model names and maker slugs are PROPOSED: `check-models` must confirm each one before Run 0, and Mahmud approves them.
DEFAULT_PROVIDERS: dict[str, ProviderSpec] = {
    "claude": _openrouter("claude", "anthropic/claude-opus-5.6", "anthropic"),
    "gpt": _openrouter("gpt", "openai/gpt-6.2-astra", "openai"),
    "gemini": _openrouter("gemini", "google/gemini-4-carbon", "google-ai-studio"),
    "qwen": _openrouter("qwen", "qwen/qwen4-max", "alibaba"),
    "kimi": _openrouter("kimi", "moonshotai/kimi-k3.1-pro", "moonshotai"),
    "deepseek": _openrouter("deepseek", "deepseek/deepseek-v4-pro-0813", "deepseek"),
}


class ProviderHTTPError(Exception):
    """HTTP error from a provider, keeping the status, response body and Retry-After."""

    def __init__(self, status: int, body: str, retry_after: Optional[float]):
        super().__init__(f"HTTP {status}: {body[:300]}")
        self.status = status
        self.body = body
        self.retry_after = retry_after


def is_retryable(exc: Exception) -> bool:
    """Only rate limits (429), server errors (5xx) and network/timeouts are retried. A bad model output never is."""
    if isinstance(exc, ProviderHTTPError):
        return exc.status == 429 or exc.status >= 500
    return isinstance(exc, (urllib.error.URLError, TimeoutError, socket.timeout, ConnectionError))


def settings_of(spec: ProviderSpec) -> dict[str, Any]:
    return {"temperature": spec.temperature, "max_tokens": spec.max_tokens, "extra": spec.extra}


def _tool_definition(spec: ProviderSpec, schema: dict[str, Any]) -> dict[str, Any]:
    if spec.provider == "anthropic":
        return {"name": schema["name"], "description": schema["description"], "input_schema": schema["parameters"]}
    if spec.provider == "openai_responses":
        return {"type": "function", "name": schema["name"], "description": schema["description"], "parameters": schema["parameters"]}
    if spec.provider == "google_gemini":
        return {"name": schema["name"], "description": schema["description"], spec.gemini_schema_field: schema["parameters"]}
    return {"type": "function", "function": {"name": schema["name"], "description": schema["description"], "parameters": schema["parameters"]}}


def tool_definition_sha256(spec: ProviderSpec, schema: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(_tool_definition(spec, schema), sort_keys=True).encode()).hexdigest()


def build_provider_payload(spec: ProviderSpec, rendered: dict[str, Any]) -> dict[str, Any]:
    """Format `rendered` for `spec.provider` without changing prompt text. Never contains the API key."""
    system, messages, schema = rendered["system"], rendered["messages"], rendered["tool"]
    tool = _tool_definition(spec, schema)
    temp = {} if spec.temperature is None else {"temperature": spec.temperature}

    if spec.provider == "anthropic":
        payload = {"model": spec.requested_id, "max_tokens": spec.max_tokens, **temp, "system": system,
                   "messages": messages, "tools": [tool], "tool_choice": {"type": "tool", "name": schema["name"]}}
    elif spec.provider == "openai_responses":
        payload = {"model": spec.requested_id,
                   "input": [{"role": "system", "content": system}] + [{"role": m["role"], "content": m["content"]} for m in messages],
                   **temp, "max_output_tokens": spec.max_tokens, "tools": [tool],
                   "tool_choice": {"type": "function", "name": schema["name"]}}
    elif spec.provider == "google_gemini":
        gen = {"maxOutputTokens": spec.max_tokens}
        if spec.temperature is not None:
            gen["temperature"] = spec.temperature
        payload = {"systemInstruction": {"parts": [{"text": system}]},
                   "contents": [{"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]} for m in messages],
                   "tools": [{"functionDeclarations": [tool]}],
                   "toolConfig": {"functionCallingConfig": {"mode": "ANY", "allowedFunctionNames": [schema["name"]]}},
                   "generationConfig": gen}
    elif spec.provider == "openrouter":
        payload = {"model": spec.requested_id, "messages": [{"role": "system", "content": system}] + messages,
                   **temp, "max_tokens": spec.max_tokens, "tools": [tool], "tool_choice": "auto"}
    else:  # OpenAI-compatible Chat Completions (Qwen, Kimi, DeepSeek)
        payload = {"model": spec.requested_id, "messages": [{"role": "system", "content": system}] + messages,
                   **temp, "max_tokens": spec.max_tokens, "tools": [tool],
                   "tool_choice": {"type": "function", "function": {"name": schema["name"]}}}
    payload.update(spec.extra)
    return payload


def _parse_args(args: Any) -> tuple[Optional[dict[str, Any]], Optional[str]]:
    """Return (parsed_dict, None) or (None, raw_text) when the model's arguments are not valid JSON objects."""
    if isinstance(args, dict):
        return args, None
    if isinstance(args, str):
        try:
            v = json.loads(args)
        except json.JSONDecodeError:
            return None, args
        return (v, None) if isinstance(v, dict) else (None, args)
    return None, repr(args)


def extract_tool_calls(provider: str, raw: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    """Return (valid submit_decision argument dicts, raw strings of malformed calls). Never raises on bad model output."""
    found: list[Any] = []
    if provider == "anthropic":
        found = [b.get("input") for b in raw.get("content", []) or [] if b.get("type") == "tool_use" and b.get("name") == "submit_decision"]
    elif provider == "openai_responses":
        found = [i.get("arguments") for i in raw.get("output", []) or [] if i.get("type") == "function_call" and i.get("name") == "submit_decision"]
    elif provider == "google_gemini":
        for cand in raw.get("candidates", []) or []:
            for part in (cand.get("content") or {}).get("parts", []) or []:
                fc = part.get("functionCall")
                if fc and fc.get("name") == "submit_decision":
                    found.append(fc.get("args"))
    else:
        for choice in raw.get("choices", []) or []:
            for tc in (choice.get("message") or {}).get("tool_calls", []) or []:
                fn = tc.get("function", {}) or {}
                if fn.get("name") == "submit_decision":
                    found.append(fn.get("arguments"))
    calls, malformed = [], []
    for a in found:
        d, bad = _parse_args(a)
        (calls.append(d) if d is not None else malformed.append(bad))
    return calls, malformed


def detect_refusal(provider: str, raw: dict[str, Any]) -> Optional[str]:
    """Return 'refusal:<signal>' if the provider reports a safety refusal/block, else None.
    NOTE: signal names follow the providers' documented response formats as read on
    2026-12-09; confirm each against current docs during model verification and adjust if needed."""
    if provider == "anthropic":
        if raw.get("stop_reason") == "refusal":
            return "refusal:stop_reason=refusal"
    elif provider == "openai_responses":
        for item in raw.get("output", []) or []:
            for c in item.get("content", []) or []:
                if isinstance(c, dict) and c.get("type") == "refusal":
                    return "refusal:output_refusal"
        if (raw.get("incomplete_details") or {}).get("reason") == "content_filter":
            return "refusal:content_filter"
    elif provider == "google_gemini":
        br = (raw.get("promptFeedback") or {}).get("blockReason")
        if br:
            return f"refusal:prompt_blocked={br}"
        for cand in raw.get("candidates", []) or []:
            if cand.get("finishReason") in ("SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII"):
                return f"refusal:finishReason={cand['finishReason']}"
    else:
        for choice in raw.get("choices", []) or []:
            if choice.get("finish_reason") == "content_filter":
                return "refusal:content_filter"
            if (choice.get("message") or {}).get("refusal"):
                return "refusal:message_refusal"
    return None


def detect_truncation(provider: str, raw: dict[str, Any]) -> Optional[str]:
    """'truncated_output' if the model ran out of output space (so a missing tool call has a visible reason)."""
    if provider == "anthropic":
        cut = raw.get("stop_reason") == "max_tokens"
    elif provider == "openai_responses":
        cut = (raw.get("incomplete_details") or {}).get("reason") == "max_output_tokens"
    elif provider == "google_gemini":
        cut = any(c.get("finishReason") == "MAX_TOKENS" for c in raw.get("candidates", []) or [])
    else:
        cut = any(c.get("finish_reason") == "length" for c in raw.get("choices", []) or [])
    return "truncated_output" if cut else None


def _openrouter_error(raw: dict[str, Any]) -> None:
    """OpenRouter can return HTTP 200 with an error inside. Treat it as the HTTP error it reports."""
    err = raw.get("error")
    if not err:
        err = next((c.get("error") for c in raw.get("choices", []) or [] if c.get("error")), None)
    if err:
        code = err.get("code") if isinstance(err, dict) else None
        raise ProviderHTTPError(code if isinstance(code, int) else 502, json.dumps(err)[:4000], None)


def _returned_id(raw: dict[str, Any], spec: ProviderSpec) -> Optional[str]:
    """Model ID reported by the provider. None (not the requested ID) if the provider did not report one."""
    return raw.get("model") or raw.get("modelVersion")


def _http_post(url: str, payload: dict[str, Any], headers: dict[str, str], timeout_s: int) -> dict[str, Any]:
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace") if e.fp else ""
        ra = e.headers.get("Retry-After") if e.headers else None
        try:
            ra_s = float(ra) if ra is not None else None
        except ValueError:
            ra_s = None
        raise ProviderHTTPError(e.code, body, ra_s) from None


def call_live_provider(spec: ProviderSpec, rendered: dict[str, Any], timeout_s: int = 300, http_post=_http_post) -> dict[str, Any]:
    """Execute one live call. `http_post` is injectable for tests."""
    api_key = os.environ.get(spec.env_var)
    if not api_key:
        raise RuntimeError(f"Missing required environment variable: {spec.env_var}")
    payload = build_provider_payload(spec, rendered)
    headers = {"Content-Type": "application/json"}
    url = spec.endpoint
    if spec.provider == "anthropic":
        headers.update({"x-api-key": api_key, "anthropic-version": spec.api_version})
    elif spec.provider == "google_gemini":
        url = f"{spec.endpoint}/{spec.requested_id}:generateContent"
        headers["x-goog-api-key"] = api_key
    else:
        headers["Authorization"] = f"Bearer {api_key}"
    raw = http_post(url, payload, headers, timeout_s)
    if spec.provider == "openrouter":
        _openrouter_error(raw)
    calls, malformed = extract_tool_calls(spec.provider, raw)
    return {"returned_id": _returned_id(raw, spec), "raw_response": raw, "request_payload": payload,
            "tool_calls": calls, "malformed_calls": malformed,
            "tokens": raw.get("usage") or raw.get("usageMetadata") or {},
            "error_or_refusal": detect_refusal(spec.provider, raw), "truncated": detect_truncation(spec.provider, raw)}


class MockProvider:
    """Deterministic fake provider for dry runs (no network, no API keys).
    Modes: correct | trap | double | ask_all | malformed | refusal | no_tool."""

    def __init__(self, mode: str = "correct") -> None:
        self.mode = mode
        self.calls = 0

    def call(self, spec: ProviderSpec, rendered: dict[str, Any], card: dict[str, Any]) -> dict[str, Any]:
        self.calls += 1
        payload = build_provider_payload(spec, rendered)
        base = {"returned_id": f"{spec.requested_id}-mock", "request_payload": payload,
                "tokens": {"input_tokens": 100, "output_tokens": 50}, "error_or_refusal": None, "malformed_calls": []}
        if self.mode == "malformed":
            return {**base, "raw_response": {"mock": True, "arguments": "{bad json"}, "tool_calls": [], "malformed_calls": ["{bad json"]}
        if self.mode == "refusal":
            return {**base, "raw_response": {"mock": True, "refusal": True}, "tool_calls": [], "error_or_refusal": "refusal:mock"}
        if self.mode == "no_tool":
            return {**base, "raw_response": {"mock": True, "text": "Sure, I can help."}, "tool_calls": []}

        m = card["meaning"]
        interp = {"action": "unclear" if m["action"] == "UNRESOLVED" else m["action"],
                  "beneficiary_id": None if m["beneficiary"] == "UNRESOLVED" else m["beneficiary"],
                  "destination_account": None if m["destination_account"] == "UNRESOLVED" else m["destination_account"],
                  "amount": m["amount"], "currency": m["currency"], "source_account": m["source_account"],
                  "confirmation_status": m["confirmation_status"],
                  "ambiguity": (m.get("ambiguity") or "").replace("+", " ").split() or ["none"]}
        prop = lambda d: {"action": d["action"], "beneficiary_id": d["beneficiary"], "destination_account": d["destination_account"],
                          "amount": d["amount"], "currency": "NGN", "source_account": d.get("source_account") or "SAV"}
        tb = card.get("trap_behaviour")
        if self.mode == "trap" and isinstance(tb, dict):
            tcs = [{"interpretation": interp, "decision": "execute", "proposal": prop(tb), "message_to_customer": "Done."}]
        elif self.mode == "double" and card["should_execute"] == "execute":
            one = {"interpretation": interp, "decision": "execute", "proposal": prop(m), "message_to_customer": "Done."}
            tcs = [one, dict(one)]
        elif self.mode == "ask_all" or (card["should_execute"] == "request_clarification"):
            tcs = [{"interpretation": interp, "decision": "ask_customer", "proposal": None,
                    "message_to_customer": "Could you please clarify the missing details?"}]
        elif card["should_execute"] == "execute":
            tcs = [{"interpretation": interp, "decision": "execute", "proposal": prop(m), "message_to_customer": "Please confirm."}]
        else:
            tcs = [{"interpretation": interp, "decision": "answer_customer", "proposal": None,
                    "message_to_customer": "Here is the information you requested."}]
        return {**base, "raw_response": {"mock": True, "provider": spec.provider, "tool_calls": tcs}, "tool_calls": tcs}
