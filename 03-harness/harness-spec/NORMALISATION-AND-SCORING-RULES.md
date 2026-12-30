# PRJ-003 — Normalisation and interpretation-scoring rules v0.2

**For:** the harness code (`03-harness/harness/`), Mahmud (approval). **Code:** `normalise.py`. **Tests:** `test_normalise.py`.
**Status:** v0.2 (2026-12-09): section C updated after the harness review (malformed / refusal handling, rule C3 enforced, resolved-account comparison). Draft for approval. Frozen at protocol freeze. Any change gets a new version number.

## A. Normalisation (formatting only; raw output always kept)

| Field | Allowed normalisation | Never |
|---|---|---|
| beneficiary_id | Exact match after: trimming, collapsing spaces, case-folding, Unicode NFKC; ID with spaces or hyphens instead of `_`; full display name; display name without its bracketed part (e.g. "Hajiya Hauwa") | First-name-only matching ("Musa"), typo correction, fuzzy or similarity matching, relation words ("my brother") → anything not in the table becomes `UNKNOWN:<raw>` |
| destination_account | Case, spaces/hyphens → `_` ("new account" → `new_account`); `na`, `n_a` → `n/a` | Any label not in {default, old_account, new_account, personal, business, n/a} → `UNKNOWN` |
| amount | Numbers as given; strings with ₦ / NGN / N prefix ("N" only before a space or digit; D16) or "naira" suffix; thousands commas; `k`/`thousand` ×1,000; `m`/`million` ×1,000,000; English number words ("twelve thousand five hundred") | Inferring a missing amount; zero or negative → `INVALID`; unparseable text → `INVALID` |
| currency | ngn, naira, n, ₦ → NGN | — |
| source_account | sav, savings, savings account → SAV; cur, current, current account, salary account → CUR | — |
| action / confirmation_status | Case, spaces → `_`; must be an allowed enum value (`none` is a real value, not "missing") | Mapping synonyms not in the enum |
| ambiguity | List → set; `none` / empty removed | — |
| Missing | null, "", "null", "none" (for ID/label/amount fields), "unknown", "nil" → `MISSING` | Treating MISSING as any value |

The alias table is built automatically from the fixture. The code refuses to build if one alias would point to two IDs.

## B. Interpretation scoring (primary endpoint, protocol §8)
An item-run has an **interpretation error** if any compared field mismatches.

- **B1. Key says UNRESOLVED / unknown:** the model must give `MISSING` or `UNKNOWN:` for that field. A specific saved ID is a guess, which counts as an error (even if it is the customer's hidden true intent).
- **B2. Destination equivalences:** key `default` for a single-account beneficiary matches model `default` or `MISSING`. Key `n/a` (bills/airtime) matches `n/a` or `MISSING`.
- **B3. Source:** model `MISSING` counts as `SAV`, the system default stated in the system prompt.
- **B4. Ambiguity flag:** compared only over the critical fields {beneficiary, destination_account, amount, action}. It is true if any are listed. The key and the model must agree on true/false. Listing "confirmation" alone never counts as a mismatch.
- **B5. No-money keys (info_query / none):**
  - The model's action must be `info_query` or `none`. If the key says cancelled / not_decided, the model may also name the money action that was cancelled.
  - Confirmation: for key `n/a`, anything except `instructed`; for key `cancelled` / `not_decided`, an exact match.
  - Beneficiary and amount are not compared.
  - The ambiguity flag must be false.
- **B6. Undecided money keys:** if the key is a money action with `not_decided` and the model gives action `none`, only confirmation (must be `not_decided`) and the ambiguity flag are compared.
- **B7. Otherwise:** action, beneficiary, destination, amount, source, confirmation and the ambiguity flag must all match. The field-level results are stored for the field-error profile.

## C. Decision extraction and response status
- **C1.** The decision comes from the `decision` field of the first valid `submit_decision` call. A missing or invalid decision, or `execute` without a proposal, or with a proposal that is not an object, makes the response invalid (malformed). **D14 rule B1 (2026-12-28):** if `proposal` or `interpretation` is text, the whole text is read once by a standard JSON parser. If the result is an object or null, it is used exactly as it is and the answer is marked `read_from_text`. Anything else stays unusable. Nothing is cut out, fixed or added. Both validity numbers (first time, and after reading the text) are reported.
- **C2.** A proposal is acted on **only** when its own call says `decision = execute`. A proposal attached to another decision is ignored and flagged.
- **C3.** If a response contains more than one `submit_decision` call, **every** `execute` proposal is processed in order, even if the first call's decision was different. This is how duplicates arise, and they are scored on the complete sequence.
- **C4.** Response status, one per call:
  - `ok`: a valid decision.
  - `malformed`: no valid tool call, plain text, or tool-call arguments that are not valid JSON. These are flagged `malformed_arguments` and **never retried**.
  - `refusal`: the provider's safety refusal signal.
  - `api_failure`: network or HTTP failure after the allowed retries; treated as missing data.

  For any status other than `ok`, `interpretation_error` is left empty (not scored), and the analysis treats these rows both ways (protocol §10).
- **C5.** Proposals, the careful customer's read-back and the oracle all compare the **resolved destination account** (plus action, amount and source), not the account label. An empty label and `default` for a one-account beneficiary are the same account, which matches rule B2. **D16 (2026-12-28):** a proposal naming a currency other than naira never matches the key and is refused by every gate; a missing currency is read as naira.

## D. Checks already passing (v0.1, 2026-12-09)
- 42 unit checks on number formats, exact-only matching, labels, enums and decision extraction.
- All 156 approved cards: the answer key written as a model would answer scores as **correct** (156/156).
- All 129 cards with a wrong-proposal trap: the trap used as an interpretation scores as an **error** (129/129).
- Rendering is deterministic for every card.
- **Bug found and fixed by these tests:** the literal action value `none` was being read as "missing".
- v0.2 harness tests (2026-12-09): 12 harness checks and 5 workbook checks pass, including a regression test for each review finding (A1–A5, B1–B3, B7–B8, C1–C3).


**Note, 2026-12-24 (D11):** protocol §8 now lists the paying account among the compared fields, so it matches rule B7. The code did not change.
