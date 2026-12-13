"""No-LLM checks for the planner's code side: validator, assembler, booking options, fallback (D51)."""
import pytest

from campaign_agent import agent, ledger
from campaign_agent.data import Repository, dataset_dir, load_requests
from campaign_agent.models import FundingChoice, PlanDraft, RequestSpec
from campaign_agent.tools import ToolContext


@pytest.fixture(scope="module")
def case01():
    repo = Repository()
    row = next(r for r in load_requests(dataset_dir() / "sample_marketing_requests.csv") if r.case_id == "case_01")
    perf = ToolContext.for_request(repo, row).perf
    yield RequestSpec(asks=[], columns=row), perf
    repo.close()


def draft(*funded, others=()):
    f = [FundingChoice(ad_id=a, scope_id=s, fund=True, priority=i + 1, reason="r", source_ids=[])
         for i, (a, s) in enumerate(funded)]
    f += [FundingChoice(ad_id=a, scope_id=s, fund=False, priority=None, reason="r", source_ids=[]) for a, s in others]
    return PlanDraft(funding=f, creative_recommendations=[], comparisons=[], evidence_refs=[],
                     rationale="Fund the two passing pairs. The rest stays unallocated.")


def test_validator_rejects_blocked_pairs_and_assembler_fills_caps(case01):
    spec, perf = case01
    good = draft(("ad_12", "scope_110"), ("ad_13", "scope_29"))
    assert agent.validate(good, spec, perf, None, []) == []
    plan = agent.assemble(good, spec, perf, None, "case_01")
    assert [(a.ad_variant_id, a.allocation_usd) for a in plan.allocations] == [("ad_12", 55), ("ad_13", 110)]
    assert plan.unallocated_budget_usd == 15
    bad = draft(("ad_13", "scope_110"), ("ad_99", "scope_1"))       # video fails the uninstall limit; unknown pair
    errs = agent.validate(bad, spec, perf, None, ["delivery_9999"])
    assert any("secondary_fails" in e for e in errs) and any("not a pair" in e for e in errs)
    assert any("delivery_9999" in e for e in errs)
    spec_t = RequestSpec(asks=[{"kind": "propose_test", "detail": "d", "quote": {"source_id": "question", "text": "t"}}],
                         columns=spec.columns)
    assert any("proposed" in e for e in agent.validate(good, spec_t, perf, None, []))


def test_option_mode_is_all_or_nothing_and_at_most_one(case01):
    spec, perf = case01
    opts = [agent.Option("ad_12@scope_110", "ad_12", "scope_110", 55, 5, None, None, True),
            agent.Option("ad_13@scope_29", "ad_13", "scope_29", 110, 9, None, None, True)]
    two = draft(("ad_12", "scope_110"), ("ad_13", "scope_29"))
    assert any("at most one" in e for e in agent.validate(two, spec, perf, opts, []))
    plan = agent.assemble(draft(("ad_13", "scope_29")), spec, perf, opts, "case_01")
    assert [a.allocation_usd for a in plan.allocations] == [110]
    fb = agent.assemble(agent.fallback_draft(spec, perf, opts), spec, perf, opts, "case_01", True)
    assert len(fb.allocations) == 1 and fb.fallback_used


def test_rationale_shape_and_limit_boundary():
    assert agent.rationale_errors("Fund A first at $6.00 per order. Leave $15 unallocated.") == []
    assert len(agent.rationale_errors("One. Two. Three. Four. Five.")) == 1
    assert "plain sentence" in agent.rationale_errors('Fund A. The rest waits."]')[0]
    assert agent.rationale_errors('Fund A. The brief calls it "the default."') == []
    assert agent.trim_rationale("One. Two. Three. Four. Five.") == "One. Two. Three. Four."
    from campaign_agent.models import Secondary
    s = Secondary(name="late", numerator=4, denominator=23, value_pct=17.4, status="confirmed", operator="<=",
                  limit_pct=6, meets_limit=False, window_days=7, settles_on=None, settles_by_deadline=None, source_ids=[])
    b = ledger.limit_boundary(s)
    assert b["max_numerator_within_limit"] == 1 and b["steps"] == "floor(6% x 23) = floor(1.38) = 1"
    assert ledger.limit_boundary(s.model_copy(update={"operator": ">=", "limit_pct": 50}))["min_numerator_to_meet_limit"] == 12


def test_comparison_shape_errors(case01):
    from campaign_agent.models import Comparison
    spec = case01[0]                                   # case_01: seven-day uninstalls <= 10%
    ok = Comparison(status="proposed", comparison_id=None, arms=["current opening", "order ahead first"],
                    varied=["opening"], held_fixed=["audience"], finding=None,
                    decision_rule="Switch if cost per order falls and uninstalls stay at or below 10%.")
    d = draft().model_copy(update={'comparisons': [ok]})
    assert agent.comparison_errors(d, spec) == []
    bad = ok.model_copy(update={"arms": ["A", "a"], "decision_rule": "Switch if it is cheaper."})
    assert len(agent.comparison_errors(draft().model_copy(update={'comparisons': [bad]}), spec)) == 2
    an = Comparison(status="analyzed", comparison_id="ab-test_01", arms=[], varied=[], held_fixed=[], finding=" ")
    assert "finding" in agent.comparison_errors(draft().model_copy(update={'comparisons': [an]}), spec)[0]


def test_money_errors_flag_funded_pairs_left_at_zero(case01):
    spec, perf = case01
    assert agent.money_errors(draft(("ad_12", "scope_110"), ("ad_13", "scope_29")), spec, perf, None) == []
    # ad_13@scope_110 is blocked elsewhere; use a same-scope pair that the shared cap starves, if the case has one
    same = [p for p in perf if p.scope_id == "scope_29" and p.ad_id != "ad_13" and p.eligible]
    if same:
        e = agent.money_errors(draft(("ad_13", "scope_29"), (same[0].ad_id, "scope_29")), spec, perf, None)
        assert e and "receive $0" in e[0] and "ad_13@scope_29=$110" in e[0]


def test_max_tokens_stop_never_runs_the_cut_off_call(case01, tmp_path, monkeypatch):
    """A reply cut at max_tokens may hold a half-written submit_plan: the case must end in the flagged ledger
    fallback, not run it."""
    from campaign_agent.llm import LLM, Response, RoleConfig, Usage

    class CutOff:
        provider = "fake"

        def call(self, **_):
            return Response(content=[{"type": "tool_use", "id": "t1", "name": "submit_plan", "input": {"funding": []}}],
                            stop_reason="max_tokens", usage=Usage(), model="fake")

    cfg = {r: RoleConfig("fake", "low", 10) for r in ("parser", "vision", "planner", "judge")}
    llm = LLM(adapter=CutOff(), config=cfg, cache_dir=tmp_path / "cache", usage_path=tmp_path / "usage.jsonl")
    monkeypatch.setattr(agent, "TRACE_DIR", tmp_path)
    spec = case01[0]
    repo = Repository()
    t = agent.run_case(llm, repo, spec.columns, spec)
    repo.close()
    assert t["stopped"] == "max_tokens" and t["fallback_used"] and t["attempts"] == []
    assert t["plan"]["allocations"]                     # the ledger still funds the passing pairs


def test_decision_rule_limit_matching():
    assert agent.names_limit("stays at or below 2.0%.", 2) and agent.names_limit("stays under 2 percent", 2)
    assert agent.names_limit("at or below 10 %", 10) and agent.names_limit("uninstalls <= 12.5%", 12.5)
    assert not agent.names_limit("stays at or below 12%", 2) and not agent.names_limit("110% of spend", 10)
    assert not agent.names_limit("stays below 10.5%", 10) and not agent.names_limit("Switch if it is cheaper.", 10)


def test_shape_only_errors_are_fixed_by_code_not_fallback(case01):
    """After every repair turn, a plan whose only problem is a missing decision rule keeps the model's funding;
    code writes the rule from the request's metric names and limit, and the full validator then passes."""
    from campaign_agent.models import Comparison
    spec, perf = case01
    t = Comparison(status="proposed", comparison_id=None, arms=["current opening", "order ahead first"],
                   varied=["opening"], held_fixed=["audience"], finding=None, decision_rule=None)
    d = draft(("ad_12", "scope_110"), ("ad_13", "scope_29")).model_copy(update={"comparisons": [t]})
    errs = agent.validate(d, spec, perf, None, [])
    assert errs and set(errs) <= set(agent.comparison_errors(d, spec))
    repo = Repository()
    fixed = agent.fix_shape(d, spec, ToolContext.for_request(repo, spec.columns), spec.columns)
    repo.close()
    assert agent.validate(fixed, spec, perf, None, []) == []
    assert fixed.funding == d.funding and fixed.rationale == d.rationale
    rule = fixed.comparisons[0].decision_rule
    assert "10%" in rule and spec.columns.secondary_metric.replace("_", " ") in rule
