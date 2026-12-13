"""Ledger rules the 37 samples never exercise (zero denominators, measured zeros, pooling, >=, capacity),
plus the three worked samples end to end on real data. The full sample comparison lives in
code/scripts/check_ledger_vs_samples.py."""
from datetime import date

import pytest

from campaign_agent.data import Repository, dataset_dir, load_requests
from campaign_agent.ledger import (
    decision_metrics,
    render_decision_metric,
    scope_performance,
)
from campaign_agent.models import (
    AdLimitRecord,
    CaseInputs,
    DeliveryRecord,
    OutcomeRecord,
    RequestColumns,
    ScopeRecord,
    SecondaryRecord,
)

EV, SEC = "order", "return_rate"


def req(objective="cost_per_outcome", op="<=", limit=10.0, value=None, budget=200.0):
    return RequestColumns(case_id="t", campaign_id="c", question="q", as_of=date(2026, 1, 31),
                          decision_deadline=date(2026, 2, 2), budget_usd=budget, objective=objective,
                          success_event=EV, outcome_value_usd=value, incentive_cost_usd=None,
                          secondary_metric=SEC, secondary_operator=op, secondary_limit_pct=limit)


def scope(sid="s1", eligible=True, cap=100.0):
    return ScopeRecord(scope_id=sid, case_id="t", country="US", region="R", audience="a", platform="p",
                       channel="c", device=None, os=None, language=None, age_band=None,
                       eligible=eligible, max_spend_usd=cap)


def dlv(did, spend, sid="s1", ad="ad_1", day=1):
    return DeliveryRecord(delivery_id=did, scope_id=sid, ad_id=ad, delivery_date=date(2026, 1, day),
                          impressions=100, clicks=10, interactions=None, video_starts=None, spend_usd=spend)


def out(did, count, settles=None):
    return OutcomeRecord(report_id=f"o-{did}", delivery_id=did, event=EV, stage="outcome", count=count,
                         reported_on=date(2026, 1, 20), settles_on=settles, measurement_definition=None)


def sec(did, num, den, settles=None, reported=date(2026, 1, 25)):
    return SecondaryRecord(report_id=f"s-{did}", delivery_id=did, metric=SEC, numerator=num, denominator=den,
                           window_days=3, reported_on=reported, settles_on=settles)


def perf(r, deliveries, outcomes, secondaries, scopes=None, limits=()):
    (p,) = scope_performance(CaseInputs(request=r, scopes=scopes or [scope()], deliveries=deliveries,
                                        outcomes=outcomes, secondaries=secondaries, active_limits=list(limits)))
    return p


def test_measured_zero_outcomes_cost_per_outcome_is_unavailable_not_zero():
    p = perf(req(), [dlv("d1", 50.0)], [out("d1", 0)], [sec("d1", 0, 10)])
    assert p.primary.status == "unavailable" and p.primary.value is None and p.primary.qualifying_outcomes == 0


def test_measured_zero_count_and_measured_zero_rate_stay_zero():
    p = perf(req("max_confirmed_outcomes"), [dlv("d1", 50.0)], [out("d1", 0)], [sec("d1", 0, 10)])
    assert (p.primary.value, p.primary.status) == (0, "confirmed")
    assert (p.secondary.value_pct, p.secondary.status, p.secondary.meets_limit) == (0.0, "confirmed", True)


def test_zero_reviewed_denominator_is_unavailable():
    p = perf(req(), [dlv("d1", 50.0)], [out("d1", 5)], [sec("d1", 0, 0)])
    assert (p.secondary.value_pct, p.secondary.status, p.secondary.meets_limit) == (None, "unavailable", None)


def test_missing_reports_are_unavailable():
    p = perf(req(), [dlv("d1", 50.0)], [], [])
    assert p.primary.status == "unavailable" and p.secondary.status == "unavailable"


def test_pending_outcome_and_secondary():
    p = perf(req(), [dlv("d1", 50.0)], [out("d1", None, date(2026, 2, 5))], [sec("d1", None, 9, date(2026, 2, 1))])
    assert p.primary.status == "pending" and p.primary.value is None
    assert p.secondary.status == "pending" and p.secondary.settles_by_deadline is True


def test_pooling_sums_counts_before_dividing():
    p = perf(req(), [dlv("d1", 30.0), dlv("d2", 70.0)], [out("d1", 2), out("d2", 8)],
             [sec("d1", 1, 4), sec("d2", 0, 6)])
    assert p.primary.value == 10.0 and p.primary.qualifying_outcomes == 10
    assert p.secondary.value_pct == 10.0 and p.secondary.meets_limit is True   # 1/10, not mean(25%, 0%)


def test_greater_or_equal_operator():
    p = perf(req(op=">=", limit=75.0), [dlv("d1", 50.0)], [out("d1", 5)], [sec("d1", 3, 4)])
    assert p.secondary.meets_limit is True
    p = perf(req(op=">=", limit=80.0), [dlv("d1", 50.0)], [out("d1", 5)], [sec("d1", 3, 4)])
    assert p.secondary.meets_limit is False


def test_partial_window_when_value_reported_before_window_closes():
    # delivered 01-24, window 3 days -> closes 01-27; value reported 01-25
    p = perf(req(), [dlv("d1", 50.0, day=24)], [out("d1", 5)], [sec("d1", 1, 10)])
    assert p.secondary.status == "partial_window" and p.secondary.value_pct == 10.0


def test_rounding_only_at_output_boundary():
    p = perf(req(), [dlv("d1", 100.0)], [out("d1", 3)], [sec("d1", 1, 3)])
    assert p.primary.value == 100 / 3
    row = render_decision_metric(p)
    assert row["primary"]["value"] == 33.33 and row["secondary"]["value"] == 33.33


@pytest.mark.parametrize("scope_cap, limit_usd, capacity, budget, binding, headroom", [
    (100.0, None, None, 200.0, "scope_cap", 100.0),
    (100.0, 55.0, 12, 200.0, "ad_limit", 55.0),         # case_01 shape: 12 x $9 = $108 > $55
    (100.0, None, 4, 200.0, "remaining_capacity", 36.0),  # 4 units x $9
    (None, None, None, 80.0, "budget", 80.0),             # D09: NULL scope cap
    (0.0, 55.0, None, 200.0, "closed", 0.0),
])
def test_headroom_and_binding(scope_cap, limit_usd, capacity, budget, binding, headroom):
    lim = [] if limit_usd is None and capacity is None else [AdLimitRecord(
        limit_id="l1", scope_id="s1", ad_id="ad_1", max_spend_usd=limit_usd if limit_usd is not None else 999.0,
        remaining_capacity=capacity, effective_on=date(2026, 1, 1), reported_on=date(2026, 1, 1), reason="r")]
    p = perf(req(budget=budget), [dlv("d1", 72.0)], [out("d1", 8)], [sec("d1", 1, 25)],
             scopes=[scope(cap=scope_cap)], limits=lim)
    assert (p.caps.binding, p.caps.headroom_usd) == (binding, headroom)


def test_ineligible_scope_is_excluded_from_decision_metrics():
    p_in = CaseInputs(request=req(), scopes=[scope(eligible=False, cap=None)], deliveries=[dlv("d1", 50.0)],
                      outcomes=[out("d1", 5)], secondaries=[sec("d1", 1, 10)], active_limits=[])
    perf_list = scope_performance(p_in)
    assert perf_list[0].caps.binding == "ineligible" and decision_metrics(perf_list) == []


# ---------------------------------------------------------------- worked samples on real data
@pytest.fixture(scope="module")
def sample():
    repo = Repository()
    reqs = {r.case_id: r for r in load_requests(dataset_dir() / "sample_marketing_requests.csv")}
    yield lambda cid: {(p.ad_id, p.scope_id): p for p in scope_performance(repo.case_inputs(reqs[cid]))}
    repo.close()


def test_case_01(sample):
    s = sample("case_01")
    assert s[("ad_13", "scope_110")].primary.value == 6.0 and s[("ad_13", "scope_110")].secondary.meets_limit is False
    assert s[("ad_12", "scope_110")].caps.binding == "ad_limit" and s[("ad_12", "scope_110")].caps.headroom_usd == 55
    assert s[("ad_12", "scope_29")].secondary.status == "pending"


def test_case_12_net_value(sample):
    s = sample("case_12")
    assert s[("ad_53", "scope_101")].primary.value == 329.0 and round(s[("ad_53", "scope_101")].value_per_dollar, 2) == 5.39
    assert s[("ad_53", "scope_46")].primary.value == 343.0 and round(s[("ad_53", "scope_46")].value_per_dollar, 2) == 4.70


def test_case_03_closed_scope(sample):
    s = sample("case_03")
    assert all(p.caps.binding == "closed" for (ad, sc), p in s.items() if sc == "scope_115")
    assert s[("ad_06", "scope_76")].secondary.meets_limit is True and s[("ad_08", "scope_76")].secondary.meets_limit is False


# ---------------------------------------------------------------- D44: note terms and indivisible blocks
def note(lid, ad, amount, status, reported, kind="block_price", indivisible=True, effective=None, errs=()):
    from campaign_agent.models import NoteTerm, Quote
    return NoteTerm(limit_id=lid, ad_id=ad, term_type=kind, amount=amount, status=status, indivisible=indivisible,
                    quote=Quote(source_id=lid, text=f"${amount:g} total"), scope_id="s9",
                    reported_on=date(2026, 1, reported), effective_on=date(2026, 1, effective or reported),
                    grounding_errors=list(errs))


def test_block_note_shape_case_440_signed_wins_and_allocation_is_block_or_zero():
    """Two signed indivisible blocks in one scope ($60 ad_7, $130 ad_8), an earlier provisional $66 quote for
    ad_7, a later not-approved $50 and a not-yet-effective signed $40. Budget $140."""
    from campaign_agent.ledger import block_prices, pair_allocation, winning_note_terms
    terms = [note("lim_2", "ad_7", 66, "provisional", 10), note("lim_1", "ad_7", 60, "signed", 12),
             note("lim_3", "ad_8", 130, "signed", 12), note("lim_4", "ad_7", 50, "not_approved", 20),
             note("lim_5", "ad_8", 40, "signed", 20, effective=40 - 9),           # effective 2026-01-31 > as_of
             note("lim_6", "ad_8", 10, "signed", 21, errs=["quote not verbatim"])]
    won = winning_note_terms(terms, as_of=date(2026, 1, 30))
    assert {k: t.limit_id for k, t in won.items()} == {("s9", "ad_7", "block_price"): "lim_1",
                                                       ("s9", "ad_8", "block_price"): "lim_3"}
    blocks = block_prices(won)
    assert blocks == {("s9", "ad_7"): 60, ("s9", "ad_8"): 130}

    r = req(budget=140.0)
    s = scope("s9", cap=None)
    perf_ = scope_performance(CaseInputs(
        request=r, scopes=[s], deliveries=[dlv("d7", 20.0, "s9", "ad_7"), dlv("d8", 30.0, "s9", "ad_8")],
        outcomes=[out("d7", 2), out("d8", 3)], secondaries=[sec("d7", 0, 2), sec("d8", 0, 3)], active_limits=[]),
        blocks=blocks)
    c = {p.ad_id: p.caps for p in perf_}
    assert c["ad_8"].block_usd == 130 and pair_allocation(c["ad_8"], 140) == 130     # exactly the block
    assert pair_allocation(c["ad_8"], 100) == 0                                      # never a partial 100
    assert pair_allocation(c["ad_7"], 100) == 60 and pair_allocation(c["ad_7"], 59.99) == 0
    assert c["ad_7"].block_usd == 60 and pair_allocation(c["ad_7"].model_copy(update={"block_usd": None}), 100) == 100


# ---------------------------------------------------------------- D49: test logistics -> result date
def logi(lid="lim_t", reported=10, status="signed", **f):
    from campaign_agent.models import GroundedDate, GroundedNumber, TestLogistics
    g = lambda v: None if v is None else GroundedNumber(value=v, quote=str(v))
    return TestLogistics(limit_id=lid, ad_id="ad_7", option_name=f.get("option"), status=status,
                         per_arm_cost=g(f.get("per_arm")), total_cost=g(f.get("total")), setup_fee=g(f.get("setup")),
                         required_per_arm=g(f.get("req")), available_per_arm=g(f.get("avail")),
                         daily_assign_per_arm=g(f.get("daily")), review_days=g(f.get("review")),
                         earliest_start_date=GroundedDate(value=f["start"], quote="x") if f.get("start") else None,
                         day_counting_rule_quote=f.get("rule"), scope_id="s9", reported_on=date(2026, 1, reported),
                         effective_on=date(2026, 1, reported))


def test_result_date_is_computed_with_steps():
    from campaign_agent.ledger import test_schedule
    t = logi(per_arm=30, setup=5, req=20, avail=25, daily=8, review=3, start=date(2026, 3, 4),
             rule="The start date is day zero.")
    s = test_schedule(t, as_of=date(2026, 3, 1), needed_by=date(2026, 3, 9))
    assert (s.cost_usd, s.delivery_days, s.start_date, s.result_date) == (65, 3, date(2026, 3, 4), date(2026, 3, 10))
    assert s.feasible and s.fits_needed_by is False
    assert "delivery_days = ceil(20 / 8 per day) = 3" in s.steps
    assert "result = 2026-03-04 + 3 delivery + 3 review days = 2026-03-10" in s.steps
    one = test_schedule(t.model_copy(update={"day_counting_rule_quote": "The start date is day one."}), date(2026, 3, 1))
    assert one.result_date == date(2026, 3, 9)                                     # start counted as day one
    late = test_schedule(t, as_of=date(2026, 3, 6))                                # start can't be before as_of
    assert late.start_date == date(2026, 3, 6) and late.result_date == date(2026, 3, 12)


def test_infeasible_missing_and_total_cost_options():
    from campaign_agent.ledger import test_schedule, winning_test_logistics
    short = test_schedule(logi(total=22, req=16, avail=13, daily=16, review=2), as_of=date(2026, 2, 1))
    assert short.feasible is False and short.blockers == ["available 13 < required 16 per arm"] and short.cost_usd == 22
    gap = test_schedule(logi(per_arm=10, req=5), as_of=date(2026, 2, 1))
    assert gap.feasible is None and gap.result_date is None and gap.cost_usd == 20
    items = [logi("lim_a", 5, option="A"), logi("lim_b", 9, option="Std"), logi("lim_b", 9, option="Fast"),
             logi("lim_c", 12, "provisional"), logi("lim_d", 20)]                   # lim_d reported after as_of
    assert [(t.limit_id, t.option_name) for t in winning_test_logistics(items, date(2026, 1, 15))] == \
        [("lim_b", "Std"), ("lim_b", "Fast")]


# ---------------------------------------------------------------- D52: pooled arms and test feasibility
def test_pool_arm_sums_deliveries_and_any_pending_makes_it_pending():
    from campaign_agent.ledger import pool_arm
    r = req()
    dels = [dlv("d1", 30.0), dlv("d2", 20.0)]
    lo = {("d1", EV): out("d1", 3), ("d2", EV): out("d2", 2)}
    ls = {"d1": sec("d1", 1, 20), "d2": sec("d2", 1, 30)}
    a = pool_arm(r, dels, lo, ls)
    assert (a["spend_usd"], a["qualifying_outcomes"], a["primary"]["value"]) == (50.0, 5, 10.0)   # 50 / 5
    assert (a["secondary"]["numerator"], a["secondary"]["denominator"], a["secondary"]["value_pct"]) == (2, 50, 4.0)
    assert a["secondary"]["meets_limit"] is True
    pend = pool_arm(r, dels, {**lo, ("d2", EV): out("d2", None)}, ls)
    assert pend["primary"]["status"] == "pending" and pend["primary"]["value"] is None


def test_test_costs_budget_and_deadline_feasibility():
    from campaign_agent.ledger import test_costs, test_schedule
    from campaign_agent.models import RequestSpec
    q = "A useful test needs $25 of media per arm plus a one-time $10 setup fee."
    spec = RequestSpec(asks=[], columns=req(budget=100.0).model_copy(update={"question": q}),
                       test_pricing={"per_arm_usd": 25, "arms": 2, "fees": [{"name": "setup", "usd": 10, "quote": {
                           "source_id": "question", "text": "$10"}}], "delivery_days": None, "reporting_days": None,
                           "quote": {"source_id": "question", "text": "$25"}})
    t = test_costs(spec, None, allocated_usd=40)
    assert (t["estimated_cost_usd"], t["available_for_test_usd"], t["fits_budget"]) == (60, 60, True)
    assert test_costs(spec, None, allocated_usd=41)["fits_budget"] is False                   # 60 > 59
    none = test_costs(RequestSpec(asks=[], columns=req()), None, 0)
    assert none["estimated_cost_usd"] is None and none["fits_budget"] is None                 # no price: no claim
    sch = test_schedule(logi(per_arm=23, setup=0, req=19, avail=24, daily=21, review=2, start=date(2026, 1, 11),
                             rule="The start date is day zero."), as_of=date(2026, 1, 9), needed_by=date(2026, 1, 13))
    t2 = test_costs(RequestSpec(asks=[], columns=req()), sch, allocated_usd=135)
    assert (t2["estimated_cost_usd"], t2["fits_budget"], t2["fits_deadline"]) == (46, True, False)  # 01-14 > 01-13
