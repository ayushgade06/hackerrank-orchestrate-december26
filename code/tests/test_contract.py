"""Output contract (M3): render a case_01 plan, then break it one rule at a time."""
from campaign_agent import contract, output
from campaign_agent.data import Repository, dataset_dir, load_requests

REQS = [r for r in load_requests(dataset_dir() / "sample_marketing_requests.csv") if r.case_id == "case_01"]


def plan(allocs, unalloc, **over):
    p = {"case_id": "case_01", "allocations": [{"ad_variant_id": a, "scope": {"scope_id": s}, "allocation_usd": x}
                                               for a, s, x in allocs],
         "unallocated_budget_usd": unalloc, "decision_metrics": [], "creative_recommendations": [],
         "comparisons": [], "evidence_refs": [], "rationale": "Fund both. Keep 15."}
    return output.render([{**output.row(p), **over}])


GOOD = [("ad_12", "scope_110", 55), ("ad_13", "scope_29", 110)]


def test_good_file_passes_and_is_compact_lf():
    txt = plan(GOOD, 15)
    assert contract.check(txt, REQS, Repository()) == []
    assert "\r" not in txt and '""allocation_usd"":55}' in txt and ",15," in txt and ',[],' in txt


def test_refusals():
    repo = Repository()
    assert any("block price 60" in e for e in contract.check(plan(GOOD, 15), REQS, repo,
                                                               {"case_01": {("scope_110", "ad_12"): 60}}))
    assert any("unallocated 20" in e for e in contract.check(plan(GOOD, 20), REQS, repo))
    assert any("exceeds scope max spend" in e for e in
               contract.check(plan([("ad_12", "scope_110", 55), ("ad_13", "scope_29", 125)], 0), REQS, repo))
    assert any("not an array of objects" in e for e in
               contract.check(plan(GOOD, 15, evidence_refs_json='[1]'), REQS, repo))
    assert any("1 rows for 2" in e for e in contract.check(plan(GOOD, 15), REQS * 2, repo))
    assert contract.check("case_id\ncase_01\n", REQS, repo)[0].startswith("header")
