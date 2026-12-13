"""Layer 3: LLM judge (role "judge", Sonnet). Its own prompt and fixed rubric; sees the request, the plan row and
an evidence pack built by code from the raw tables. Never sees the planner's prompt, trace or tools."""
import json
from pathlib import Path

from pydantic import BaseModel, Field

from .checks import Raw, case_facts, id_errors, pair_numbers

PROMPT = Path(__file__).with_name("judge_prompt.md")


class Score(BaseModel):
    evidence: int = Field(ge=1, le=5)
    reasoning: int = Field(ge=1, le=5)
    decision: int = Field(ge=1, le=5)
    consistency: int = Field(ge=1, le=5)
    overall: int = Field(ge=1, le=5)
    issues: list[str]


def evidence_pack(raw: Raw, req: dict, row: dict) -> dict:
    f = case_facts(raw, req)
    cells = {k: json.loads(row[k]) for k in row if k.endswith("_json")}
    pairs = {(m["ad_variant_id"], m["scope"]["scope_id"]) for m in cells["decision_metrics_json"]}
    pairs |= {(a["ad_variant_id"], a["scope"]["scope_id"]) for a in cells["allocations_json"]}
    out_pairs = []
    for ad, sc in sorted(pairs):
        n = pair_numbers(raw, req, f, ad, sc)
        s = f["scopes"].get(sc, {})
        lim = f["active"].get((sc, ad))
        out_pairs.append({"ad_id": ad, "scope_id": sc, "in_case": sc in f["scopes"], "eligible": bool(s.get("eligible")),
                          "region": s.get("region"), "channel": s.get("channel"),
                          "scope_max_spend_usd": s.get("max_spend_usd"),
                          "ad_limit_usd": lim["max_spend_usd"] if lim else None,
                          "ad_limit_remaining_capacity": lim["remaining_capacity"] if lim else None,
                          "historical_spend_usd": n["spend"], "outcomes": n["outcomes"],
                          "cost_per_outcome": round(n["cpo"], 2) if n["cpo"] is not None else None,
                          "secondary_pct": round(n["rate"], 2) if n["rate"] is not None else None,
                          "secondary_counts": f"{n['num']}/{n['den']}", "secondary_settled": n["secondary_settled"],
                          "secondary_settles_on": n["secondary_settles_on"]})
    cited = [e["source_id"] for e in cells["evidence_refs_json"]]
    cited += [c["source_id"] for c in cells["creative_recommendations_json"] if c.get("source_id")]
    cited += [c["comparison_id"] for c in cells["comparisons_json"] if c.get("comparison_id")]
    return {"as_of": req["as_of"], "pairs": out_pairs,
            "cited": [{"id": i, "ok": not (e := id_errors(raw, i, req, f)), "problems": e} for i in dict.fromkeys(cited)]}


def judge(llm, raw: Raw, req: dict, row: dict, tag: str) -> Score:
    keys = ("case_id", "question", "as_of", "decision_deadline", "budget_usd", "objective", "success_event",
            "outcome_value_usd", "incentive_cost_usd", "secondary_metric", "secondary_operator", "secondary_limit_pct")
    user = ("REQUEST\n" + json.dumps({k: req[k] for k in keys}, ensure_ascii=False)
            + "\n\nPLAN\n" + json.dumps(row, ensure_ascii=False)
            + "\n\nEVIDENCE PACK (code, from raw tables at as_of)\n"
            + json.dumps(evidence_pack(raw, req, row), ensure_ascii=False, default=str))
    system = PROMPT.read_text(encoding="utf-8").replace(
        "{{OUTPUT_SCHEMA}}", json.dumps(Score.model_json_schema(), separators=(",", ":")))
    return llm.complete("judge", system, user, output_model=Score, case_id=f"{req['case_id']}:{tag}").parsed
