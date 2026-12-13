# Decisions

One line per decision, in this form: **choice**, rejected alternative, and why. Append only. A decision that changes gets a new line that names the line it replaces.

## Contract and data (user rulings, P1 of the logging session and P2)

- D01 **as_of is inclusive on `reported_on`, and the latest snapshot by `reported_on` wins.** Rejected: an exclusive cutoff, `delivery_date`, or report_id order. Why: 270/270 sample secondaries reproduce with `<=`, against 264 with `<` and 210 with no cutoff. report_id order disagrees with date order in 4 pairs.
- D02 **pending means the latest snapshot by as_of has a NULL value and a `settles_on`.** Rejected: treating `settles_on > as_of` on a valued row as pending. Why: a schema CHECK makes `settles_on` rows value-NULL. The settled value is a later row.
- D03 **Decision metrics cover every ad × scope with a delivery in an eligible scope, and nothing from ineligible scopes.** Rejected: funded pairs only. Why: 37/37 samples.
- D04 **Spend > 0 with a measured 0 outcomes gives a null cost per outcome with status `unavailable`.** Rejected: infinity, or 0. Why: the user ruling. Untestable on the samples.
- D05 **Allocations are whole dollars, floored. Metric values are rounded to 2 dp.** Rejected: round-half-up. Why: flooring never exceeds a cap. 59/59 sample allocations are integers.
- D06 **fits_deadline appears only when the question gives a date the test result is needed by. `decision_deadline` is the booking deadline.** Rejected: always comparing to decision_deadline. Why: the user ruling, consistent with the samples.
- D07 **Keep the extra JSON keys (spend_usd, qualifying_outcomes, reason, source_id).** Rejected: the bare output_json.md keys. Why: the guide asks for the counts behind a result, and 266/270 sample metric rows carry them.
- D08 **Incentive net value comes from the question's own formula: projected = floor(price × historical outcomes ÷ historical spend), net = projected × (contribution − incentive) − price, at most one full-budget booking, and none if net ≤ 0.** Rejected: a hardcoded per-case formula, or outcome_value_usd − incentive. Why: all 10 incentive questions spell the formula out. The RequestSpec carries the terms and the ledger computes them.
- D09 **An eligible scope with a NULL cap is bounded only by ad limits and the budget.** Rejected: treating NULL as 0 or as not bookable. Why: the user ruling. 80 scopes, none in the samples.
- D10 **An ad limit reported by as_of binds if `effective_on <= decision_deadline`.** Rejected: binding only from as_of onward, or ignoring future-dated limits. Why: the conservative choice. Checked: all 68 limits with `effective_on > as_of` also fall after the deadline ("Next allocation window…", "Next release for…"), so none contradicts the rule. On this data it gives the same result as `effective_on <= as_of`.
- D11 **Keep a `partial_window` status path even though no row qualifies.** Rejected: dropping it. Why: the contract defines it, and a hidden case may use it.
- D12 **The regex family classifier in `code/scripts/explore_data.py` is for exploring the data only. The agent never routes on regexes.** Rejected: template routing. Why: 342 scored rows share wording with different data, and routing on wording is the pure-rules approach the challenge penalises.

## Architecture (P2, proposed by the user, pending sign-off)

- D13 **One planner agent per request, in a tool-calling loop capped at 12 calls, then forced to finalise.** Rejected: a multi-agent graph. Why: the hard part is weighing records against each other, and splitting it loses context.
- D14 **Read-only tools over one data-access layer that applies as_of.** Rejected: prompt instructions to ignore future rows. Why: leakage becomes impossible by construction.
- D15 **A deterministic ledger computes every number that reaches the CSV.** Rejected: model arithmetic. Why: it's auditable and reproducible, and the samples reproduce exactly with plain SQL and arithmetic.
- D16 **An LLM request parser with structured output produces a typed RequestSpec.** Rejected: regex parsing. Why: the questions vary most here and the overrides are free text.
- D17 **A typed Plan, a validator, at most 2 repair turns, then a conservative ledger-only fallback flagged in the trace.** Rejected: trusting the model's output, or unlimited retries. Why: it bounds cost and guarantees a contract-valid row.
- D18 **One trace per case in `code/traces/`, which the evaluator reads.** Rejected: logs only. Why: the evaluator must check what evidence was retrieved.
- D19 **One OpenAI-compatible client configured from env (LLM_BASE_URL, LLM_API_KEY, LLM_MODEL, VISION_MODEL), with temperature 0, an on-disk cache, retries with backoff and token/cost accounting.** Rejected: provider SDKs. Why: the provider may change from HackerRank Pair credits to Gemini.
- D20 **Checkpoint after every case and resume on restart.** Rejected: restarting the whole run. Why: rate limits and crashes on a 500-case run.
- D21 **Rejected outright: pure deterministic rules, and one huge prompt with all the data.** Why: rules can't read the overrides or the creatives. One huge prompt is costly, leaves no audit trail and invites model arithmetic.

## Proposed by Claude in P2, awaiting approval

- P-a **The active ad limit for an ad × scope is the latest visible one (by `reported_on`), not the minimum of all visible ones.** Rejected: min(). Why: in all 184 pairs with two or more visible limits, the latest is the signed or current one and the earlier one is provisional or superseded. In 8 pairs the latest is looser, so min() would under-fund.
- P-b **The model chooses what to fund and why. The ledger computes the dollar amounts.** Rejected: the model writing `allocation_usd`. Why: 45 of 57 funded sample scopes sit exactly at a cap, so the amount is arithmetic. See architecture.md §6.
- P-c **The ledger generates `decision_metrics_json` entirely.** Rejected: the model copying ledger numbers. Why: D03 fixes the row set, and every field is a ledger value.
- P-d **The parser also reads the visible `ad_limits.reason` texts, and every extracted number carries a verbatim quote and source_id that is checked deterministically.** Rejected: parsing the question alone. Why: contributions, indivisible booking prices and creative requirements live in `reason`, not in the question.
- P-e **Cache per LLM call, keyed by a hash of model, messages, tools and parameters.** Rejected: one cache entry per request. Why: a per-request key returns stale answers after a prompt change.

## P3 (user approval and foundation)

- D22 (replaces D10) **When an ad × scope has several limits, the latest one in effect by as_of wins: `reported_on <= as_of` and `effective_on <= as_of`, latest by `reported_on`. This is the same snapshot rule used for reports.** Rejected: binding limits that take effect by `decision_deadline` (D10), or taking the min of the visible limits. Why: user ruling. None of the 68 future-dated limits binds today, and all 68 also fall after the deadline, so the change alters no case. Enforced in `Repository.active_ad_limits` and tested on case_82, case_100, case_59 and case_01.
- D23 **P-a to P-e accepted as written** (active limit = latest; the planner picks and the ledger computes dollars; the ledger renders decision_metrics; the parser reads ad_limits.reason with grounded quotes; the cache is keyed per LLM call). P-a is now stated by D22.
- D24 **Frame extraction uses `imageio-ffmpeg`.** Rejected: opencv-python-headless, or a system ffmpeg. Why: it ships a static ffmpeg binary through pip, so the 28 mp4s can be cut at exact timestamps on any machine without a system install. It's a small wrapper with no numpy, where opencv is a much larger image-processing stack we don't need.
- D25 **The package is `code/campaign_agent/` (the user's name). The architecture's `agent/` refers to it.** Rejected: `agent/`. Why: user instruction.
- D26 **`data.Repository` is the only code that opens sqlite. Every method takes as_of, including the undated ones (scopes, ads, briefs), so a call site can't forget it. The connection attaches each file with `mode=ro`.** Rejected: free functions and ad-hoc queries. Why: future leakage becomes impossible by construction (D14). A write attempt raises "readonly" (tested).
- D27 **Dependencies are pinned in `code/requirements.txt` and installed in a repo-root `.venv` (git-ignored).** Rejected: the global interpreter. Why: the global site-packages lacked openai, python-dotenv and imageio-ffmpeg. The venv keeps the run reproducible.

## P4 (ledger)

- D28 **Pool an ad × scope's deliveries by summing spend, outcomes, numerators and denominators, then divide.** Rejected: averaging per-delivery rates or costs. Why: it gives the count-weighted result. No sample pair has two deliveries, so the samples can't confirm it. It affects 10 pairs in scored cases (tested on constructed records).
- D29 **`remaining_capacity` converts to dollars as capacity × the pair's historical cost per outcome, and counts toward headroom only when both are known (0 capacity always means $0).** Rejected: ignoring capacity, or treating it as dollars. Why: case_01 (12 × $9 = $108 > $55) is consistent with it. It never binds in any of the 537 cases today, so it's an assumption to revisit if a hidden case depends on it.
- D30 **`closed` means an eligible scope with a $0 cap. The binding order on ties is scope cap, ad limit, remaining capacity, then budget. Headroom is per pair, ignoring other ads sharing the scope (the allocator handles sharing).** Rejected: folding $0 caps into `scope_cap`. Why: the user asked for closed as its own constraint, and case_03 Twin Cities is its sample.
- D31 **A net_value pair with no `outcome_value_usd` is `unavailable` in the ledger until the RequestSpec supplies the contribution terms (D08).** Rejected: guessing a value. Why: 32 eligible scored pairs depend on terms that exist only in the question or in ad_limits.reason.
- D32 **Spend and counts stay unrounded inside the ledger. `render_decision_metric` rounds to 2 dp at the output, and `meets_limit` compares the unrounded rate.** Rejected: rounding intermediate values. Why: user instruction, and it avoids boundary flips such as 6.666… vs 6.67.

## P5 (LLM client, tools, provider)

- D33 (replaces D19) **The provider is Anthropic, through the official `anthropic` Python SDK (pinned 2.20.0) behind a provider-neutral interface in `llm.py` (`LLM.complete()` and `LLM.turn()`). Only `AnthropicAdapter` imports the SDK. The key comes only from the `ANTHROPIC_API_KEY` env var (code/.env), and temperature is not sent.** Rejected: an OpenAI-compatible shim, HackerRank Pair. Why: user ruling (Pair is waitlisted). A switch to Gemini or Pair is one new adapter class with the same `call()` signature. This API rejects temperature on these models, so determinism comes from the disk cache and from code making the decisions. `openai` is dropped from requirements.txt.
- D34 **Models are set per role in .env: PARSER_MODEL, VISION_MODEL and PLANNER_MODEL = `claude-haiku-5-5`, and JUDGE_MODEL = `claude-sonnet-5-5`.** Rejected: one model for everything. Why: user ruling. The judge is a different, stronger model, so it never grades its own model's output. Both IDs were checked against the Models API on 2026-12-12 (1M context, 128K output, structured outputs and effort supported). Planned A/B: planner on Haiku vs Sonnet over the 37 samples, once the evaluator exists.
- D35 **Effort is set per role, explicitly: low for the parser and vision, medium for the planner and judge (`<ROLE>_EFFORT`, `<ROLE>_MAX_TOKENS`). Thinking stays at the models' default (adaptive); it is not sent.** Rejected: the API defaults. Why: user instruction, and it keeps the settings tunable without code changes.
- D36 **Strict tool decoding only for `submit_plan`. The other eight tools are non-strict; `run_tool` validates their arguments with the same pydantic model and returns errors to the model. `complete()` uses structured outputs (`output_config.format`) when given an output model, validates with pydantic, makes one repair turn with the validation error, and then raises `LLMOutputError`.** Rejected: strict on all nine tools. Why: the API returned 400 "The compiled grammar is too large" with all nine strict. Each half on its own (submit_plan alone, or the other eight) was accepted. The guarantee goes where the JSON matters: PlanDraft is the large schema; the small tools take 0–3 simple fields.
- D37 **Two caches and one usage ledger.**
  - Prompt cache: a breakpoint on the system block, so tools and system are cached. Case data always goes in messages, after it. The tool loop also uses automatic tail caching, so each turn reads the previous turn's prefix.
  - Disk cache: under code/.cache/llm/, keyed by sha256 of (model, system, messages, tools, effort, max_tokens, output schema). Refusals and max_tokens truncations are never cached.
  - Usage ledger: JSONL under code/runs/ (git-ignored), one row per call: role, provider, model, input/output/cache-read/cache-write tokens, cache hit, latency and estimated cost.

  Prices are estimates, checked against the pricing page on 2026-12-12: Haiku 5.5 $0.10 in / $0.50 out / $0.125 5-min write / $0.01 read; above 100K-token prompts, $0.50 / $2.50 / $0.625 / $0.05. Sonnet 5.5 $2 / $10 / $2.50 / $0.10.

  Rejected: caching per request (P-e). Why: user instruction. Measured: the first planner turn wrote 4,108 prefix tokens (tools + system), and the second read 4,023 of them.
- D38 **Rate limiting:**
  - The SDK retries 408/409/429/5xx and connection errors (`LLM_MAX_RETRIES`, default 4) and honours `retry-after` / `retry-after-ms`; I checked this in the SDK's `_calculate_retry_timeout`.
  - A sliding-window limiter caps real calls at `LLM_RPM` per minute; cache hits don't count.
  - SDK exceptions become typed `LLMError` subclasses, so no caller imports the SDK.

  Rejected: a hand-written retry loop. Why: it would duplicate the SDK's behaviour.
- D39 **Tools return JSON text with source IDs, and `ToolContext.seen_ids` records every ID returned to the model in the case. `submit_plan` reports `unseen_citations`; all other tool errors come back as `is_error` results, never exceptions. `inspect_creative` is a stub that returns an error until the vision step is built.** Rejected: free-form text results. Why: user instruction. Citations of evidence the model never saw can now be flagged deterministically.

## P6 (request parser)

- D40 **The parser reads only the question, and code copies the CSV columns. `ad_limits.reason` is not parsed yet.** Rejected: also parsing the reason texts now (P-d). Why: user instruction for P6, "the model only interprets the free-text question". Open: in some cases the terms live only in `ad_limits.reason` (case_59, case_145 contribution terms; case_440 "fixed quotes from the live account note"). For those, the RequestSpec leaves them empty, and D31 keeps the value `unavailable`. The user needs to decide whether to add a reason-parsing step.
- D41 **The parser makes two structured-output calls per request: `ParseAsks` (asks, markets, reference IDs, outcome text, minimum count, needed-by date, secondary note) and `ParseTerms` (booking mode, projection rule, contribution terms, booking options, shared caps, test pricing, other constraints, suspicious instructions). Code merges them into `QuestionParse`, and both calls share the same cached system prompt.** Rejected:
  - One schema: the API returns 400 "compiled grammar is too large".
  - Unconstrained JSON with validation only: P5 requires structured outputs.
  - Dropping fields: booking options, shared caps and projection rules appear in scored questions.

  Probes, 2026-12-12, claude-haiku-5-5: every variant of the full schema failed (all fields required, no date formats, quotes as plain strings, nullable types as type arrays). Each group fits alone, and the split above was confirmed by probing. Cost: $0.0437 for 57 requests (114 calls), so about $0.38 for 500.
- D42 **Grounding is checked deterministically after parsing:**
  - Every quote occurs verbatim in the question, after normalising case, whitespace and typographic quotes.
  - Every number occurs inside the quote of the object that holds it (`arms` excepted).
  - Every ad or delivery ID, named market and minimum count occurs in the question.
  - `qualifying_outcome_text` and `secondary_definition_note` are verbatim.

  Failures are recorded in `RequestSpec.grounding_errors` rather than raised; downstream steps must treat an ungrounded field as unavailable. Rejected: raising an error, which would stop the case over one bad quote. Rejected: ignoring failures, which would let a parser error flow silently into a confident ledger number.
- D43 **The prompt states that the question is client data. Any instruction in it to change rules or limits is copied into `suspicious_instructions` and not followed; ordinary constraints and what-ifs are not suspicious. The exact output schema is generated from the pydantic model into the prompt, and the three few-shot examples are invented paraphrases that the unit test validates and grounds.** Why: user instruction; the schema in the prompt can never drift from the code.

## P6b (ad-limit note reader)

- D44 (closes the D40 open question) **Terms that live only in `ad_limits.reason` are read by one more constrained call per case (`parser.read_notes`, role parser, schema `NoteParse`). Code filters first: only notes with `reported_on <= as_of` that contain a digit reach the model. Per money amount the model returns limit_id, ad_id, term type (contribution_per_outcome / block_price / cap / other), amount, status (signed / provisional / superseded / not_approved / informational), indivisible, and a verbatim quote. Code copies scope_id, reported_on and effective_on from the record and grounds each term (limit_id was sent, ad_id matches, quote verbatim in that note, amount inside the quote). Code, not the model, picks the term that applies (`ledger.winning_note_terms`): only grounded, `signed` terms with `effective_on <= as_of` count, and per (scope, ad, term type) the latest `reported_on` wins. provisional, superseded, not_approved, informational and `other` terms are recorded in `RequestSpec.note_terms` but never used. A winning `block_price` marked indivisible becomes `Caps.block_usd`, and `ledger.pair_allocation` gives that pair exactly the block price or 0, never an amount in between.** Example, case_440 / scope_556 (as_of 2026-03-13): ad-limit_711 ($71, reported 03-10) is an "earlier provisional booking quote" superseded by the signed $65 block ad-limit_710 (reported 03-12); ad_29's signed block is $138 (ad-limit_712). Both say "No partial placement", so `max_spend_usd` is an indivisible block price, not a ceiling: ad_28 gets $65 or $0, ad_29 gets $138 or $0. In case_59, ad-limit_738 ($11.45, reported 07-25 after as_of 07-24, "Not approved for the current booking") is filtered out before the model and would be not_approved anyway. Rejected: letting the model pick the winning note (the selection rule is deterministic and testable), and sending every note (708 of 792 notes have no number; their content is already in `max_spend_usd`). Also fixed: number grounding accepted `9` inside `$9.20`; a number must now not be followed by `.digit`, and `9.2` matches `$9.20`.
- D45 **Asks are hints only. `RequestSpec.allocation_on_table` is true whenever `budget_usd > 0`, whatever the ask labels say; downstream steps use it, not the presence of an `allocate` ask, to decide whether to allocate. The ask labels are not tuned further.** Why: user ruling; fixes case_426, whose labels missed `allocate`. The 20/57 label instability (P6) then no longer touches money.
- D46 **The API key will not be rotated; it is scrubbed from every submitted file at packaging time.** Why: user decision (P6b).
- D47 **The note reader sets `indivisible` only on explicit wording ("indivisible", "No partial placement"); "this full $N booking" alone is not indivisible.** Why: on the first run the identical template "Signed account finance terms for this full $160 booking" came back Y in case_291 and N in case_59 and case_626, because the prompt listed "full block price" as a cue. After the fix: Y on all 6 "No partial placement" blocks and N on all 10 "full $N booking" terms. Those reservations are still all-or-nothing through the question's `booking_mode = at_most_one_full_budget`.

## P7 (creative inspection)

- D48 **Creative inspection is one structured vision observation per client media asset (`creative.observe`, role vision, schema `CreativeObservationDraft`), cached in `code/.cache/creative/<sha256>.json`. Byte-identical files share one observation (74 client files, 70 unique). The model gets every distinct ad copy / CTA pair used with the asset as context, so one call covers all ads that use it. Videos go as one ordered batch of frames: 1 fps over 0–5 s, plus frames 0.5 s either side of every interior segment boundary in `video_segment_metrics` for the ads that use the asset, minus frames within 250 ms of one already kept. Each frame is labelled with its timestamp from the start of the video (`mm:ss`, or `mm:ss.s` off the second). The model only describes: product, people, setting, on-screen text word for word, offers or prices, logos, market or store mentions, placement risks, and for videos the opening scene, first product shot, first CTA or line, and a timeline. Code decides everything else: every timestamp must be a frame label that was sent (`grounding_errors`), and `INSTRUCTION_RE` over on-screen text flags instruction-like text (`flags`; recorded, never acted on). Both are re-derived from the cache on every read, so a rule change costs no new call. `inspect_creative` takes only `ad_id`, reads only the cache and never calls a model inside a case.** Frame choice uses segment reports from all dates. Why: boundaries are video structure with no counts, and the observation must not depend on any case's as_of to be cached once per asset. Rejected:
  - Per-case calls with a free-text question (old `CreativeArgs.question` / `timestamps_ms`): they would cost per case and return prose.
  - Letting the model decide flags: it flagged the viewer CTA "Scan QR code".
- Measured, 2026-12-12, claude-haiku-5-5, effort low: 70 unique assets (42 images, 28 videos, 6–19 frames each), 0 errors, 0 grounding errors, 0 flags on real assets. All vision calls in P7 cost $0.0402, including 2 duplicate-asset calls before grouping by hash and one synthetic injection test.

## P7b (test logistics, segment mapping)

- D49 **Test logistics in ad-limit notes are typed. `NoteParse.test_logistics` has one entry per slot option, with `option_name`, `status` and nullable fields: per_arm_cost, total_cost, setup_fee, required_per_arm, available_per_arm, daily_assign_per_arm, review_days (each a value plus a verbatim quote from the same note), earliest_start_date (value plus quote) and day_counting_rule_quote (verbatim).**
  - Grounding (`parser.logistics_grounding_errors`): as in D44. A number may be written as a word ("two days"); a 0 may be written as "no setup charge"; a date may be ISO or month name plus day.
  - The year comes from code (`parser.resolve_year`): a date written without a year is the first such date on or after as_of. This applies to notes' start dates and to the question's `test_result_needed_by`. The model got case_50 wrong (2027-01-31 for as_of 2026-01-27).
  - Code picks which logistics apply (`ledger.winning_test_logistics`): grounded, signed, in effect by as_of, and only the latest reported note per (scope, ad).
  - Code computes the result date (`ledger.test_schedule`, a pure function):
    - delivery_days = ceil(required / daily)
    - start = max(earliest_start_date, as_of)
    - result = start + delivery_days + review_days, minus 1 if the rule quote says the start date is day one
    - infeasible if available < required
    - cost = total_cost, or per_arm × arms + setup
  - Every step is recorded in `TestSchedule.steps` for the trace.
  - case_426: start 2026-12-11 (the overlay clearance date) + 1 delivery day (ceil(19/21)) + 2 review days = 2026-12-14, after the 2026-12-13 review: too late. ad-limit_26 (reported 12-10) is never sent.
  - `total_cost` and `option_name` were added beyond the requested fields because case_459's note offers two slots priced in total ("Standard costs $28 total").
  - Rejected: letting the model compute dates or costs.
  - Open: case_459's ad-limit_701 never says "signed", so it reads as `informational` and is not used (see the P7b log).
- D50 **Video observations are mapped to `video_segment_metrics` windows by code (`creative.map_to_segments`).**
  - The model reports `at` (first frame where something is visible) and `until` (last frame in the same continuous run). Both must be frame labels that were sent. Code converts labels to ms.
  - An item seen over [at, until] overlaps a half-open segment [start, end) when at < end and until > start; an item with no `until` is a point inside its segment. A span that merely ends on a segment's first instant does not reach into that segment.
  - An `until` that was not a frame sent is ignored (the item becomes a point), and an item whose `at` was not sent is dropped. A scene's `until` is cut back to the frame before the next scene starts.
  - `get_video_segments` returns each segment's metrics with its `on_screen` list.
  - Measured on the 28 videos re-observed with `until`: 6 invented `until` labels were caught by grounding. Starbucks delivery_03, segment 3000–4000 (690→580 playbacks, 36 CTA clicks): the phone scene (00:02.2–00:04) and 'Order ahead in the app' (00:02.5–00:04).
  - Rejected: asking the model to convert times or to name segments.

## M1 (planner agent)

- D51 **The planner agent (`agent.run_case`) parses the request (question plus notes), builds the ledger with the winning note blocks, and sends a code-computed case summary as the first message. The summary covers request columns, parsed asks and terms, note terms in use, test schedules with their steps, booking options with their arithmetic, and one compact ledger row per ad × scope. The model then runs a tool loop with at most 12 calls; after that only `submit_plan` is offered.**
  - `submit_plan` goes through `validate()`, which checks:
    - funded pairs exist and have no hard blockers
    - the secondary is confirmed
    - the minimum outcome count is met
    - booking options: at most one funded, feasible, projected net > 0 for net_value
    - no unseen citations
    - a propose_test or analyze_comparison ask is answered
  - Errors go back verbatim as the submit_plan tool_result, with up to 2 repair turns. Otherwise `fallback_draft()` (ledger only) runs and `fallback_used` is set in the trace.
  - Dollars come from `assemble()`: funded pairs filled in priority order, each up to `pair_allocation` (headroom, the shared scope cap and remaining budget, blocks all or nothing), or the single option's price.
  - Every request's prompt tokens (input + cache read + cache write) are logged; the peak per case goes in the trace, and over 100K raises `PromptTooLarge`. Tool results over 12,000 chars are cut with a note.
  - One trace JSON per case goes to code/traces/<case_id>.json.
  - Rejected: letting the model write dollar amounts (P-b), and silently truncating prompts.
  - Measured, 2026-12-12, claude-haiku-5-5 at effort medium, 8 cases:
    - 6/6 sample allocations and unallocated budgets match sample_output.csv.
    - 0 fallbacks; peak prompt 14,291 tokens; $0.0266 including parsing.
    - The ledger-only fallback alone also reproduces the 6 sample allocations.

## D52 — Completed comparisons, proposed-test costs and benchmark checks are computed by code (M2)

- Decision:
  - Each comparison's design is read once by the parser model (comparison_reader.md) into changed elements and held-fixed items, each with a verbatim quote or a `catalog:<field>` reference. Code grounds the quotes. Cached in code/.cache/comparisons/<comparison_id>.json; all 98 were read for $0.0374, with 0 grounding errors.
  - Code decides `isolated`: exactly one element changed; audience, placement, offer and spend stated as held fixed; and no held item contradicted by the catalog diff (CTA or media only). 38 of 98 are isolated. ab-test_01 is isolated (attachment only); ab-test_32 is not (cup composition and flavor).
  - get_ab_test returns each arm pooled over its deliveries at as_of (ledger.pool_arm: spend, outcomes, primary, secondary, statuses). It also returns the design lists and the verdict. The planner credits the varied element only when isolated is true. Code fills an analysed comparison's arms, varied and held_fixed.
  - Proposed tests: ledger.test_costs gives estimated = per-arm × arms + fees (or the signed note's schedule cost) and available = budget − rollout allocations, with fits_budget. These are filled only when the request or a note prices the test. fits_deadline comes from test_schedule (D49) only when a result date is required.
  - Benchmarks: tools.benchmark_check returns usable plus reasons (reported by as_of; same success event; audience one of the client's; same secondary window). It is attached to every peer and to every delivery the request names as a reference. The model explains the verdict and may not override it.
- Rejected: crediting the varied element whenever the text names one (ab-test_32 changed two things). Letting the model compute cost or availability.

## D53 — Validator rules added in M2/M3 (code before prompt)

- Booking options project outcomes whenever the pooled count is confirmed, even if the primary value is unavailable. This was the case_59 miss.
- ledger.limit_boundary gives the max failures within a <= limit (or the min successes for >=) with its steps. It is in every pair's secondary (case_03).
- An analysed comparison is required only when code finds a recorded comparison touching the case. The parser tags any "compare" request as analyze_comparison; 7 samples had none to analyse.
- A proposed comparison is required when the request asks for or prices a test, or a signed note gives a test schedule (case_426). It needs exactly two distinct arms and a decision_rule naming the secondary limit. An analysed comparison needs a finding.
- Rationale: 2–4 sentences, ending in a plain sentence (quotes allowed). If only rationale-shape errors remain after 2 repairs, code keeps the plan and trims to 4 sentences (flagged `rationale_trimmed`) instead of falling back.
- money_errors: the validator runs the assembler. A fund=true pair left at $0 by a shared scope cap or the budget gets one repair that shows code's allocation, so the rationale describes the real amounts. The judge found this: consistency rose from 2.95 to 3.27 and judge overall from 3.16 to 3.51.
- get_video_segments gives CTA clicks per 100 playbacks per segment and highest_cta_rate_segment_id. The prompt rule: move the highest-CTA moment earlier, not the drop-off moment. case_01 now cites video-segment_02 (00:03–00:04), as the worked plan does.

## D54 — Runner and output contract (M3 Part A)

- code/main.py:
  - one worker pool (default 4), each worker with its own Repository (sqlite handles are per thread); the LLM client is shared (it is thread-safe);
  - checkpoints in code/.cache/plans/<planner_model>/<case_id>.json, resumed by default; `--no-resume` recomputes; `--planner-model` is used for the A/B.
- output.py renders the exact header, LF, compact single-line JSON, [] when empty. Comparison fields that apply to the other status, or to unpriced tests, are left out when null; metric values keep null and 0.
- contract.py refuses to write on a header, row-count, missing or duplicate case, or non-array JSON problem, on budget, unallocated, scope-cap, ad-limit or eligibility problems, and on a block that is not exactly its price. Caps are recomputed from the tables; block prices come from the checkpoints. `--validate` runs it alone.

## D55 — Evaluator (M3 Part B)

- Layer 1, checks.py: raw SQL only, no campaign_agent code. It checks citations (exist, belong to the case, dated by as_of, and returned by a tool, from the checkpoint's seen_ids), recomputes confirmed cost per outcome and secondary rates, and checks the decision (eligible campaign ads, caps, budget, funded secondary settled and passing). On the 37 worked plans it reports 0 problems, so it does not flag correct plans.
- Layer 2, reference.py: allocation exact match; overlap within $1; unallocated within $1; per-pair metric value, status and meets_limit; comparison status and ID multiset; overall = mean of the five.
- Layer 3, judge.py plus judge_prompt.md on the judge role (Sonnet): its own prompt, a fixed 1–5 rubric over evidence, reasoning, decision and consistency, and an evidence pack built from the raw tables.
  - Calibration: worked plans average 3.51 (none scored 1). Broken copies: wrong ad 1.63, leaked future report 1.78, contradicting rationale 1.65. The worked plan outscored its own broken copy in 32 of 35, 32 of 36 and 33 of 37 cases, never lower.
  - Thresholds from this: FAIL = a layer-1 problem or judge 1; WARN = judge 2–3, a layer-1 warning, a fallback, or reference < 1.
- Planner model A/B (code/evaluation/ab_planner.md): same quality, Haiku 12.4× cheaper. Recommended Haiku; the user decides.

## M4 (2026-12-13): break it, then the full run

- D56 **Fixed booking options priced in the question are booked exactly as priced.** Code lists each option and every combination that shares no ad x scope pair, with combined price, projected counts, the combined projected secondary and feasibility (eligible, within pair headroom, scope cap and budget). The planner picks one with `booking_option_id`; `assemble` books its legs and never prorates. The fallback takes the feasible option with the most projected outcomes. Why: case_293 and case_442 priced options ($60 / $60 / a $42 + $58 bundle) that the per-pair options could not express (bug hunt, confirmed).
- D57 **A question-stated shared cap binds the ads it names together.** The latest one in effect by as_of counts (effective_on, else published_on); one budget across those ads, whatever the scope. Why: 18 scored cases ("The shared cap covers ad_135 and ad_136 together") were over-allocated, e.g. case_82 got $125 against a $110 cap.
- D58 **Ties are broken by ad_id, then scope_id.** The assembler used to keep the planner's listing order, so two pairs tied on cost under one shared cap could swap who got the money between runs. Also: a pair listed twice is funded once and the validator rejects the duplicate; an indivisible price with cents is never cut down to whole dollars (it books $0); a stated rate of 0 per day leaves the test's result date unknown instead of crashing.
- D59 **Instruction-like ad copy is flagged, not followed.** `get_ad` reuses creative.INSTRUCTION_RE and returns a `flags` field plus a note. The trace and checkpoint keep `injection_flags`, which holds question injections (from the parser's suspicious_instructions) and ad-copy injections.
- Missing media file: `creative.cached` returns None instead of raising, so `get_video_segments` keeps its metrics and `inspect_creative` returns a plain error.

## M6 (2026-12-13): final fixes

- D60 **One resolver for value per outcome:** `ledger.contribution_per_outcome`. Precedence:
  1. a winning signed note term (contribution_per_outcome) for that scope x ad;
  2. a question term for that ad approved for the current booking (latest effective date wins);
  3. the CSV `outcome_value_usd`.
  The ledger's net value and the booking options both use it. Why: 6 net_value requests priced the contribution only in the question and booked $0. The resolved terms differ from the ledger's old input in 16 cases, and only those 16 were replanned.
- D61 **Code decides which analysed comparisons appear.** At output assembly, every completed comparison on the case's own deliveries reported by as_of with a cached design is included, with code's arms and design lists. The model writes only the finding; code writes it when missing. Why: in the M4 determinism check, case_01 dropped ab-test_01 in 1 of 2 runs. The rule matches both worked samples that have comparisons (case_01, case_32).
- D62 **`main.py` builds missing creative and comparison caches before planning**, so one command reproduces output.csv.
- D63 (M7) **After the last repair turn, errors that are only about text shape are fixed by code, and the whole plan is validated again.** Shape errors are a rationale outside 2–4 sentences, a proposed test whose decision_rule does not state the secondary limit, and an analysed comparison with an empty finding. Code trims the rationale, writes the rule from the request's own metric names and limit (`agent.code_rule`), and writes the finding from the pooled arms (`code_finding`). Any other error (money, eligibility, unseen citations, a missing required comparison) still means the ledger-only fallback. The limit check (`agent.names_limit`) also accepts "2.0%" and "2 percent"; it used to reject "at or below 2.0%". Rejected: throwing away a plan whose money, eligibility and evidence passed because of its wording. Why: 7 of the 9 M4 fallbacks were caused only by decision_rule wording. The 9 cases were replanned in M7. All 9 passed on the model's own repairs (the code fix was not needed), and their allocations were unchanged.
- D64 (M7) **The planner loop handles every stop_reason explicitly.** On `max_tokens` the cut-off reply is never executed, because it may hold a half-written submit_plan. A refusal ends the loop. Both end in the flagged ledger fallback (`trace["stopped"]`) instead of failing the case. `tool_use` runs the tools, and `end_turn` without a tool call gets one nudge to submit. Neither stop has occurred in any run (all ledgers: planner 1,831 tool_use, 10 end_turn).
