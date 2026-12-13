# Architecture (draft for approval)

Status: design only. No implementation until it's approved. The decision lines are in [decisions.md](decisions.md) (D13–D21 are the user's design, P-a…P-e are my proposals). The evidence comes from [data_notes.md](data_notes.md).

**Core idea:** the model reads and judges, and the code computes and enforces.

## 1. Flow per request

```
marketing_requests.csv row
  │
  ├─► RequestColumns  (typed straight from the CSV; no LLM)
  │
  ├─► Parser (LLM, structured output)  ── reads question + brief + visible ad_limits.reason
  │      └─► RequestSpec  ── grounding check: every number has a verbatim quote found in its source
  │
  ├─► Ledger.build(spec)  ── ScopePerformance for every ad × scope in the case (as_of-filtered DAL)
  │
  ├─► Planner agent (LLM tool loop, ≤ 12 tool calls, then must call submit_plan)
  │      tools: get_brief, list_scopes, get_scope_performance, get_ab_test, get_video_segments,
  │             get_ad, inspect_creative (vision), lookup_peer_benchmark, submit_plan
  │      └─► PlanDraft (judgement: what to fund/exclude and why, comparisons, creative recs, citations)
  │
  ├─► Assembler (code): PlanDraft + ledger ─► Plan (allocations, unallocated, decision_metrics, test costs)
  │
  ├─► Validator ── fail ─► repair turn with exact errors (≤ 2) ── still failing ─► ledger-only fallback (flagged)
  │
  └─► output.csv row + code/traces/<case_id>.json + checkpoint
```

## 2. Components

| Component | Kind | Responsibility |
| --- | --- | --- |
| Data-access layer (DAL) | code | The only reader of `dataset/`. SQLite opened read-only. Every query takes the request context and applies `reported_on <= as_of` (D01). Ad limits are also filtered on `effective_on <= decision_deadline` (D10). Returns the latest snapshot per (delivery, event/metric). Peer rows are reachable only via `ads.campaign_id` or a reference delivery_id named in the RequestSpec. |
| Ledger | code | Pools deliveries per ad × scope and computes cost per outcome, rates, net value, value per dollar, statuses, meets_limit with the operator, active limit (P-a), headroom = min(scope cap, active ad limit, shared cap, remaining budget), incentive projections (D08) and test cost/feasibility. Produces allocation candidates and the fallback plan. |
| Parser | LLM | Free text to RequestSpec. CSV columns are never re-parsed. |
| Planner | LLM | Reads ledger tables, comparisons and creatives, and decides what is fundable and why. |
| Vision | LLM | `inspect_creative`: an image, or video frames that ffmpeg extracts at requested timestamps. Cached by (path, timestamps, prompt hash). |
| Assembler | code | Turns judgement into contract JSON using ledger numbers only. |
| Validator | code | Checks contract and ledger rules (§5). |
| LLM client | code | OpenAI-compatible chat completions configured from env, per-call cache (P-e), retries with backoff, token/cost accounting. |
| Runner | code | CLI, checkpoint/resume, CSV writer, trace writer, usage report. |

## 3. Directory layout (proposed)

```
code/
  main.py                    # CLI: run all | --case case_01 | --resume ; writes output.csv at repo root
  requirements.txt           # pydantic, openai-compatible HTTP client (httpx), nothing provider-specific
  README.md                  # reproduction steps
  campaign_agent/            # package name set by the user in P3 (D25)
    models.py                # dataset records + RequestColumns, RequestSpec, ScopePerformance, PlanDraft, Plan (all pydantic)
    data.py                  # Repository: the only sqlite access, read-only, as_of-filtered (D26)
    ledger.py                # metrics, statuses, caps, candidates, fallback plan
    parser.py                # LLM → RequestSpec + grounding check
    tools.py                 # tool schemas + handlers (thin wrappers over dal/ledger)
    planner.py               # tool loop, call cap, repair turns
    assemble.py              # PlanDraft + ledger → Plan → CSV cells
    validator.py
    media.py                 # ffmpeg frame extraction, image loading
    llm.py                   # client, cache, retry, usage
  prompts/
    parser.md  planner.md  vision.md
  tests/
    test_ledger.py           # golden: case_01, case_12, case_03 reproduce sample numbers exactly
    test_validator.py        # each rule fires on a broken plan
  scripts/
    explore_data.py          # exists; exploration only (D12)
  traces/                    # one JSON per scored case (goes into code.zip)
  evaluation/
    main.py                  # evaluator over traces + output.csv
    evaluation.md            # one verdict per scored case_id
    usage_report.md
```

`.cache/` (LLM and vision cache) and checkpoints stay at the repo root, which is git-ignored. That's 10 modules: fewer would mix the LLM and no-LLM parts, which is the boundary this design depends on.

## 4. Models (pydantic v2)

```python
from datetime import date
from typing import Literal
from pydantic import BaseModel, Field

Objective = Literal["cost_per_outcome", "net_value", "max_confirmed_outcomes"]
Status = Literal["confirmed", "pending", "unavailable", "partial_window", "projected"]
Operator = Literal["<=", ">="]


class Quote(BaseModel):
    """Grounding for anything the parser extracts. Checked: quote occurs verbatim in source."""
    source_id: str                      # case_id, limit_id, or brief path
    text: str


# ---------------------------------------------------------------- request
class RequestColumns(BaseModel):
    """Typed straight from marketing_requests.csv. No LLM."""
    case_id: str
    campaign_id: str
    question: str
    as_of: date
    decision_deadline: date
    budget_usd: float
    objective: Objective
    success_event: str
    outcome_value_usd: float | None
    incentive_cost_usd: float | None
    secondary_metric: str
    secondary_operator: Operator
    secondary_limit_pct: float


AskKind = Literal[
    "allocate", "booking_order", "explain_blocker", "max_tolerable_count",
    "analyze_comparison", "propose_test", "price_test", "creative_brief",
    "placement_check", "benchmark_check", "credit_single_element", "funnel_vs_outcome",
]


class Ask(BaseModel):
    kind: AskKind
    detail: str                         # e.g. "propose a single opening-shot test with a timestamp"
    quote: Quote


class ContributionTerm(BaseModel):
    ad_id: str
    usd_per_outcome: float
    basis: Literal["before_incentive", "net_of_returns_and_credits", "unspecified"]
    published_on: date | None
    effective_on: date | None
    approved_for_current_booking: bool  # False for "next-cycle revision. Not approved..."
    quote: Quote


class BookingLeg(BaseModel):
    ad_id: str
    scope_hint: str                     # market name as written; ledger resolves to scope_id
    price_usd: float
    projected_outcomes: int | None      # when the plan states it (fixed options)
    projected_secondary_num: int | None
    projected_secondary_den: int | None


class BookingOption(BaseModel):
    option_id: str                      # "seattle_video", "bundle", or the limit_id
    legs: list[BookingLeg]
    indivisible: bool = True
    quote: Quote


class SharedCap(BaseModel):
    ad_ids: list[str]
    cap_usd: float
    published_on: date | None
    effective_on: date | None
    quote: Quote


class Fee(BaseModel):
    name: str
    usd: float
    quote: Quote


class TestPricing(BaseModel):
    per_arm_usd: float | None
    arms: int = 2
    fees: list[Fee] = []
    delivery_days: int | None
    reporting_days: int | None
    quote: Quote


class RequestSpec(BaseModel):
    columns: RequestColumns
    asks: list[Ask]
    named_markets: list[str] = []
    reference_delivery_ids: list[str] = []
    qualifying_outcome_text: str        # the "Count ..." sentence, verbatim
    min_confirmed_outcomes_unproven: int | None = None
    booking_mode: Literal["within_caps", "at_most_one_full_budget", "fixed_options"] = "within_caps"
    projection_rule: Literal["none", "floor_price_x_outcomes_per_dollar", "stated_in_options"] = "none"
    contribution_terms: list[ContributionTerm] = []
    booking_options: list[BookingOption] = []
    shared_caps: list[SharedCap] = []
    test_pricing: TestPricing | None = None
    test_result_needed_by: date | None = None   # D06: only when the text names a result date
    secondary_definition_note: str | None = None  # e.g. audited-share definitions for ">=" cases
    other_constraints: list[Quote] = []         # anything else binding, kept verbatim for the planner


# ---------------------------------------------------------------- ledger
class Primary(BaseModel):
    name: Objective
    value: float | None
    unit: Literal["USD", "count"]
    status: Status
    spend_usd: float
    qualifying_outcomes: int | None
    source_ids: list[str]


class Secondary(BaseModel):
    name: str
    numerator: int | None
    denominator: int | None
    value_pct: float | None
    status: Status
    operator: Operator
    limit_pct: float
    meets_limit: bool | None
    window_days: int | None
    settles_on: date | None
    settles_by_deadline: bool | None
    source_ids: list[str]


class Caps(BaseModel):
    scope_cap_usd: float | None          # None = no scope cap (D09)
    ad_limit_usd: float | None
    ad_limit_id: str | None              # active limit (P-a)
    ad_limit_reason: str | None          # the planner must read it (clearances, creative rules)
    remaining_capacity: int | None
    shared_cap_usd: float | None
    headroom_usd: float                  # min of the above and the remaining budget, floored


class ScopePerformance(BaseModel):
    ad_id: str
    scope_id: str
    eligible: bool
    scope: dict[str, str | None]         # country, region, audience, platform, channel, device, os, language, age_band
    delivery_ids: list[str]
    delivery_dates: list[date]
    impressions: int
    clicks: int
    funnel: dict[str, int | None]        # funnel events, latest by as_of; decoys flagged by the DAL
    primary: Primary
    secondary: Secondary
    value_per_dollar: float | None       # net_value only
    caps: Caps
    blockers: list[Literal[
        "ineligible", "scope_cap_zero", "ad_limit_zero", "secondary_pending",
        "secondary_fails", "secondary_unavailable", "primary_unavailable",
        "below_min_outcomes", "net_value_not_positive",
    ]]


# ---------------------------------------------------------------- plan
class ScopeRef(BaseModel):
    scope_id: str


class Allocation(BaseModel):
    ad_variant_id: str
    scope: ScopeRef
    allocation_usd: int = Field(ge=0)


class FundingChoice(BaseModel):          # what the planner decides (P-b)
    ad_id: str
    scope_id: str
    fund: bool
    priority: int | None                 # booking order when budget can't cover all
    reason: str
    source_ids: list[str]


class CreativeRecommendation(BaseModel):
    ad_variant_id: str | None
    element: str
    proposed_change: str
    reference: str | None                # timestamp "00:03–00:04", image detail, or copy line
    reason: str
    source_id: str | None


class Comparison(BaseModel):
    status: Literal["analyzed", "proposed"]
    comparison_id: str | None
    arms: list[str]
    varied: list[str]
    held_fixed: list[str]
    finding: str | None = None           # analyzed
    decision_rule: str | None = None     # proposed
    estimated_cost_usd: float | None = None      # filled by the ledger
    available_for_test_usd: float | None = None  # filled by the ledger
    fits_budget: bool | None = None              # filled by the ledger
    fits_deadline: bool | None = None            # only if spec.test_result_needed_by (D06)


class EvidenceRef(BaseModel):
    source_id: str
    detail: str


class PlanDraft(BaseModel):              # submit_plan payload: judgement only
    funding: list[FundingChoice]
    booking_option_id: str | None = None # for at_most_one / fixed_options modes
    creative_recommendations: list[CreativeRecommendation]
    comparisons: list[Comparison]
    evidence_refs: list[EvidenceRef]
    rationale: str


class Plan(BaseModel):                   # what reaches output.csv
    case_id: str
    allocations: list[Allocation]
    unallocated_budget_usd: float
    decision_metrics: list[dict]         # rendered from ScopePerformance (P-c), output_json.md shape
    creative_recommendations: list[CreativeRecommendation]
    comparisons: list[Comparison]
    evidence_refs: list[EvidenceRef]
    rationale: str
    fallback_used: bool = False          # trace only, not a CSV column
```

## 5. Validator rules

1. Allocations only on eligible scopes. Each allocation is at most that pair's headroom, and each scope total is at most the scope cap. The sum is at most the budget.
2. `unallocated = budget − Σ allocations`, never negative.
3. Every funded pair has a confirmed primary metric and a secondary with `status == confirmed` and `meets_limit == true` under the request's operator. All 59 funded sample pairs satisfy this. It also meets `min_confirmed_outcomes_unproven` when that's set, and net > 0 in net_value modes.
4. The booking mode is respected: one option at most, no partial blocks, no prorating.
5. Every `source_id` in evidence, creative recommendations and comparisons exists, belongs to this case (or is a named reference or peer), and has `reported_on <= as_of`.
6. The decision_metrics row set equals the eligible ad × scope pairs with deliveries (D03).
7. Every Ask in the spec is answered: `propose_test` has a proposed comparison, `price_test` has a cost and fits_budget, `analyze_comparison` has an analyzed comparison with the real comparison and arm IDs, and so on.
8. The JSON shapes match output_json.md: arrays of objects, `[]` when empty, null vs 0.

## 6. Where it's weak, and what I'd change

1. **The planner shouldn't write dollar amounts (P-b).** 45 of 57 funded sample scopes sit exactly at a cap, and the rest are "what's left". If the model emits `allocation_usd`, the validator mostly catches arithmetic slips and burns repair turns. Proposed instead: the model returns a `FundingChoice` per pair (fund or don't, priority, reason) or a `booking_option_id`, and the ledger fills the amounts.
   - This isn't pure rules. The model still decides fundability where the data can't, such as a creative failing a placement clearance, a reference extract not being comparable, or a test not being worth running.
2. **The parser sees too little.** Contribution terms (case_59, case_145), indivisible booking prices, and creative requirements ("Artwork must…", "Book Now and must show…") live in `ad_limits.reason`, not in the question (P-d).
   - Every extracted number needs a quote that a deterministic check finds in its source. Otherwise a parser error flows silently into a confident ledger number.
3. **12 tool calls is tight if the tools are fine-grained.** A case can have 4 scopes × 5 ads. `get_scope_performance` should return the whole case table in one call (optionally filtered), and the ledger table should go into the first prompt. Tool calls then go to the things that need judgement: comparisons, segments, creatives and peers.
4. **Caching per request is wrong (P-e).** Key per call on (model, messages, tools, params). Temperature 0 isn't deterministic on every provider, so reproducibility comes from the cache, not from temperature.
5. **The as_of guarantee has gaps the DAL can't close.** Briefs, question text and media carry no dates, and video segments have no as_of rows after the cutoff.
   - Peers have no `case_id`, so the DAL needs an explicit rule: only peers filed under the request's campaign, or delivery_ids named in the spec.
   - The guarantee covers the database, not the prose.
6. **The fallback is the pure-rules path the challenge penalises.** That's fine as a safety net, but report the fallback rate in evaluation.md and treat any fallback as a bug to fix.
7. **The evaluator mustn't grade the ledger with the ledger.** If evaluation reuses `ledger.py` to check numbers, a ledger bug passes its own test. The evaluator should recompute numbers with independent SQL (the queries in `explore_data.py` already reproduce the samples). It should also judge reasoning separately, using an LLM judge with a rubric or rule checks on claims vs cited records.
8. **Vision cost and capability.** 28 mp4 and 60 jpg files. VISION_MODEL may not accept video, so `media.py` extracts frames with ffmpeg (installed) at the timestamps the planner asks for, or at segment bounds from `video_segment_metrics`. The result is cached per media and timestamps.
9. **Decision metrics belong to the ledger (P-c).** The row set and every value are fixed by D03 and the ledger. Having the model copy them only adds a way to get them wrong.

I agree with the rest: a single agent, read-only tools, the ledger owning the numbers, a typed RequestSpec, bounded repair, provider-agnostic config and checkpointing.
