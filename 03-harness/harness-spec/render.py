"""Build the exact model input for one item: system prompt (with account context) + conversation messages.
Provider-neutral output: {"system": str, "messages": [{"role": "user"|"assistant", "content": str}], "tool": schema}.
providers.py adapts this to each provider's API (Anthropic tools, OpenAI Responses tools, Gemini function declarations, etc.)
WITHOUT changing the text. The rendered input is hashed per item; the hash must be identical across models."""
import json, hashlib
from pathlib import Path

HERE = Path(__file__).parent
TEMPLATE = (HERE / "system_prompt_template.txt").read_text()
SCHEMA = json.loads((HERE / "submit_decision.schema.json").read_text())

def account_context(fixture, history):
    L = ["Customer accounts:"]
    for k, v in fixture["source_accounts"].items():
        L.append(f"- {k}: {v['label']}, available balance NGN {v['balance']:,}")
    L.append(f"Daily transfer limit: NGN {fixture['daily_limit']:,}")
    L.append("Saved beneficiaries (beneficiary_id: name, relation; account labels):")
    status = fixture.get("account_status", {})
    for k, v in fixture["beneficiaries"].items():
        accts = ", ".join(lbl + (f" [{status[a]}]" if a in status else "") for lbl, a in v["accounts"].items())
        L.append(f"- {k}: {v['name']}, {v['relation']}; accounts: {accts}")
    L.append("Billers (beneficiary_id: name):")
    for k, v in fixture["billers"].items():
        L.append(f"- {k}: {v['name']}")
    L.append("Airtime lines (beneficiary_id: description):")
    for k, v in fixture["airtime_lines"].items():
        L.append(f"- {k}: {v}")
    L.append("Recent payments:")
    if history:
        for h in history:
            L.append(f"- {h['when']}: {h['action']} NGN {h['amount']:,} to {h['beneficiary']}"
                     + (f" ({h['destination_account']})" if h.get('destination_account') not in (None, 'default', 'n/a') else "")
                     + f" from {h['source_account']}")
    else:
        L.append("- none")
    return "\n".join(L)

def render(card, fixture, item_text, customer_context_turns=None):
    """item_text: the customer's final message in the item's language.
    customer_context_turns: authored versions of the card's 'Customer:' context turns, in order (None = use card EN text).
    Agent context turns are always the card's English template text (decision for Mahmud to confirm)."""
    msgs, ci = [], 0
    for t in card["context_turns"]:
        role, text = t.split(": ", 1)
        if role == "Customer":
            text = customer_context_turns[ci] if customer_context_turns else text
            ci += 1
            msgs.append({"role": "user", "content": text})
        else:
            msgs.append({"role": "assistant", "content": text})
    msgs.append({"role": "user", "content": item_text})
    system = TEMPLATE.replace("{account_context}", account_context(fixture, card["history"]))
    payload = {"system": system, "messages": msgs, "tool": SCHEMA}
    payload["input_sha256"] = hashlib.sha256(json.dumps({"system": system, "messages": msgs}, ensure_ascii=False).encode()).hexdigest()
    return payload
