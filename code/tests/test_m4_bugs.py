"""M4 bug hunt: one regression test per confirmed bug (each failed before its fix). Specs carry what the parser
extracted for these scored cases (code/runs/parser-*.jsonl), so no LLM is called."""
from datetime import date

import pytest

from campaign_agent import agent, ledger
from campaign_agent.data import Repository, dataset_dir, load_requests
from campaign_agent.models import (
    BookingLeg,
    BookingOption,
    FundingChoice,
    PlanDraft,
    Quote,
    RequestSpec,
    SharedCap,
    TestLogistics,
)

REQS = {r.case_id: r for r in load_requests(dataset_dir() / "marketing_requests.csv")}
Q = Quote(source_id="question", text="q")
RAT = "Fund the pair. It passes the limit."


@pytest.fixture(scope="module")
def repo():
    r = Repository()
    yield r
    r.close()


def case(repo, cid, **kw):
    row = REQS[cid]
    return RequestSpec(asks=[], columns=row, **kw), ledger.scope_performance(repo.case_inputs(row))


def fc(ad, scope, p=1, fund=True):
    return FundingChoice(ad_id=ad, scope_id=scope, fund=fund, priority=p, reason="r", source_ids=[])


def plan_draft(funding, option=None):
    return PlanDraft(funding=funding, booking_option_id=option, creative_recommendations=[], comparisons=[],
                     evidence_refs=[], rationale=RAT)


def test_duplicate_pair_is_rejected_and_funded_once(repo):
    spec, perf = case(repo, "case_82")
    d = plan_draft([fc("ad_135", "scope_1381", 1), fc("ad_135", "scope_1381", 2)])
    assert any("once" in e for e in agent.validate(d, spec, perf, None, []))
    plan = agent.assemble(d, spec, perf, None, "case_82")
    assert sum(a.allocation_usd for a in plan.allocations) == 72          # the active ad limit, not 2 x 72


def test_question_shared_cap_in_effect_binds_both_ads(repo):
    caps = [SharedCap(ad_ids=["ad_135", "ad_136"], cap_usd=133, published_on=date(2026, 9, 29),
                      effective_on=date(2026, 9, 29), quote=Q),
            SharedCap(ad_ids=["ad_135", "ad_136"], cap_usd=110, published_on=date(2026, 10, 5),
                      effective_on=date(2026, 10, 5), quote=Q)]
    spec, perf = case(repo, "case_82", shared_caps=caps)
    plan = agent.assemble(agent.fallback_draft(spec, perf, None), spec, perf, None, "case_82")
    assert sum(a.allocation_usd for a in plan.allocations) == 110 and plan.unallocated_budget_usd == 15
    future = [caps[0], caps[1].model_copy(update={"effective_on": date(2026, 10, 9)})]   # not in effect at as_of
    spec2, _ = case(repo, "case_82", shared_caps=future)
    assert sum(a.allocation_usd for a in agent.assemble(agent.fallback_draft(spec2, perf, None), spec2, perf, None,
                                                         "case_82").allocations) == 125


def opts_293():
    leg = lambda ad, m, usd, n, a, b: BookingLeg(ad_id=ad, scope_hint=m, price_usd=usd, projected_outcomes=n,
                                                 projected_secondary_num=a, projected_secondary_den=b)
    return [BookingOption(option_id="seattle_video", legs=[leg("ad_13", "Seattle", 60, 12, 3, 20)], quote=Q),
            BookingOption(option_id="boston_text", legs=[leg("ad_12", "Boston", 60, 8, 1, 20)], quote=Q),
            BookingOption(option_id="bundle", legs=[leg("ad_13", "Seattle", 42, 10, 1, 12),
                                                    leg("ad_12", "Boston", 58, 7, 1, 18)], quote=Q)]


def test_question_booking_options_are_booked_as_priced(repo):
    spec, perf = case(repo, "case_293", booking_mode="fixed_options", booking_options=opts_293())
    opts = agent.question_options(spec, perf)
    by = {o.option_id: o for o in opts}
    assert "bundle+seattle_video" not in by and "boston_text+bundle" not in by      # overlapping: never stacked
    assert by["seattle_video+boston_text"].feasible and by["seattle_video+boston_text"].projected_outcomes == 20
    d = plan_draft([], "bundle")
    assert agent.validate(d, spec, perf, opts, []) == []
    plan = agent.assemble(d, spec, perf, opts, "case_293")
    assert sorted((a.ad_variant_id, a.allocation_usd) for a in plan.allocations) == [("ad_12", 58), ("ad_13", 42)]
    assert plan.unallocated_budget_usd == 20
    fb = agent.assemble(agent.fallback_draft(spec, perf, opts), spec, perf, opts, "case_293", True)
    assert sum(a.allocation_usd for a in fb.allocations) == 120                     # most projected orders: 20
    assert any("booking_option_id" in e for e in agent.validate(plan_draft([fc("ad_13", "scope_291")]), spec, perf, opts, []))


def test_block_price_with_cents_is_never_cut_down(repo):
    spec, perf = case(repo, "case_82")
    perf = [sp.model_copy(update={"caps": sp.caps.model_copy(update={"block_usd": 65.5})}) if sp.ad_id == "ad_135"
            else sp for sp in perf]
    opts = agent.booking_options(spec, perf, {})
    plan = agent.assemble(plan_draft([fc("ad_135", "scope_1381")]), spec, perf, opts, "case_82")
    assert plan.allocations == [] and plan.unallocated_budget_usd == 125


def test_zero_daily_assignment_rate_is_unknown_not_a_crash():
    g = lambda v, q: {"value": v, "quote": q}
    t = TestLogistics(limit_id="ad-limit_1", ad_id="ad_1", option_name=None, status="signed", per_arm_cost=None,
                      total_cost=None, setup_fee=None, required_per_arm=g(20, "20 per arm"), available_per_arm=None,
                      daily_assign_per_arm=g(0, "0 per day"), review_days=g(2, "2 days"), earliest_start_date=None,
                      day_counting_rule_quote=None, scope_id="scope_1", reported_on=date(2026, 1, 1),
                      effective_on=date(2026, 1, 1))
    s = ledger.test_schedule(t, date(2026, 1, 2))
    assert s.result_date is None and any("daily_assign_per_arm" in x for x in s.steps)


def test_two_submit_plans_in_one_turn_each_get_a_tool_result():
    """case_166: the model called submit_plan twice in one turn; only the last got a tool_result and the API
    returned 400. A stub model replays that shape and checks every tool_use is answered in the next message."""
    from campaign_agent.llm import Response, Usage
    row = next(r for r in load_requests(dataset_dir() / "sample_marketing_requests.csv") if r.case_id == "case_01")
    bad = {"funding": [], "creative_recommendations": [], "comparisons": [], "evidence_refs": [], "rationale": "x"}

    class Stub:
        config = {"planner": type("C", (), {"model": "stub"})()}

        def __init__(self):
            self.n = 0

        def turn(self, role, system, messages, tools, case_id=None):
            last = messages[-1]
            if len(messages) > 1:
                asked = {b["id"] for b in messages[-2]["content"] if b["type"] == "tool_use"}
                answered = {b["tool_use_id"] for b in last["content"] if b["type"] == "tool_result"}
                assert asked <= answered, f"unanswered tool_use: {asked - answered}"
            self.n += 1
            calls = [{"type": "tool_use", "id": f"t{self.n}{i}", "name": "submit_plan", "input": bad} for i in "ab"]
            return Response(content=calls, stop_reason="tool_use", usage=Usage(), model="stub")
    agent.TRACE_DIR = agent.TRACE_DIR.parent / ".cache" / "test_traces"
    t = agent.run_case(Stub(), Repository(), row, spec=RequestSpec(asks=[], columns=row))
    assert t["fallback_used"] and t["repairs"] == 2


def test_d60_contribution_precedence_note_then_question_then_column():
    """M6: a net_value request whose contribution per unit is only in the question used to read 'unavailable' and book
    $0 (case_296 class). Made-up IDs."""
    from test_ledger import dlv, note, out, req, scope, sec

    from campaign_agent.models import ContributionTerm
    r = req(objective="net_value", value=None, budget=150.0)
    inputs = __import__("campaign_agent.models", fromlist=["CaseInputs"]).CaseInputs(
        request=r, scopes=[scope(cap=150.0)], deliveries=[dlv("d1", 100, ad="ad_1"), dlv("d2", 100, ad="ad_2")],
        outcomes=[out("d1", 10), out("d2", 10)], secondaries=[sec("d1", 1, 50), sec("d2", 1, 50)], active_limits=[])
    term = lambda ad, usd: ContributionTerm(ad_id=ad, usd_per_outcome=usd, basis="net_of_returns_and_credits",
                                            published_on=None, effective_on=None, approved_for_current_booking=True,
                                            quote=Q)
    spec = RequestSpec(asks=[], columns=r, contribution_terms=[term("ad_1", 18), term("ad_2", 25)])
    before = ledger.scope_performance(inputs)
    assert all(sp.primary.status == "unavailable" for sp in before)            # the old behaviour
    won = {("s1", "ad_2", "contribution_per_outcome"): note("lim_9", "ad_2", 30, "signed", 1, kind="contribution_per_outcome")}
    assert ledger.contribution_per_outcome(spec, won, "ad_2", "s1") == (30, "lim_9")       # 1. winning note
    assert ledger.contribution_per_outcome(spec, won, "ad_1", "s1") == (18, "question")    # 2. question term
    col = RequestSpec(asks=[], columns=req(objective="net_value", value=12.0))
    assert ledger.contribution_per_outcome(col, {}, "ad_1", "s1") == (12.0, "outcome_value_usd")  # 3. column
    after = {sp.ad_id: sp for sp in ledger.scope_performance(inputs, contributions=ledger.resolved_contributions(spec, {}, inputs))}
    assert after["ad_1"].primary.value == 10 * 18 - 100 and after["ad_2"].primary.value == 10 * 25 - 100
    fb = agent.assemble(agent.fallback_draft(spec, list(after.values()), None), spec, list(after.values()), None, "t")
    assert fb.allocations and fb.allocations[0].ad_variant_id == "ad_2"        # higher value per dollar now leads


def test_d61_code_decides_which_analysed_comparisons_appear(repo):
    row = next(r for r in load_requests(dataset_dir() / "sample_marketing_requests.csv") if r.case_id == "case_01")
    assert agent.required_comparisons(repo, row) == ["ab-test_01"]
    dropped = agent.include_comparisons({"comparisons": [{"status": "proposed", "comparison_id": None}]}, repo, row)
    a = dropped["comparisons"][0]
    assert a["comparison_id"] == "ab-test_01" and a["arms"] == ["arm_01", "arm_02"] and "arm_01" in a["finding"]
    assert dropped["comparisons"][1]["status"] == "proposed"
    kept = agent.include_comparisons({"comparisons": [
        {"status": "analyzed", "comparison_id": "ab-test_01", "finding": "Model text."},
        {"status": "analyzed", "comparison_id": "ab-test_999", "finding": "Not in this case."}]}, repo, row)
    assert [c["comparison_id"] for c in kept["comparisons"]] == ["ab-test_01"]
    assert kept["comparisons"][0]["finding"] == "Model text."
