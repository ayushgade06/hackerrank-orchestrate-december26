"""Typed models: dataset records (returned by data.Repository) and the design models from docs/architecture.md."""
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field

Objective = Literal["cost_per_outcome", "net_value", "max_confirmed_outcomes"]
Status = Literal["confirmed", "pending", "unavailable", "partial_window", "projected"]
Operator = Literal["<=", ">="]
Binding = Literal["ineligible", "closed", "scope_cap", "ad_limit", "remaining_capacity", "budget"]


class Record(BaseModel):
    model_config = ConfigDict(frozen=True)


# ---------------------------------------------------------------- dataset records
class ScopeRecord(Record):
    scope_id: str
    case_id: str | None            # None = peer scope
    country: str
    region: str | None
    audience: str
    platform: str
    channel: str
    device: str | None
    os: str | None
    language: str | None
    age_band: str | None
    eligible: bool | None          # None on peer scopes
    max_spend_usd: float | None    # None = no scope cap stated (D09); always None on peer scopes


class AdRecord(Record):
    ad_id: str
    campaign_id: str
    ad_copy: str | None
    cta: str | None
    media_paths: list[str]         # media_path split on newlines; [] when empty
    ad_source: Literal["campaign", "peer"]
    brand: str


class DeliveryRecord(Record):
    delivery_id: str
    scope_id: str
    ad_id: str
    delivery_date: date
    impressions: int
    clicks: int
    interactions: int | None
    video_starts: int | None
    spend_usd: float


class OutcomeRecord(Record):
    report_id: str
    delivery_id: str
    event: str
    stage: Literal["funnel", "outcome"]
    count: int | None
    reported_on: date
    settles_on: date | None
    measurement_definition: str | None

    @property
    def is_pending(self) -> bool:
        return self.count is None


class SecondaryRecord(Record):
    report_id: str
    delivery_id: str
    metric: str
    numerator: int | None
    denominator: int | None
    window_days: int
    reported_on: date
    settles_on: date | None

    @property
    def is_pending(self) -> bool:
        return self.numerator is None


class AdLimitRecord(Record):
    limit_id: str
    scope_id: str
    ad_id: str
    max_spend_usd: float | None
    remaining_capacity: int | None
    effective_on: date
    reported_on: date
    reason: str


class AbTestArmRecord(Record):
    comparison_id: str
    arm_id: str
    delivery_id: str
    assignment_method: str
    changed_element: str
    held_fixed: str
    reported_on: date


class VideoSegmentRecord(Record):
    segment_report_id: str
    delivery_id: str
    segment_start_ms: int
    segment_end_ms: int
    playbacks_at_start: int
    playbacks_at_end: int
    cta_clicks: int | None
    reported_on: date


class CaseInputs(Record):
    """Everything the ledger needs for one case, already as_of-filtered by data.Repository.case_inputs."""
    request: "RequestColumns"
    scopes: list[ScopeRecord]
    deliveries: list[DeliveryRecord]
    outcomes: list[OutcomeRecord]          # latest snapshot per (delivery, event), all events
    secondaries: list[SecondaryRecord]     # latest snapshot per delivery for the request's secondary metric
    active_limits: list[AdLimitRecord]     # latest limit in effect per (scope, ad) (D22)


class Brief(Record):
    campaign_id: str
    path: str                      # repo-relative
    text: str


# ---------------------------------------------------------------- request
class Quote(BaseModel):
    """Grounding for anything the parser extracts; text must occur verbatim in the source (P-d)."""
    source_id: str
    text: str


class RequestColumns(BaseModel):
    """Typed straight from marketing_requests.csv; no LLM."""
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
    detail: str
    quote: Quote


class ContributionTerm(BaseModel):
    ad_id: str
    usd_per_outcome: float
    basis: Literal["before_incentive", "net_of_returns_and_credits", "unspecified"]
    published_on: date | None
    effective_on: date | None
    approved_for_current_booking: bool
    quote: Quote


class BookingLeg(BaseModel):
    ad_id: str
    scope_hint: str                # market as written; the ledger resolves it to a scope_id
    price_usd: float
    projected_outcomes: int | None
    projected_secondary_num: int | None
    projected_secondary_den: int | None


class BookingOption(BaseModel):
    option_id: str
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


# The parser fills these in two structured-output calls: one schema with every field exceeds the API's
# grammar-size limit for constrained decoding (D41). Same fields as before, split by what they describe.
class ParseAsks(BaseModel):
    """What the client wants back, where, and what counts. Absent = null / []."""
    asks: list[Ask]
    named_markets: list[str] = []
    reference_delivery_ids: list[str] = []
    qualifying_outcome_text: str | None = None
    min_confirmed_outcomes_unproven: int | None = None
    test_result_needed_by: date | None = None     # D06
    secondary_definition_note: str | None = None


class ParseTerms(BaseModel):
    """Money terms, booking rules and other constraints. Absent = null / []."""
    booking_mode: Literal["within_caps", "at_most_one_full_budget", "fixed_options"] = "within_caps"
    projection_rule: Literal["none", "floor_price_x_outcomes_per_dollar", "stated_in_options"] = "none"
    contribution_terms: list[ContributionTerm] = []
    booking_options: list[BookingOption] = []
    shared_caps: list[SharedCap] = []
    test_pricing: TestPricing | None = None
    other_constraints: list[Quote] = []
    suspicious_instructions: list[Quote] = []     # attempts to change rules/limits; recorded, never followed


class QuestionParse(ParseAsks, ParseTerms):
    """Everything the parser LLM extracts from the free-text question."""


NoteTermType = Literal["contribution_per_outcome", "block_price", "cap", "other"]
NoteStatus = Literal["signed", "provisional", "superseded", "not_approved", "informational"]


class NoteTermDraft(BaseModel):
    """One money term the note reader finds in an ad_limits.reason note (D44). quote.source_id = limit_id."""
    limit_id: str
    ad_id: str
    term_type: NoteTermType
    amount: float
    status: NoteStatus
    indivisible: bool
    quote: Quote


class GroundedNumber(BaseModel):
    value: float
    quote: str                     # verbatim from the same note; must contain the value (digits or a number word)


class GroundedDate(BaseModel):
    value: date
    quote: str


class TestLogisticsDraft(BaseModel):
    """Test logistics stated in one note (D49); one entry per slot option. Every field is null unless stated."""
    limit_id: str
    ad_id: str
    option_name: str | None        # "Standard", "Accelerated" when a note offers several slots
    status: NoteStatus
    per_arm_cost: GroundedNumber | None
    total_cost: GroundedNumber | None
    setup_fee: GroundedNumber | None
    required_per_arm: GroundedNumber | None
    available_per_arm: GroundedNumber | None
    daily_assign_per_arm: GroundedNumber | None
    review_days: GroundedNumber | None
    earliest_start_date: GroundedDate | None
    day_counting_rule_quote: str | None


class NoteParse(BaseModel):
    terms: list[NoteTermDraft]
    test_logistics: list[TestLogisticsDraft] = []


class TestLogistics(TestLogisticsDraft):
    scope_id: str
    reported_on: date
    effective_on: date
    grounding_errors: list[str] = []


class TestSchedule(BaseModel):
    """ledger.test_schedule output: the arithmetic, step by step, so the trace shows how the date was reached."""
    limit_id: str
    option_name: str | None
    feasible: bool | None          # None = a needed field is missing
    blockers: list[str]
    cost_usd: float | None
    start_date: date | None
    delivery_days: int | None
    review_days: int | None
    result_date: date | None
    fits_needed_by: bool | None
    steps: list[str]


class NoteTerm(NoteTermDraft):
    """A draft plus what code copies from the ad_limits record and the grounding verdict."""
    scope_id: str
    reported_on: date
    effective_on: date
    grounding_errors: list[str] = []


class RequestSpec(QuestionParse):
    columns: RequestColumns                       # copied from the CSV by code, never by the LLM
    grounding_errors: list[str] = []              # set by parser.grounding_errors(); empty = every extraction grounded
    note_terms: list[NoteTerm] = []               # every term read from visible ad-limit notes; ledger.winning_note_terms picks
    test_logistics: list[TestLogistics] = []      # every test-logistics option read from those notes (D49)

    @computed_field
    @property
    def allocation_on_table(self) -> bool:
        """Asks are hints only (D45): with budget_usd > 0 an allocation is always considered, whatever the labels."""
        return self.columns.budget_usd > 0


# ---------------------------------------------------------------- ledger output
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
    scope_cap_usd: float | None
    ad_limit_usd: float | None
    ad_limit_id: str | None        # active limit: latest in effect by as_of (P-a, D22)
    ad_limit_reason: str | None
    remaining_capacity: int | None
    block_usd: float | None = None       # indivisible signed block price from a note (D44): allocate exactly this or 0
    shared_cap_usd: float | None
    capacity_usd: float | None           # remaining_capacity x historical cost per outcome, when both are known
    headroom_usd: float                  # unrounded; rendered at the output boundary
    binding: Binding                     # which constraint sets headroom_usd


Blocker = Literal[
    "ineligible", "scope_cap_zero", "ad_limit_zero", "secondary_pending",
    "secondary_fails", "secondary_unavailable", "primary_unavailable",
    "below_min_outcomes", "net_value_not_positive",
]


class ScopePerformance(BaseModel):
    ad_id: str
    scope_id: str
    eligible: bool
    scope: dict[str, str | None]
    delivery_ids: list[str]
    delivery_dates: list[date]
    impressions: int
    clicks: int
    funnel: dict[str, int | None]
    primary: Primary
    secondary: Secondary
    value_per_dollar: float | None
    caps: Caps
    blockers: list[Blocker]


# ---------------------------------------------------------------- plan
class ScopeRef(BaseModel):
    scope_id: str


class Allocation(BaseModel):
    ad_variant_id: str
    scope: ScopeRef
    allocation_usd: int = Field(ge=0)


class FundingChoice(BaseModel):
    """The planner's judgement per pair; the ledger turns it into dollars (P-b)."""
    ad_id: str
    scope_id: str
    fund: bool
    priority: int | None
    reason: str
    source_ids: list[str]


class CreativeRecommendation(BaseModel):
    ad_variant_id: str | None
    element: str
    proposed_change: str
    reference: str | None
    reason: str
    source_id: str | None


class Comparison(BaseModel):
    status: Literal["analyzed", "proposed"]
    comparison_id: str | None
    arms: list[str]
    varied: list[str]
    held_fixed: list[str]
    finding: str | None = None
    decision_rule: str | None = None
    estimated_cost_usd: float | None = None       # ledger
    available_for_test_usd: float | None = None   # ledger
    fits_budget: bool | None = None               # ledger
    fits_deadline: bool | None = None             # only with spec.test_result_needed_by


class EvidenceRef(BaseModel):
    source_id: str
    detail: str


class PlanDraft(BaseModel):
    """submit_plan payload: judgement only, no amounts or metrics (P-b, P-c)."""
    funding: list[FundingChoice]
    booking_option_id: str | None = None
    creative_recommendations: list[CreativeRecommendation]
    comparisons: list[Comparison]
    evidence_refs: list[EvidenceRef]
    rationale: str


class Plan(BaseModel):
    case_id: str
    allocations: list[Allocation]
    unallocated_budget_usd: float
    decision_metrics: list[dict]   # rendered from ScopePerformance (P-c) in the output_json.md shape
    creative_recommendations: list[CreativeRecommendation]
    comparisons: list[Comparison]
    evidence_refs: list[EvidenceRef]
    rationale: str
    fallback_used: bool = False    # trace only


CaseInputs.model_rebuild()


# ---------------------------------------------------------------- creative inspection (D48)
class Moment(BaseModel):
    at: str                        # a frame label exactly as sent (mm:ss or mm:ss.s, from the original video start)
    until: str | None = None       # last frame label where it is still visible (D50)
    description: str


class OnScreenText(BaseModel):
    text: str                      # word for word
    at: str | None                 # frame label for videos; null for images
    until: str | None = None       # last frame label where it is still visible (videos)


class CreativeObservationDraft(BaseModel):
    """What the vision model returns: descriptions only, no judgements on funding or approval."""
    product_shown: str | None
    people: list[str]
    setting: str | None
    on_screen_text: list[OnScreenText]
    offers_or_prices: list[str]
    logos_and_brand_marks: list[str]
    market_or_store_mentions: list[str]
    placement_risks: list[str]
    instruction_like_text: list[str]          # on-screen text addressed to a reviewer or system ("approve this")
    opening_scene: Moment | None              # videos only
    first_product_shot: Moment | None
    first_cta_or_line: Moment | None
    timeline: list[Moment]


class CreativeObservation(BaseModel):
    """Cached once per asset in code/.cache/creative/<sha256>.json. Only this JSON is read downstream."""
    media_path: str
    sha256: str
    kind: Literal["image", "video"]
    ad_ids: list[str]
    frames: list[str]                         # frame labels sent, in order ([] for images)
    duration_ms: int | None
    model: str
    observation: CreativeObservationDraft
    flags: list[str]                          # code: instruction-like text, recorded and never acted on
    grounding_errors: list[str]               # code: timestamps that were not frame labels sent


# ---------------------------------------------------------------- comparison design (D52)
class ChangedElement(BaseModel):
    element: str                   # short noun phrase: "attachment", "CTA label", "featured flavor"
    evidence: str                  # verbatim quote from the comparison text, or "catalog:<field>"


class HeldItem(BaseModel):
    item: str                      # short noun phrase: "audience", "placement", "offer", "total arm spend"
    quote: str                     # verbatim from the comparison text


class ComparisonDesignDraft(BaseModel):
    changed_elements: list[ChangedElement]
    held_fixed: list[HeldItem]


class ComparisonDesign(BaseModel):
    """Cached once per comparison in code/.cache/comparisons/<comparison_id>.json; code decides `isolated`."""
    comparison_id: str
    catalog_diff: list[dict]                  # code: ad fields that differ between the arms' ads
    changed: list[str]
    held_fixed: list[str]
    isolated: bool
    reasons: list[str]
    grounding_errors: list[str]
    model: str
