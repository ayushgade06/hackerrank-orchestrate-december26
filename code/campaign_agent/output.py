"""Plan -> output.csv row (problem_statement.md#required-output): compact single-line JSON per cell, [] when
empty, null for pending values, 0 for a measured zero. Nothing here decides anything."""
import csv
import io
import json

HEADER = ["case_id", "allocations_json", "unallocated_budget_usd", "decision_metrics_json",
          "creative_recommendations_json", "comparisons_json", "evidence_refs_json", "rationale"]
# Comparison fields left out when null (they only apply to one status, or to tests the request prices).
OPTIONAL_COMPARISON = ("finding", "decision_rule", "estimated_cost_usd", "available_for_test_usd", "fits_budget",
                       "fits_deadline")


def _j(v) -> str:
    return json.dumps(v, ensure_ascii=False, separators=(",", ":"))


def _num(x: float):
    return int(x) if float(x).is_integer() else round(x, 2)


def row(plan: dict) -> dict:
    comps = [{k: v for k, v in c.items() if not (k in OPTIONAL_COMPARISON and v is None)} for c in plan["comparisons"]]
    return {"case_id": plan["case_id"],
            "allocations_json": _j(plan["allocations"]),
            "unallocated_budget_usd": _num(plan["unallocated_budget_usd"]),
            "decision_metrics_json": _j(plan["decision_metrics"]),
            "creative_recommendations_json": _j(plan["creative_recommendations"]),
            "comparisons_json": _j(comps),
            "evidence_refs_json": _j(plan["evidence_refs"]),
            "rationale": " ".join(plan["rationale"].split())}


def render(rows: list[dict]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=HEADER, lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue()
