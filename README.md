# Valid but Not Intended

Paper, messages, answer key, code and scored results for *Valid but Not Intended: Evaluating AI Payment Agents on English, Hausa, Nigerian Pidgin and Code-Switched Instructions* (Yola, M. I.).

**Paper:** https://arxiv.org/abs/2612.50560 · **Data and code:** https://doi.org/10.5281/zenodo.25795714 · **Released:** 30 December 2026 · **Registration:** https://osf.io/ap6s5 (28 December 2026, before the main study)

## What we tested
Does an AI payment agent keep the customer's meaning when the customer types in English, romanised Hausa, Nigerian Pidgin or a natural mix? And do ordinary bank rules, simulated in code, stop the payments it gets wrong?

120 scenarios × 4 languages × 6 models = 2,880 first answers, plus 1,440 repeat answers. The bank, customers and payments are invented. No real bank, account or money was used.

## Main results
- Agents proposed **16 wrong payments** in 2,880 first answers. **The simulated bank rules stopped none of the 16.** Fourteen of the 16 came from instructions that needed a question first.
- **No difference from English was detected** in how often messages were misread. That is not proof that the languages are equal: the 95% intervals for the differences run from −2.0 to +3.2 percentage points.

| | English | Hausa | Pidgin | Mixed |
|---|---|---|---|---|
| Misread, registered scoring (**main result**) | 81/719 (11.3%) | 90/718 (12.5%) | 77/719 (10.7%) | 75/716 (10.5%) |
| Misread, the hand checkers' reading of one rule | 27/719 (3.8%) | 30/718 (4.2%) | 22/719 (3.1%) | 18/716 (2.5%) |

The second row was worked out after registration, when a hand check showed that one scoring rule could be read in two ways. Section 6 and Appendix F of the paper explain it, with the order of events.

## Start here
| I want | Open |
|---|---|
| The 576 messages with their key, in one table | `04-scenarios/messages.csv` |
| Every model decision | `05-results/study/answers.jsonl` |
| The registered results | `05-results/analysis/results-registered.md` |
| The meaning of each column | `DATASHEET.md` |

## Contents
| Folder | What is in it |
|---|---|
| `paper/` | The paper: `Valid-but-Not-Intended-arXiv.pdf` is the arXiv version. `Valid-but-Not-Intended.pdf` is the first release, as archived on Zenodo |
| `02-protocol/` | SHA-256 list of the files frozen at registration, and the software versions. The protocol and its amendments are at https://osf.io/ap6s5 |
| `03-harness/` | The code: prompt, tool description, runner, normaliser, scorer, simulated bank rules, analysis, tests |
| `04-scenarios/` | 144 scenarios (24 trial, 120 main), messages and key |
| `05-results/` | Trial scores, main-study answers and scores, both analyses, hand check of 144 answers |

## Repeat the results
No AI calls and no cost:
```
python3 -m pip install -r requirements.txt
python3 reproduce.py          # checks every file, scores the 4,320 answers again
python3 reproduce.py --full   # also runs the registered statistical analysis and compares it
```
Exact versions used: `02-protocol/freeze/VERSIONS.txt`.

## What is left out, and why
- **12 reserve scenarios (48 messages).** They were never sent to a model under test and stay private for later tests. `scenario_cards_v1.2.json` here holds the other 144, so its SHA-256 differs from the one in the frozen list. Three of the six test files need the left-out files and stop here; the other three pass.
- **The models' own wording.** `answers.jsonl` holds each decision after fixed formatting rules. The full raw log is not included.
- **Readers' sheets, working notes and consent records.** Private.

## Safety and fair use
All customers, payees, numbers and accounts are fictional. Please do not train models on these messages: a model that has seen them can no longer be tested on them. Results describe these six models, through their APIs, on 29 December 2026.

## Work that uses this dataset
- **Mandata (the Mandate Format)**, by Shedrack Chiedozie Aji, Doztra Ltd. Replays the payments recorded in this study through Mandata's spending limits. The analysis and conclusions are the Mandata project's own: https://github.com/mandataformat/mandata/tree/main/evaluation/intent_binding

## People
Mahmud Isa Yola (ORCID 0009-0003-0044-1850) conceived, funded and led the study and is responsible for it. Yusuf Shuaibu led the Hausa writing team and Joy Adeshola the Nigerian Pidgin writing team. Four independent native speakers read a sample of the messages, others checked wording, and Sameera Salisu reviewed the statistics. This study rests on their knowledge of their languages. The paper says where AI tools were used.

## How to cite
- **The paper:** Yola, M. I. (2026). *Valid but Not Intended: Evaluating AI Payment Agents on English, Hausa, Nigerian Pidgin and Code-Switched Instructions*. arXiv:2612.50560. https://arxiv.org/abs/2612.50560
- **The data or code:** the same author, year and title, with https://doi.org/10.5281/zenodo.25795714

## Licence
Code (`03-harness/`, `reproduce.py`): Apache-2.0, `LICENSE-CODE`. Everything else: CC BY 4.0, `LICENSE-DATA`.
