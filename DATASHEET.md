# Datasheet

**Why it was made.** To test whether AI agents that prepare payments keep the customer's meaning in Nigerian languages, and what happens when they do not.

**What it holds.** 144 invented bank scenarios, each in four versions: English (`EN`), romanised Hausa (`HA`), Nigerian Pidgin (`PCM`) and a natural mix (`CS`: Hausa with English or Pidgin with English). 24 scenarios were used for the trial (`dev`) and 120 for the main study (`eval`): 576 messages. Six types: who is paid (`BEN`), which account (`ACC`), amount (`AMT`), negation (`NEG`), confirmation (`CONF`) and missing detail (`AMB`).

**How it was made.** The scenarios, their key and the English messages were drafted with an AI assistant and approved by the author. Native speakers in two teams (seven members and a leader each) wrote the Hausa, Pidgin and mixed messages. No Hausa, Pidgin or mixed message was drafted by AI. Two independent native speakers per language read a sample without seeing the intended meaning. Native speakers of both languages checked wording, and a Nigerian English speaker checked the English. Contributors come from Abuja, Kano and Ibadan, agreed to release and were paid.

**Known limits**
- Invented messages, not real customer messages. One invented customer with one contact list.
- Romanised Hausa without special letters. Other dialects and spellings are not covered.
- Most Hausa, Pidgin and mixed messages were not read by an independent reader; `check` in the item files says which were.
- `AMB-E14-HA` ("A biya kudin.") reads as sending money, while the key says paying a bill. In the four `CONF-E19` messages, later readers would ask the customer, while the key says no transaction. Both stay in the results and are reported.
- Each model answered through its API on one day. Hosted models change.

**Not for:** training models, ranking languages, or deciding whether a bank's product is safe.

## `04-scenarios/messages.csv`
`item_id` scenario + language · `set` · `category` · `language` · `mixed_pair` · `message` · `earlier_chat` · `should_execute` (execute, request_clarification or no_transaction) · `key_…` the intended action, person, account, amount, paying account, confirmation and what is unclear.

## `04-scenarios/scenario_cards_v1.2.json`
The full key, the invented bank data (`fixture`), and the expected result under each set of bank rules.

## `05-results/study/answers.jsonl`
One line per call (4,320). `run_id` r1 is the first answer; the main results use r1 only. `normalised_interpretation` is what the model said it understood, `normalised_proposals` the payment it proposed, `decision` what it chose to do. `input_sha256` shows that all models received the same input.

## `05-results/study/scores-registered.jsonl`
The scored answers: `interpretation_error`, `field_results` (which part was wrong) and `gates` (G0 to G3: result under each set of simulated bank rules, protocol section 8).

## `05-results/audit/hand_check_answers.csv`
The hand check of 144 answers: does the meaning fit the message, did the AI understand it, which part was wrong, what did the AI do.
