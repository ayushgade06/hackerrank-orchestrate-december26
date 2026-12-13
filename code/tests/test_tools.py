"""Every tool on sample case_01 (as_of 2026-06-05), no LLM."""
import json

import pytest

from campaign_agent.data import Repository, dataset_dir, load_requests
from campaign_agent.tools import TOOL_SPECS, TOOLS, ToolContext, run_tool


@pytest.fixture(scope="module")
def ctx():
    repo = Repository()
    req = next(r for r in load_requests(dataset_dir() / "sample_marketing_requests.csv") if r.case_id == "case_01")
    yield ToolContext.for_request(repo, req)
    repo.close()


def ok(ctx, name, **args):
    r = run_tool(ctx, name, args)
    assert not r.is_error, r.content
    return json.loads(r.content), r


def test_every_tool_has_a_spec():
    assert sorted(TOOLS) == sorted(["get_brief", "list_scopes", "get_scope_performance", "get_ab_test",
                                    "get_video_segments", "get_ad", "inspect_creative",
                                    "lookup_peer_benchmark", "submit_plan"])
    assert all(len(s.description) > 80 for s in TOOL_SPECS)


def test_brief(ctx):
    body, r = ok(ctx, "get_brief")
    assert body["campaign_id"] == "campaign_03" and r.source_ids == [body["source_id"]]


def test_list_scopes(ctx):
    body, r = ok(ctx, "list_scopes")
    assert len(body["scopes"]) == 2 and all(s in ctx.seen_ids for s in r.source_ids)
    assert {s["scope_id"] for s in body["scopes"]} <= set(r.source_ids)


def test_scope_performance_matches_ledger_and_carries_ids(ctx):
    body, r = ok(ctx, "get_scope_performance")
    assert len(body["pairs"]) == len(ctx.perf)
    kinds = {i.split("_")[0] for i in r.source_ids}
    assert {"scope", "delivery", "outcome-report", "secondary-report", "ad"} <= kinds
    # secondary-report_05 is reported after as_of (test_data.py): it must never reach the model
    assert "secondary-report_05" not in ctx.seen_ids
    one, _ = ok(ctx, "get_scope_performance", scope_id=ctx.perf[0].scope_id, ad_id=ctx.perf[0].ad_id)
    assert len(one["pairs"]) == 1


def test_ab_test(ctx):
    listing, _ = ok(ctx, "get_ab_test")
    assert listing["comparisons"]
    body, r = ok(ctx, "get_ab_test", comparison_id="ab-test_01")
    video, text = (body["arms"][a]["results"][0] for a in ("arm_01", "arm_02"))
    assert (video["qualifying_outcomes"], video["primary"]["value"], video["secondary"]["value_pct"]) == (12, 6.0, 12.0)
    assert (text["qualifying_outcomes"], text["primary"]["value"], text["secondary"]["value_pct"]) == (8, 9.0, 4.0)
    assert video["secondary"]["meets_limit"] is False and text["secondary"]["meets_limit"] is True
    assert "ab-test_01" in r.source_ids and "isolated" in body["design"] or "note" in body["design"]


def test_video_segments_and_ad(ctx):
    dids = sorted(ctx.case_delivery_ids())
    hits = [run_tool(ctx, "get_video_segments", {"delivery_id": d}) for d in dids]
    good = [h for h in hits if not h.is_error]
    assert good and any(i.startswith("video-segment_") for i in good[0].source_ids)
    body, _ = ok(ctx, "get_ad", ad_id=ctx.perf[0].ad_id)
    assert body["campaign_id"] == "campaign_03"


def test_peer_benchmark(ctx):
    body, _ = ok(ctx, "lookup_peer_benchmark")
    assert len(body["peers"]) == 4 and "warning" in body


def test_errors_come_back_as_results(ctx):
    assert run_tool(ctx, "inspect_creative", {"ad_id": "ad_12"}).is_error         # no media file
    assert run_tool(ctx, "no_such_tool", {}).is_error
    assert run_tool(ctx, "get_ad", {"ad_id": "ad_999"}).is_error                 # not in this case
    assert run_tool(ctx, "get_ad", {"wrong": 1}).is_error                        # schema violation
    assert run_tool(ctx, "get_video_segments", {"delivery_id": "delivery_9999"}).is_error
    assert run_tool(ctx, "get_scope_performance", {"scope_id": "scope_9999"}).is_error


def test_submit_plan_flags_unseen_citations(ctx):
    sp = ctx.perf[0]
    plan = {"funding": [{"ad_id": sp.ad_id, "scope_id": sp.scope_id, "fund": True, "priority": 1,
                         "reason": "r", "source_ids": [sp.delivery_ids[0], "delivery_9998"]}],
            "creative_recommendations": [], "comparisons": [],
            "evidence_refs": [{"source_id": "outcome-report_9997", "detail": "d"}], "rationale": "r"}
    body, _ = ok(ctx, "submit_plan", **plan)
    assert body["unseen_citations"] == ["delivery_9998", "outcome-report_9997"]
    assert ctx.plan is not None and "delivery_9998" not in ctx.seen_ids
