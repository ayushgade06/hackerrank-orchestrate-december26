# Usage report: Full run that generated output.csv

Scored requests: 500. Costs are estimates at the list prices in `code/campaign_agent/llm.py`. Per-request averages divide by the requests, not by the calls.

## Planning run (parser + planner): the run that produced output.csv

Composition, in order: the 25-case dry run (cold cache; the full run resumed its checkpoints), the 500-case run (499 cases; case_166 hit a loop bug), the case_166 replay after that fix, the resume that wrote output.csv, the M6 replans (16 cases whose resolved contribution terms changed, D60; then the 10 incentive cases after the D08 net-of-incentive fix), and the M7 replan of the 9 cases that had ended in the ledger fallback. Excluded: determinism checks on the samples, and one M7 probe of case_113 whose result was discarded (restored from backup before the replan; 4 planner calls, $0.0054).

Ledgers: `usage-20261212T204723Z-9b6402.jsonl`, `usage-20261212T205042Z-5d3741.jsonl`, `usage-20261212T213216Z-cc42ec.jsonl`, `usage-case166-replay.jsonl`, `usage-20261213T040713Z-cf0bfb.jsonl`, `usage-20261213T041026Z-67a1e2.jsonl`, `usage-20261213T051630Z-d24edc.jsonl`.

| Measure | Value |
| --- | --- |
| Providers | anthropic |
| Models | claude-haiku-5-5 |
| Model calls (real API calls) | 1,917 |
| Input tokens (uncached) | 173,312 |
| Output tokens | 2,243,710 |
| Prompt-cache read / write tokens | 16,083,956 / 2,980,419 |
| Total tokens (input + output + cache read + cache write) | 21,481,397 |
| Requests | 500 |
| Average tokens per request (total / 500) | 42,963 |
| Average input-side tokens per request (input + cache read + write) | 38,475 |
| Average output tokens per request | 4,487 |
| Estimated total cost | $1.6726 |
| Estimated cost per request (total / 500) | $0.00335 |
| Local response-cache hits (not billed, not in the totals) | 465 |

### Planning run (parser + planner): the run that produced output.csv: per model

| Group | Real calls | Cache hits | Input | Output | Cache read | Cache write | Total tokens | Est. cost |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| anthropic / claude-haiku-5-5 | 1,917 | 465 | 173,312 | 2,243,710 | 16,083,956 | 2,980,419 | 21,481,397 | $1.6726 |
| **Total** | 1,917 | 465 | 173,312 | 2,243,710 | 16,083,956 | 2,980,419 | 21,481,397 | $1.6726 |

### Planning run (parser + planner): the run that produced output.csv: per role

| Group | Real calls | Cache hits | Input | Output | Cache read | Cache write | Total tokens | Est. cost |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| parser (claude-haiku-5-5) | 676 | 454 | 169,760 | 248,537 | 6,053,857 | 92,423 | 6,564,577 | $0.2133 |
| planner (claude-haiku-5-5) | 1,241 | 11 | 3,552 | 1,995,173 | 10,030,099 | 2,887,996 | 14,916,820 | $1.4592 |
| **Total** | 1,917 | 465 | 173,312 | 2,243,710 | 16,083,956 | 2,980,419 | 21,481,397 | $1.6726 |

## One-time cache builds read by the run (vision observations, comparison designs)

Built once per media file or comparison and cached; the planning run reads only the cache. A cold checkout rebuilds them automatically (main.py calls the build scripts).

Ledgers: `usage-20261212T180354Z-26c6d0.jsonl`, `usage-20261212T180705Z-8593bb.jsonl`, `usage-20261212T180802Z-f0dccb.jsonl`, `usage-20261212T183309Z-d83511.jsonl`, `usage-20261212T193403Z-9d0025.jsonl`.

| Measure | Value |
| --- | --- |
| Providers | anthropic |
| Models | claude-haiku-5-5 |
| Model calls (real API calls) | 201 |
| Input tokens (uncached) | 275,769 |
| Output tokens | 152,185 |
| Prompt-cache read / write tokens | 470,527 / 20,172 |
| Total tokens (input + output + cache read + cache write) | 918,653 |
| Estimated total cost | $0.1109 |
| Local response-cache hits (not billed, not in the totals) | 67 |

### One-time cache builds read by the run (vision observations, comparison designs): per model

| Group | Real calls | Cache hits | Input | Output | Cache read | Cache write | Total tokens | Est. cost |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| anthropic / claude-haiku-5-5 | 201 | 67 | 275,769 | 152,185 | 470,527 | 20,172 | 918,653 | $0.1109 |
| **Total** | 201 | 67 | 275,769 | 152,185 | 470,527 | 20,172 | 918,653 | $0.1109 |

### One-time cache builds read by the run (vision observations, comparison designs): per role

| Group | Real calls | Cache hits | Input | Output | Cache read | Cache write | Total tokens | Est. cost |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| parser (claude-haiku-5-5) | 98 | 0 | 49,440 | 60,693 | 135,454 | 5,764 | 251,351 | $0.0374 |
| vision (claude-haiku-5-5) | 103 | 67 | 226,329 | 91,492 | 335,073 | 14,408 | 667,302 | $0.0735 |
| **Total** | 201 | 67 | 275,769 | 152,185 | 470,527 | 20,172 | 918,653 | $0.1109 |

## Evaluator: LLM judge (separate from the run)

The Sonnet judge in `evaluation/main.py`. Unchanged plans replay the judge's cached answer, so the listed ledgers together cover every judged plan in evaluation.md.

Ledgers: `usage-20261212T213244Z-c775c0.jsonl`, `usage-20261212T214328Z-638d9e.jsonl`, `usage-20261213T040904Z-2fc568.jsonl`, `usage-20261213T041125Z-87cf6a.jsonl`, `usage-20261213T051840Z-665441.jsonl`.

| Measure | Value |
| --- | --- |
| Providers | anthropic |
| Models | claude-sonnet-5-5 |
| Model calls (real API calls) | 549 |
| Input tokens (uncached) | 1,347,243 |
| Output tokens | 152,809 |
| Prompt-cache read / write tokens | 964,810 / 17,900 |
| Total tokens (input + output + cache read + cache write) | 2,482,762 |
| Requests | 500 |
| Average tokens per request (total / 500) | 4,966 |
| Average input-side tokens per request (input + cache read + write) | 4,660 |
| Average output tokens per request | 306 |
| Estimated total cost | $4.3638 |
| Estimated cost per request (total / 500) | $0.00873 |
| Local response-cache hits (not billed, not in the totals) | 1,901 |

### Evaluator: LLM judge (separate from the run): per model

| Group | Real calls | Cache hits | Input | Output | Cache read | Cache write | Total tokens | Est. cost |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| anthropic / claude-sonnet-5-5 | 549 | 1,901 | 1,347,243 | 152,809 | 964,810 | 17,900 | 2,482,762 | $4.3638 |
| **Total** | 549 | 1,901 | 1,347,243 | 152,809 | 964,810 | 17,900 | 2,482,762 | $4.3638 |

### Evaluator: LLM judge (separate from the run): per role

| Group | Real calls | Cache hits | Input | Output | Cache read | Cache write | Total tokens | Est. cost |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| judge (claude-sonnet-5-5) | 549 | 1,901 | 1,347,243 | 152,809 | 964,810 | 17,900 | 2,482,762 | $4.3638 |
| **Total** | 549 | 1,901 | 1,347,243 | 152,809 | 964,810 | 17,900 | 2,482,762 | $4.3638 |

## Overall totals

| Part | Real calls | Total tokens | Est. cost |
| --- | ---: | ---: | ---: |
| Planning run | 1,917 | 21,481,397 | $1.6726 |
| Cache builds | 201 | 918,653 | $0.1109 |
| Evaluator judge | 549 | 2,482,762 | $4.3638 |
| **All** | 2,667 | 24,882,812 | $6.1473 |
