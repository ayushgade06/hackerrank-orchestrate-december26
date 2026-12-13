"""Deterministic ledger: pure functions over CaseInputs. No I/O, no LLM.

Numbers stay unrounded inside the ledger; render_decision_metric rounds to 2 dp at the output boundary.
Status rules (docs/decisions.md D02, D04, D11):
- pending: the latest visible snapshot for a delivery has a NULL value.
- unavailable: no report, or a zero denominator (cost per outcome with 0 outcomes, a rate with 0 reviewed).
- partial_window: a secondary value reported before delivery_date + window_days.
- A measured zero (0 outcomes in max_confirmed_outcomes, 0 incidents in a rate) stays 0.
"""
import math
from collections import defaultdict
from datetime import date, timedelta

from .models import (
    AdLimitRecord,
    Caps,
    CaseInputs,
    DeliveryRecord,
    NoteTerm,
    OutcomeRecord,
    Primary,
    ScopePerformance,
    ScopeRecord,
    Secondary,
    SecondaryRecord,
    Status,
    TestLogistics,
    TestSchedule,
)

SCOPE_FIELDS = ("country", "region", "audience", "platform", "channel", "device", "os", "language", "age_band")


def pool_outcomes(dels: list[DeliveryRecord], latest: dict[tuple[str, str], OutcomeRecord],
                  event: str) -> tuple[int | None, Status, list[str]]:
    """Sum one event over a pair's deliveries. Any pending -> pending; any missing -> unavailable."""
    recs = [latest.get((d.delivery_id, event)) for d in dels]
    ids = [r.report_id for r in recs if r]
    if any(r is None for r in recs):
        return None, "unavailable", ids
    if any(r.count is None for r in recs):
        return None, "pending", ids
    return sum(r.count for r in recs), "confirmed", ids


_COLUMN = object()


def primary_metric(req, spend: float, outcomes: int | None, status: Status, ids: list[str],
                   value_usd=_COLUMN) -> Primary:
    """value_usd: the pair's resolved contribution per outcome (contribution_per_outcome); default the CSV column."""
    obj = req.objective
    per = req.outcome_value_usd if value_usd is _COLUMN else value_usd
    value = None
    if status == "confirmed":
        if obj == "cost_per_outcome":
            if outcomes:
                value = spend / outcomes
            else:
                status = "unavailable"      # D04: spend with a measured 0 outcomes has no cost per outcome
        elif obj == "net_value":
            if per is None:
                status = "unavailable"      # no contribution term from the request or a winning note (D60)
            else:
                value = outcomes * (per - (req.incentive_cost_usd or 0.0)) - spend   # D08: net of incentive
        else:
            value = outcomes
    return Primary(name=obj, value=value, unit="count" if obj == "max_confirmed_outcomes" else "USD",
                   status=status, spend_usd=spend, qualifying_outcomes=outcomes, source_ids=ids)


def meets(value: float, operator: str, limit: float) -> bool:
    return value <= limit if operator == "<=" else value >= limit


def secondary_metric(req, dels: list[DeliveryRecord], latest: dict[str, SecondaryRecord]) -> Secondary:
    recs = [latest.get(d.delivery_id) for d in dels]
    present = [r for r in recs if r]
    base = dict(name=req.secondary_metric, operator=req.secondary_operator, limit_pct=req.secondary_limit_pct,
                window_days=present[0].window_days if present else None, source_ids=[r.report_id for r in present])
    pending = [r for r in present if r.numerator is None]
    if pending:
        settles = max((r.settles_on for r in pending if r.settles_on), default=None)
        return Secondary(**base, numerator=None, denominator=sum(r.denominator or 0 for r in present) or None,
                         value_pct=None, status="pending", meets_limit=None, settles_on=settles,
                         settles_by_deadline=None if settles is None else settles <= req.decision_deadline)
    num = sum(r.numerator for r in present)
    den = sum(r.denominator for r in present)
    if len(present) < len(recs) or den == 0:
        return Secondary(**base, numerator=num if present else None, denominator=den if present else None,
                         value_pct=None, status="unavailable", meets_limit=None, settles_on=None,
                         settles_by_deadline=None)
    value = 100 * num / den
    by_delivery = {d.delivery_id: d for d in dels}
    partial = any(r.reported_on < by_delivery[r.delivery_id].delivery_date + timedelta(days=r.window_days)
                  for r in present)
    return Secondary(**base, numerator=num, denominator=den, value_pct=value,
                     status="partial_window" if partial else "confirmed",
                     meets_limit=meets(value, req.secondary_operator, req.secondary_limit_pct),
                     settles_on=None, settles_by_deadline=None)


def contribution_per_outcome(spec, won: dict, ad_id: str, scope_id: str) -> tuple[float | None, str]:
    """D60, the one place a pair's value per qualifying outcome is resolved. Precedence:
    1. a winning signed note term (contribution_per_outcome) for this scope x ad: most specific, signed, in effect;
    2. a question term for this ad approved for the current booking (latest effective_on wins);
    3. the request's outcome_value_usd column.
    Returns (usd or None, source)."""
    note = won.get((scope_id, ad_id, "contribution_per_outcome"))
    if note is not None:
        return note.amount, note.limit_id
    q = [t for t in spec.contribution_terms if t.ad_id == ad_id and t.approved_for_current_booking]
    if q:
        return max(q, key=lambda t: (t.effective_on or t.published_on or date.min)).usd_per_outcome, "question"
    v = spec.columns.outcome_value_usd
    return v, "outcome_value_usd" if v is not None else "none"


def resolved_contributions(spec, won: dict, inputs: CaseInputs) -> dict[tuple[str, str], float | None]:
    """(scope_id, ad_id) -> contribution_per_outcome for every delivered pair of the case."""
    return {(d.scope_id, d.ad_id): contribution_per_outcome(spec, won, d.ad_id, d.scope_id)[0] for d in inputs.deliveries}


def winning_note_terms(terms: list[NoteTerm], as_of: date) -> dict[tuple[str, str, str], NoteTerm]:
    """(scope_id, ad_id, term_type) -> the note term that applies (D44). Only grounded, signed terms in effect
    by as_of count; the latest reported_on wins. provisional / superseded / not_approved / informational terms
    and "other" amounts are recorded in the RequestSpec but never used."""
    won: dict[tuple[str, str, str], NoteTerm] = {}
    for t in sorted(terms, key=lambda t: (t.reported_on, t.effective_on, t.limit_id)):   # later overwrites
        if (t.status == "signed" and t.term_type != "other" and not t.grounding_errors
                and t.reported_on <= as_of and t.effective_on <= as_of):
            won[(t.scope_id, t.ad_id, t.term_type)] = t
    return won


def block_prices(won: dict[tuple[str, str, str], NoteTerm]) -> dict[tuple[str, str], float]:
    """(scope_id, ad_id) -> indivisible block price, from the winning block_price terms."""
    return {(s, a): t.amount for (s, a, kind), t in won.items() if kind == "block_price" and t.indivisible}


def winning_test_logistics(items: list[TestLogistics], as_of: date) -> list[TestLogistics]:
    """D49, same rule as D44: grounded, signed, in effect by as_of; per (scope, ad) only the latest reported note's
    options count (a note can offer several slot options)."""
    ok = [t for t in items if t.status == "signed" and not t.grounding_errors
          and t.reported_on <= as_of and t.effective_on <= as_of]
    latest: dict[tuple[str, str], date] = {}
    for t in ok:
        k = (t.scope_id, t.ad_id)
        latest[k] = max(latest.get(k, t.reported_on), t.reported_on)
    return [t for t in ok if t.reported_on == latest[(t.scope_id, t.ad_id)]]


def test_schedule(t: TestLogistics, as_of: date, arms: int = 2, needed_by: date | None = None) -> TestSchedule:
    """Result date and cost of one test option, from the note's fields only (D49).
    delivery_days = ceil(required_per_arm / daily_assign_per_arm), whole days; start = max(earliest_start_date, as_of);
    result = start + delivery_days + review_days, minus 1 if the note counts the start date as day one."""
    v = lambda g: None if g is None else g.value
    req, avail, daily, review = v(t.required_per_arm), v(t.available_per_arm), v(t.daily_assign_per_arm), v(t.review_days)
    steps, blockers = [], []
    if t.total_cost is not None:
        cost = t.total_cost.value
        steps.append(f"cost = total {cost:g} (quoted)")
    elif t.per_arm_cost is not None:
        setup = v(t.setup_fee) or 0.0
        cost = t.per_arm_cost.value * arms + setup
        steps.append(f"cost = {t.per_arm_cost.value:g} x {arms} arms + setup {setup:g} = {cost:g}")
    else:
        cost = None
        steps.append("cost unknown: no per-arm or total price stated")
    if req is not None and avail is not None and avail < req:
        blockers.append(f"available {avail:g} < required {req:g} per arm")
        steps.append(f"infeasible: {blockers[-1]}")
    if daily is not None and daily <= 0:                 # a stated 0 per day can never deliver: treat as unknown
        daily = None
    missing = [n for n, x in (("required_per_arm", req), ("daily_assign_per_arm", daily), ("review_days", review)) if x is None]
    if missing:
        steps.append(f"result date unknown: missing {', '.join(missing)}")
        return TestSchedule(limit_id=t.limit_id, option_name=t.option_name, feasible=False if blockers else None,
                            blockers=blockers, cost_usd=cost, start_date=None, delivery_days=None, review_days=None,
                            result_date=None, fits_needed_by=None, steps=steps)
    delivery_days = math.ceil(req / daily)
    steps.append(f"delivery_days = ceil({req:g} / {daily:g} per day) = {delivery_days}")
    start = as_of
    if t.earliest_start_date is not None:
        start = max(t.earliest_start_date.value, as_of)
        steps.append(f"start = max(earliest start {t.earliest_start_date.value}, as_of {as_of}) = {start}")
    else:
        steps.append(f"start = as_of {start} (no start date stated)")
    rule = (t.day_counting_rule_quote or "").lower()
    offset = -1 if ("day one" in rule or "day 1" in rule) else 0
    steps.append("start counts as day zero (" + (repr(t.day_counting_rule_quote) if t.day_counting_rule_quote
                                                 else "no rule stated; assumed") + ")" if offset == 0
                 else f"start counts as day one ({t.day_counting_rule_quote!r}): subtract 1")
    result = start + timedelta(days=delivery_days + int(review) + offset)
    steps.append(f"result = {start} + {delivery_days} delivery + {int(review)} review"
                 + (" - 1" if offset else "") + f" days = {result}")
    fits = None if needed_by is None else result <= needed_by
    if needed_by is not None:
        steps.append(f"needed by {needed_by}: {'fits' if fits else 'too late'}")
    return TestSchedule(limit_id=t.limit_id, option_name=t.option_name, feasible=not blockers, blockers=blockers,
                        cost_usd=cost, start_date=start, delivery_days=delivery_days, review_days=int(review),
                        result_date=result, fits_needed_by=fits, steps=steps)


def pair_allocation(c: Caps, available_usd: float) -> float:
    """Dollars for one funded pair, given what is left to spend. An indivisible block is exactly its price
    or 0, never in between (D44); otherwise as much as headroom and availability allow."""
    room = min(c.headroom_usd, available_usd)
    if c.block_usd is not None:
        return c.block_usd if room >= c.block_usd else 0.0
    return max(room, 0.0)


def pool_arm(req, dels: list[DeliveryRecord], latest_o: dict, latest_s: dict) -> dict:
    """One A/B arm over its deliveries visible by as_of: pooled spend, outcomes, primary, secondary (D52).
    Same rules as a ledger pair: any pending report makes the pool pending."""
    spend = sum(d.spend_usd for d in dels)
    n, status, ids = pool_outcomes(dels, latest_o, req.success_event)
    p = primary_metric(req, spend, n, status, ids)
    s = secondary_metric(req, dels, latest_s)
    return {"delivery_ids": [d.delivery_id for d in dels], "spend_usd": spend, "qualifying_outcomes": n,
            "primary": {"name": p.name, "value": p.value, "unit": p.unit, "status": p.status},
            "secondary": {"numerator": s.numerator, "denominator": s.denominator, "value_pct": s.value_pct,
                          "status": s.status, "meets_limit": s.meets_limit, "settles_on": s.settles_on},
            "source_ids": ids + s.source_ids}


def test_costs(spec, schedule: "TestSchedule | None", allocated_usd: float) -> dict:
    """Proposed-test money, only when the request or its notes price the test (D52):
    estimated = per-arm x arms + one-time fees (or the note's schedule cost); available = budget - rollout."""
    tp = spec.test_pricing
    est, steps = None, []
    if tp is not None and tp.per_arm_usd is not None:
        fees = sum(f.usd for f in tp.fees)
        est = tp.per_arm_usd * tp.arms + fees
        steps.append(f"estimated = {tp.per_arm_usd:g} x {tp.arms} arms + fees {fees:g} = {est:g}")
    elif schedule is not None and schedule.cost_usd is not None:
        est = schedule.cost_usd
        steps.append(f"estimated = {est:g} (note {schedule.limit_id})")
    if est is None:
        return {"estimated_cost_usd": None, "available_for_test_usd": None, "fits_budget": None,
                "fits_deadline": schedule.fits_needed_by if schedule else None, "steps": ["no test price stated"]}
    avail = spec.columns.budget_usd - allocated_usd
    steps.append(f"available = budget {spec.columns.budget_usd:g} - rollout {allocated_usd:g} = {avail:g}")
    return {"estimated_cost_usd": est, "available_for_test_usd": avail, "fits_budget": est <= avail + 1e-9,
            "fits_deadline": schedule.fits_needed_by if schedule else None, "steps": steps}


def limit_boundary(s: Secondary) -> dict | None:
    """For a rate over a settled denominator: the most failures still within a <= limit, or the fewest successes
    needed for a >= limit, with the arithmetic. Answers 'how many late orders could the cohort tolerate'."""
    if s.denominator in (None, 0) or s.numerator is None:
        return None
    raw = s.limit_pct * s.denominator / 100
    if s.operator == "<=":
        k = math.floor(raw + 1e-9)
        return {"max_numerator_within_limit": k, "current_numerator": s.numerator,
                "steps": f"floor({s.limit_pct:g}% x {s.denominator}) = floor({raw:.2f}) = {k}"}
    k = math.ceil(raw - 1e-9)
    return {"min_numerator_to_meet_limit": k, "current_numerator": s.numerator,
            "steps": f"ceil({s.limit_pct:g}% x {s.denominator}) = ceil({raw:.2f}) = {k}"}


def caps(scope: ScopeRecord, limit: AdLimitRecord | None, primary: Primary, budget: float,
         block_usd: float | None = None) -> Caps:
    """Headroom for one pair on its own: min(scope cap, ad limit, capacity in dollars, budget).
    Scope caps are shared across ads; the allocator accounts for that later."""
    cpo = primary.spend_usd / primary.qualifying_outcomes if primary.qualifying_outcomes else None
    cap_rc = limit.remaining_capacity if limit else None
    capacity_usd = cap_rc * cpo if (cap_rc is not None and cpo is not None) else (0.0 if cap_rc == 0 else None)
    common = dict(scope_cap_usd=scope.max_spend_usd, ad_limit_usd=limit.max_spend_usd if limit else None,
                  ad_limit_id=limit.limit_id if limit else None, ad_limit_reason=limit.reason if limit else None,
                  remaining_capacity=cap_rc, block_usd=block_usd, shared_cap_usd=None, capacity_usd=capacity_usd)
    if not scope.eligible:
        return Caps(**common, headroom_usd=0.0, binding="ineligible")
    if scope.max_spend_usd == 0:
        return Caps(**common, headroom_usd=0.0, binding="closed")
    # ties go to the earlier constraint in this order
    options = [("scope_cap", scope.max_spend_usd), ("ad_limit", common["ad_limit_usd"]),
               ("remaining_capacity", capacity_usd), ("budget", budget)]
    binding, headroom = min(((n, v) for n, v in options if v is not None), key=lambda x: x[1])
    return Caps(**common, headroom_usd=max(headroom, 0.0), binding=binding)


def blockers(sp_eligible: bool, c: Caps, p: Primary, s: Secondary) -> list[str]:
    out = []
    if not sp_eligible:
        out.append("ineligible")
    if c.binding == "closed":
        out.append("scope_cap_zero")
    if c.ad_limit_usd == 0:
        out.append("ad_limit_zero")
    if p.status != "confirmed":
        out.append("primary_unavailable")
    out += {"pending": ["secondary_pending"], "unavailable": ["secondary_unavailable"]}.get(s.status, [])
    if s.meets_limit is False:
        out.append("secondary_fails")
    if p.name == "net_value" and p.value is not None and p.value <= 0:
        out.append("net_value_not_positive")
    return out


def scope_performance(inputs: CaseInputs, budget: float | None = None,
                      blocks: dict[tuple[str, str], float] | None = None,
                      contributions: dict[tuple[str, str], float | None] | None = None) -> list[ScopePerformance]:
    """One ScopePerformance per client ad x scope with at least one visible delivery (eligible or not).
    blocks: block_prices(winning_note_terms(spec.note_terms, as_of))."""
    req = inputs.request
    budget = req.budget_usd if budget is None else budget
    scopes = {s.scope_id: s for s in inputs.scopes}
    outcomes = {(o.delivery_id, o.event): o for o in inputs.outcomes}
    secondaries = {s.delivery_id: s for s in inputs.secondaries if s.metric == req.secondary_metric}
    limits = {(l.scope_id, l.ad_id): l for l in inputs.active_limits}
    by_delivery: dict[str, list[OutcomeRecord]] = defaultdict(list)
    for o in inputs.outcomes:
        by_delivery[o.delivery_id].append(o)
    pairs: dict[tuple[str, str], list[DeliveryRecord]] = defaultdict(list)
    for d in inputs.deliveries:
        if d.scope_id in scopes:
            pairs[(d.scope_id, d.ad_id)].append(d)

    out = []
    for (scope_id, ad_id), dels in sorted(pairs.items()):
        scope = scopes[scope_id]
        spend = sum(d.spend_usd for d in dels)
        n, status, ids = pool_outcomes(dels, outcomes, req.success_event)
        p = primary_metric(req, spend, n, status, ids,
                           *(() if contributions is None else (contributions.get((scope_id, ad_id)),)))
        s = secondary_metric(req, dels, secondaries)
        c = caps(scope, limits.get((scope_id, ad_id)), p, budget, (blocks or {}).get((scope_id, ad_id)))
        funnel: dict[str, int | None] = {}
        for o in (o for d in dels for o in by_delivery[d.delivery_id] if o.stage == "funnel"):
            prev = funnel.get(o.event, 0)
            funnel[o.event] = None if (prev is None or o.count is None) else prev + o.count
        value_per_dollar = p.value / spend if (p.name == "net_value" and p.value is not None and spend) else None
        out.append(ScopePerformance(
            ad_id=ad_id, scope_id=scope_id, eligible=bool(scope.eligible),
            scope={f: getattr(scope, f) for f in SCOPE_FIELDS},
            delivery_ids=[d.delivery_id for d in dels], delivery_dates=[d.delivery_date for d in dels],
            impressions=sum(d.impressions for d in dels), clicks=sum(d.clicks for d in dels),
            funnel=funnel, primary=p, secondary=s, value_per_dollar=value_per_dollar, caps=c,
            blockers=blockers(bool(scope.eligible), c, p, s)))
    return out


# ---------------------------------------------------------------- output boundary
def r2(v):
    if v is None:
        return None
    return round(v, 2) if isinstance(v, float) else v


def render_decision_metric(sp: ScopePerformance) -> dict:
    """One decision_metrics_json row in the output_json.md shape (P-c)."""
    p, s = sp.primary, sp.secondary
    pv = p.value if p.value is None or p.unit == "count" else r2(float(p.value))
    return {
        "ad_variant_id": sp.ad_id,
        "scope": {"scope_id": sp.scope_id},
        "spend_usd": r2(float(p.spend_usd)),
        "qualifying_outcomes": p.qualifying_outcomes,
        "primary": {"name": p.name, "value": pv, "unit": p.unit, "status": p.status},
        "secondary": {"name": s.name, "value": r2(s.value_pct), "unit": "percent", "status": s.status,
                      "operator": s.operator, "limit": s.limit_pct, "meets_limit": s.meets_limit},
    }


def decision_metrics(perf: list[ScopePerformance]) -> list[dict]:
    """D03: every ad x scope with a delivery in an eligible scope, nothing from ineligible scopes."""
    return [render_decision_metric(sp) for sp in perf if sp.eligible]
