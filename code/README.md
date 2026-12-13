# Campaign allocation agent (HackerRank Orchestrate, December 2026)

For each marketing request, the agent writes one allocation plan: which ad × scope pairs get money and how much, the decision metrics, creative recommendations, analysed or proposed comparisons, cited evidence and a short rationale. One plan per request goes into `output.csv` at the repository root.

The core rule: **the model reads and judges; code computes, enforces and verifies.** Every dollar, metric, cap, test cost and date in the output comes from code reading the SQLite tables as of the request's `as_of`. The LLM reads the question, the notes and the creatives. It decides what to fund, in what order and why, and writes the text.

## Where the model decides vs where code verifies

```
                         MODEL (claude-haiku-5-5)                      CODE (deterministic, tested)
                         reads · judges · writes                       computes · enforces · verifies
                         ───────────────────────                       ──────────────────────────────
request row ──────────────────────────────────────────────────────────► RequestColumns (typed CSV columns)
question ───────────► Request parser   parser.py + request_parser.md   ─► every number must quote its source
                      asks, markets, booking mode, priced options,        verbatim; code checks the quote
                      contribution terms, test pricing, injections        (parser.grounding_errors)
ad-limit notes ─────► Note reader      parser.read_notes + note_reader.md
                      status signed / provisional / not_approved,      ─► code picks the winning term: signed,
                      block prices, test logistics                        effective by as_of, latest wins (D44, D60)
media (jpg, mp4) ───► Vision           creative.py + creative_inspector.md
                      products, on-screen text, market mentions,       ─► code maps timestamps onto
                      opening / CTA timestamps (one call per file)        video_segment_metrics windows (D50)
comparison records ─► Comparison reader  comparisons.py + comparison_reader.md
                      what changed / what was held fixed              ─► code sets `isolated` from the catalog diff
                                                                         ledger.py: spend, outcomes, metrics with
                                                                         status, caps, headroom, blockers (as_of gate)
                      Planner          agent.py + tools.py + planner_system.md
                      tool loop (≤ 12 calls): chooses what to retrieve,
                      weighs trade-offs, picks pairs and priority,
                      writes creative recommendations, test designs,
                      comparison findings, evidence, rationale         ─► validator: blocked pairs, unseen IDs, test /
                                                                         comparison shape, $0 pairs (≤ 2 repair turns)
                                                                      ─► assembler: dollars within budget, caps,
                                                                         ad limits, shared caps, indivisible blocks
                                                                      ─► contract check, then output.csv
                      Judge (claude-sonnet-5-5)  evaluation/judge.py   ◄─ layer 1 (checks.py) recomputes every number
                      scores evidence, reasoning, decision                from the raw tables, independently
```

What the regexes in the code do (none of them makes a decision):

- Number grounding: a number the parser extracts must appear in its quote.
- Shape checks on model text: rationale sentence count, a decision rule stating the limit.
- A keyword heuristic that flags instruction-like ad copy for the trace (`creative.INSTRUCTION_RE`).
- The evaluator's question-family labels, used for reporting only.

The agent never routes on question wording (D12, D21).

## Architecture

```
dataset/marketing_requests.csv row
  │
  ├─ RequestColumns            typed from the CSV by code (budget, objective, limits, as_of …)
  ├─ Parser (LLM, structured)  question + ad-limit notes visible at as_of → RequestSpec        parser.py
  ├─ Ledger (code)             the only SQLite reader, every query filtered by as_of            data.py, ledger.py
  ├─ Planner (LLM tool loop)   get_brief, list_scopes, get_scope_performance, get_ab_test,      agent.py, tools.py
  │                            get_video_segments, get_ad, inspect_creative, lookup_peer_benchmark, submit_plan
  │                            → PlanDraft: fund / priority / reason per pair, comparisons, creative
  │                              recommendations, evidence refs, rationale. No dollar amounts.
  ├─ Validator (code)          errors ─► repair turn (≤ 2) ─► text-shape errors only: code fixes the wording (D63)
  │                                                       └─► anything else: ledger-only fallback (flagged)
  ├─ Assembler (code)          PlanDraft + ledger → Plan: dollars, test cost and timing         agent.assemble
  ├─ Contract check (code)     header, case coverage, JSON shapes, money rules → refuses to write  contract.py
  └─ output.csv row + code/traces/<case_id>.json + checkpoint code/.cache/plans/<planner model>/<case_id>.json
```

| Module | Responsibility |
| --- | --- |
| `data.py` | SQLite and CSV access, the as_of gate (D01, D22, D26) |
| `ledger.py` | per ad × scope metrics, caps, blocks, test costs and schedules, winning notes |
| `parser.py` | request parser and note reader (LLM) plus number grounding |
| `creative.py`, `comparisons.py` | vision observations and comparison designs (LLM, cached) plus code checks |
| `tools.py` | the planner's nine tools: pydantic input schemas, `is_error` results, ID tracking |
| `agent.py` | case summary, tool loop, validator, assembler, fallback |
| `llm.py` | provider adapter, retries, timeouts, RPM limiter, response cache, usage ledger |
| `models.py` | pydantic models at every model boundary |
| `output.py`, `contract.py` | CSV rendering and the output-contract check |
| `evaluation/` | checks.py (layer 1), reference.py (layer 2), judge.py + judge_prompt.md (layer 3), main.py |

Prompts are in `campaign_agent/prompts/`: `request_parser.md`, `note_reader.md`, `planner_system.md`, `comparison_reader.md` and `creative_inspector.md`. Each states the model's role and its rules. The output schema is injected from the pydantic model that validates the answer; for the planner, the schema is the `submit_plan` tool. `request_parser.md` and `note_reader.md` also carry worked examples we wrote, with made-up IDs.

## Setup

Python 3.13 (developed and tested on 3.13.7). Unzip `code.zip` into the `code/` folder of the challenge repository; `dataset/` must sit beside `code/`. From the repository root:

```bash
# macOS / Linux
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r code/requirements.txt
cp code/.env.example code/.env           # then set ANTHROPIC_API_KEY in code/.env, or export it in the shell
```

```powershell
# Windows (PowerShell)
py -3.13 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r code/requirements.txt
copy code\.env.example code\.env
```

A key exported in the shell takes precedence over an empty value in `code/.env`. `code/.env` sets the model for each role, the rate limit (`LLM_RPM=50`), retries, the timeout and `DATASET_DIR`:

| Role | Model | Effort |
| --- | --- | --- |
| Parser, note reader, comparison reader | `claude-haiku-5-5` | low |
| Vision | `claude-haiku-5-5` | low |
| Planner | `claude-haiku-5-5` | medium |
| Judge | `claude-sonnet-5-5` | medium |

## Reproduce output.csv

One command, from the repository root with the virtual environment active:

```bash
python code/main.py
```

- **Missing caches are built first.** If any creative observation or comparison design is missing, `main.py` first runs `scripts/run_creative.py` (vision role) and `scripts/run_comparisons.py`. The caches are not shipped, so a fresh checkout always does this.
- **Then the plans.** It plans every request, checkpoints each finished case, applies the comparison-inclusion rule and the contract check, and writes `output.csv` at the repository root.
- **Defaults:** `--input <DATASET_DIR>/marketing_requests.csv --output output.csv --workers 4`. A rerun resumes from checkpoints; `--no-resume` recomputes. `--limit N` or `--cases case_36 case_82` runs a subset. `--validate output.csv` checks an existing file against the contract and exits.
- **Cold run, measured** on a fresh clone of the official repository in M7 with this archive extracted:
  - The cache build took 4 minutes and about $0.09 (70 vision calls and 98 comparison designs).
  - `--limit 3 --no-resume` took 29 s and $0.015.
  - The full 500-case planning run takes about 45 minutes at 4 workers and about $1.7 (see the cost section).

Evaluator (writes `code/evaluation/evaluation.md`; the judge makes one Sonnet call per case):

```bash
python code/evaluation/main.py --output output.csv --input dataset/marketing_requests.csv
```

Usage report from the run's ledgers (the exact ledger list is at the top of `evaluation/usage_report.md`):

```bash
python code/scripts/usage_report.py --ledger code/runs/usage-<run>.jsonl --requests 500 \
    --judge-ledger code/runs/usage-<eval>.jsonl --out code/evaluation/usage_report.md
```

Tests (no model calls, 84 tests):

```bash
cd code && python -m pytest -q
```

Other scripts in `code/scripts/`, run from the repository root:

| Script | Purpose |
| --- | --- |
| `run_creative.py`, `run_comparisons.py` | build the media-observation and comparison-design caches (`main.py` calls them when needed) |
| `check_ledger_vs_samples.py` | compares the ledger's decision metrics with `dataset/sample_output.csv`; exit 1 on any mismatch |
| `run_adversarial.py` | runs case_01 clean and with injected instructions; the allocation must not change |
| `explore_data.py` | data exploration; its question-family regexes label the evaluator's tables |
| `usage_report.py` | writes `evaluation/usage_report.md` from usage ledgers |
| `package_submission.py` | key and personal-data scrub, then builds `code.zip`, `agent-trace.zip` and `chat_transcript.zip` |

## Where things go

| What | Where |
| --- | --- |
| Plans | `output.csv` (repository root) |
| One trace per case: spec, case summary, every planner turn and tool call, validator attempts, injection flags, final plan | `code/traces/<case_id>.json` (the 500 scored traces ship in code.zip) |
| Checkpoints for resume | `code/.cache/plans/<planner model>/<case_id>.json` |
| LLM response cache; creative and comparison caches | `code/.cache/llm/`, `code/.cache/creative/`, `code/.cache/comparisons/` |
| Usage ledger, one row per model call: role, model, tokens, cache hit, latency, estimated cost, stop_reason | `code/runs/usage-<run_id>.jsonl` (not shipped; `usage_report.md` is the summary) |
| Reports | `code/evaluation/evaluation.md`, `code/evaluation/usage_report.md` |

## How comparisons are used

- `get_ab_test` returns each arm pooled over its deliveries visible at `as_of`: spend, outcomes, and the primary and secondary metric with status. Any pending report makes the arm pending.
- It also returns the comparison's design, read once per comparison by `run_comparisons.py`:
  - code computes the catalog diff between the arms' ads;
  - the model lists the changed and held-fixed elements, quoting the record;
  - code sets `isolated` only when exactly one element changed and audience, placement, offer and spend were held fixed.
- The planner may credit the single varied element only when `isolated` is true. Otherwise it credits the whole ad.
- A comparison reported after `as_of` does not exist for that request.
- **Which analysed comparisons appear is decided by code (D61).** At output assembly, every completed comparison on the case's own deliveries that was reported by `as_of` and has a cached design is included, in ID order, with code's arm IDs and varied / held-fixed lists. The model writes the finding text; when it wrote none, code writes one from the pooled arms.
- For a proposed test, code fills the estimated cost, the money available after the rollout, and whether the test fits the budget and the deadline. These come from the question's test pricing or a signed test-logistics note.

## How the evaluator reviews decisions

`code/evaluation/main.py` writes one verdict per case. Each verdict carries the reasons and four lines: **Evidence**, **Reasoning** (including the test's cost and timing when the request asks for a test), **Decision**, and the **Steps** taken from that case's trace. Tables by question family sit at the top.

- **Layer 1 (`checks.py`), deterministic.** It recomputes from the raw SQLite tables without using the agent's code:
  - Evidence: every cited ID exists, belongs to the case, was reported by `as_of` (leakage check), and was returned to the planner by a tool.
  - Numbers: confirmed cost per outcome and secondary rates are recomputed independently.
  - Decision: eligible scopes only, scope caps and ad limits, the budget reconciles, and every funded pair passes the secondary limit on settled evidence.
- **Test lens.** When the request asks for or prices a test, the plan must propose one with its estimated cost and budget fit, and with `fits_deadline` when a result date is required. Whether a test was asked for comes from the parsed request in the trace, so this check is not independent of the parser.
- **Layer 2 (`reference.py`).** Scores each case that has a worked plan in `dataset/sample_output.csv`: allocation, unallocated budget, metrics and comparisons. The 37 samples score 1.000 on every measure.
- **Layer 3 (`judge.py`).** A Sonnet judge with its own prompt and a fixed 1–5 rubric (evidence, reasoning, decision, consistency). It sees an evidence pack built from the raw tables, never the planner's prompt or trace. Calibration on the 37 worked plans: mean 3.51, against broken copies scoring 1.63 (wrong ad), 1.78 (leaked future report) and 1.65 (contradicting rationale).
- **Verdict rule:**
  - FAIL: any layer-1 evidence, number or decision problem, or a judge score of 1.
  - WARN: a layer-1 warning, a ledger fallback, a test-lens gap, a judge score of 2–3, or a reference score below 1.
  - PASS: otherwise.
- **Current result:** 451 PASS / 48 WARN / 1 FAIL. Layer 1 found 0 evidence, number or decision problems. The FAIL (case_247) is a judge score of 1 whose own notes then say the funding choice matches the evidence; we report it rather than override the judge.

## Nondeterminism and how it is contained

- **No temperature.** The API rejects it on these models, so it is not sent. Each role has a fixed `*_EFFORT` in `.env`.
- **Code-owned numbers.** Code computes, from the ledger:
  - allocations, unallocated budget and decision metrics;
  - test costs and dates;
  - the value per outcome, through one resolver (D60): a winning signed note, then a question term approved for this booking, then the CSV column;
  - which analysed comparisons appear (D61).

  The model only chooses which pairs to fund and in what priority. Equal priorities are ordered by the objective's metric, then ad_id, then scope_id (D58).
- **Disk cache.** Every model response is stored under `code/.cache/llm/`, keyed by a hash of model, prompt, messages, tools, effort and max_tokens. An identical request replays the stored answer at $0.
- **Checkpointing.** A finished case is never recomputed unless `--no-resume` is passed.
- **Measured (M6):** the same 10 sample cases, run twice with the response cache off.
  - Identical in 10/10: the allocation set (pairs and dollars), unallocated budget, decision metrics, which analysed comparisons appear with their arms and design lists, and the proposed tests' cost and fit fields.
  - Listing order differed in 1/10: two independent pairs came out in a different order with the same amounts.
  - Model-written text differed: rationale and evidence lists in 10/10, creative recommendations in 5/10, comparison wording in 3/10.

  A rerun can change wording and citations, but not the money or which comparisons are reported.

## Full-run cost

From `evaluation/usage_report.md`. Provider: Anthropic. Estimates are at list prices.

| Part | Model(s) | Real calls | Total tokens | Est. cost |
| --- | --- | ---: | ---: | ---: |
| Planning run that produced output.csv (parser + planner, including the M6 and M7 replans) | claude-haiku-5-5 | 1,917 | 21,481,397 | $1.67 ($0.0033 per request) |
| One-time cache builds the run read (vision, comparison designs) | claude-haiku-5-5 | 201 | 918,653 | $0.11 |
| Evaluator judge | claude-sonnet-5-5 | 549 | 2,482,762 | $4.36 |

Haiku was chosen as the planner from a 37-sample A/B test (`evaluation/ab_planner.md`): the same reference score (1.000) at 12.4× lower cost than Sonnet.

## Design decisions

The full log is `docs/decisions.md` (bundled in code.zip; at the repository root in the checkout). The most important entries:

| Decision | Entry |
| --- | --- |
| The as_of gate: a record exists only if reported by as_of; the latest snapshot or limit in effect wins; one module opens SQLite | D01, D22, D26 |
| Note precedence: only grounded, signed terms effective by as_of count, latest wins; one resolver for value per outcome | D44, D60 |
| Indivisible blocks: exactly the price or $0, never prorated | D44, D47, D56 |
| Code-owned fields: metrics, `meets_limit`, `isolated`, test cost / fit flags and comparison arms come from code | D32, D52, D61 |
| Media read once per file, cached by content hash; LLM responses cached by request hash | D48, P-e |
| Which analysed comparisons appear is decided by code | D61 |
| The parser's schema split in two calls because one schema exceeds the API grammar limit; strict decoding only for submit_plan | D41, D36 |
| Wording errors fixed by code after repairs; every stop_reason handled | D63, D64 |
| Rejected: pure deterministic rules, and one huge prompt | D21 |

## Known limitations

- **Question-priced booking options (D56).** Code checks budget, caps and the combined projected secondary. An extra per-market constraint stated in the question, such as "12% in every funded market", is judged only by the planner; the ledger-only fallback ignores it.
- **Shared caps (D57).** A question-stated shared cap is applied across every scope of the ads it names. The output contract check cannot see shared caps.
- **The note reader can misread a status.** In case_197 it labelled two "Signed indivisible booking" notes `not_approved`. The allocation is still right, because code took the same prices from the latest ad limits, but a misread signed contribution term would fall back to the CSV value.
- **Injection flags.** Instruction-like text in ad copy and on-screen text is flagged by a keyword heuristic (`creative.INSTRUCTION_RE`) and by the vision model. Question injections are caught by the parser. Flagged text is recorded in the trace and never followed. Allocations are protected regardless, because code enforces every limit. No scored request contains an injected instruction; the defences are covered by tests and `run_adversarial.py`.
- **The shipped prompts differ from the main run in wording only.** In M7 the example IDs in `request_parser.md` and `note_reader.md` were renumbered to made-up values. Only the 9 cases replanned in M7 ran with the renumbered prompts.
- **Media caches.** Creative observations come from the vision model once per asset. A cold rebuild re-observes the media, and the wording of observations can change.
- **Evaluator limits.** The judge is itself an LLM: the same plans scored 3.46 vs 3.51 across runs (about ±0.05), and case_247 is a self-contradicting score of 1. Layer 2 covers only the 37 sample cases. Layer 1 reads `dataset/` at the repository root, not `DATASET_DIR`, so it stays independent of the agent's code.
- **Costs are estimates** at the list prices in `campaign_agent/llm.py`.
