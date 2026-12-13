"""Layer 2: score our rows against the worked sample plans (dataset/sample_output.csv)."""
import json

TOL = 1.0


def _alloc(cell) -> dict:
    return {(a["ad_variant_id"], a["scope"]["scope_id"]): float(a["allocation_usd"]) for a in json.loads(cell)}


def _close(a, b, tol=0.011) -> bool:
    return (a is None and b is None) or (a is not None and b is not None and abs(float(a) - float(b)) <= tol)


def metric_match(ours: dict, exp: dict) -> bool:
    p, q = ours.get("primary") or {}, exp.get("primary") or {}
    s, t = ours.get("secondary") or {}, exp.get("secondary") or {}
    return (p.get("status") == q.get("status") and _close(p.get("value"), q.get("value"))
            and s.get("status") == t.get("status") and _close(s.get("value"), t.get("value"), 0.051)
            and s.get("meets_limit") == t.get("meets_limit"))


def score(ours: dict, exp: dict) -> dict:
    a, b = _alloc(ours["allocations_json"]), _alloc(exp["allocations_json"])
    keys = set(a) | set(b)
    within = sum(1 for k in keys if k in a and k in b and abs(a[k] - b[k]) <= TOL)
    om = {(m["ad_variant_id"], m["scope"]["scope_id"]): m for m in json.loads(ours["decision_metrics_json"])}
    em = json.loads(exp["decision_metrics_json"])
    m_hits = sum(1 for m in em if (k := (m["ad_variant_id"], m["scope"]["scope_id"])) in om and metric_match(om[k], m))
    oc, ec = json.loads(ours["comparisons_json"]), json.loads(exp["comparisons_json"])
    sig = lambda cs: sorted((c["status"], c.get("comparison_id") or "") for c in cs)
    r = {"alloc_exact": a == b,
         "alloc_overlap": within / len(keys) if keys else 1.0,
         "unallocated": abs(float(ours["unallocated_budget_usd"]) - float(exp["unallocated_budget_usd"])) <= TOL,
         "metrics": m_hits / len(em) if em else 1.0,
         "comparisons": sig(oc) == sig(ec)}
    r["overall"] = (r["alloc_exact"] + r["alloc_overlap"] + r["unallocated"] + r["metrics"] + r["comparisons"]) / 5
    return r
