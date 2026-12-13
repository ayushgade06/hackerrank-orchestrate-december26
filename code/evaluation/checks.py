"""Layer 1: deterministic checks, recomputed straight from the raw sqlite tables (no campaign_agent code).

Evidence: every cited ID exists, belongs to the case (its scopes, their deliveries and reports, the campaign's ads
and peer deliveries), was reported by as_of, and (for our plans) was returned to the planner by a tool.
Numbers: confirmed primary cost_per_outcome and secondary rates are recomputed from the latest reports by as_of.
Decision: eligible scopes only, scope and ad-limit caps, budget reconciles, every funded pair's secondary passes
on settled evidence against the request's threshold.
"""
import json
import re
import sqlite3
from collections import defaultdict
from pathlib import Path

DATASET = Path(__file__).resolve().parents[2] / "dataset"
TABLES = ["case_scopes", "delivery_report", "outcome_reports", "secondary_reports", "ad_limits", "ads", "ab_tests",
          "video_segment_metrics"]
TOL = 0.011


class Raw:
    def __init__(self):
        self.db = sqlite3.connect("file::memory:", uri=True)
        self.db.row_factory = sqlite3.Row
        for t in TABLES:
            self.db.execute(f"ATTACH DATABASE ? AS {t}", (f"{(DATASET / f'{t}.sqlite').as_uri()}?mode=ro",))

    def q(self, sql, *a):
        return [dict(r) for r in self.db.execute(sql, a)]


def _ops(op: str, v: float, lim: float) -> bool:
    return v <= lim + 1e-9 if op == "<=" else v >= lim - 1e-9


def case_facts(raw: Raw, req: dict) -> dict:
    cid, as_of, camp = req["case_id"], req["as_of"], req["campaign_id"]
    scopes = {r["scope_id"]: r for r in raw.q("SELECT * FROM case_scopes WHERE case_id=?", cid)}
    ph = ",".join("?" * len(scopes)) or "''"
    dels = {r["delivery_id"]: r for r in raw.q(
        f"SELECT d.* FROM delivery_report d JOIN ads a ON a.ad_id=d.ad_id WHERE (d.scope_id IN ({ph}) "
        f"OR a.campaign_id=?)", *scopes, camp)}
    ads = {r["ad_id"]: r for r in raw.q("SELECT * FROM ads WHERE campaign_id=?", camp)}
    limits = raw.q(f"SELECT * FROM ad_limits WHERE scope_id IN ({ph}) ORDER BY reported_on, effective_on", *scopes)
    active = {}
    for lim in limits:
        if lim["reported_on"] <= as_of and lim["effective_on"] <= as_of:
            active[(lim["scope_id"], lim["ad_id"])] = lim
    return {"scopes": scopes, "dels": dels, "ads": ads, "limits": {x["limit_id"]: x for x in limits},
            "active": active}


def id_errors(raw: Raw, sid: str, req: dict, f: dict) -> list[str]:
    """Exists / belongs to the case / reported by as_of."""
    as_of = req["as_of"]
    pre = sid.rsplit("_", 1)[0] if re.fullmatch(r"[a-z-]+_\d+", sid or "") else None

    def chk(rows, belongs, date_key):
        if not rows:
            return [f"{sid}: does not exist"]
        r = rows[0]
        e = [] if belongs(r) else [f"{sid}: does not belong to this case"]
        if date_key and str(r[date_key]) > as_of:
            e.append(f"{sid}: {date_key} {r[date_key]} is after as_of {as_of} (future evidence)")
        return e
    if sid == req["case_id"]:
        return []
    if pre == "case":
        return [f"{sid}: another case"]
    if pre == "scope":
        return chk(raw.q("SELECT * FROM case_scopes WHERE scope_id=?", sid), lambda r: r["scope_id"] in f["scopes"], None)
    if pre == "delivery":
        return chk(raw.q("SELECT * FROM delivery_report WHERE delivery_id=?", sid),
                   lambda r: r["delivery_id"] in f["dels"], "delivery_date")
    if pre in ("outcome-report", "secondary-report"):
        t = "outcome_reports" if pre == "outcome-report" else "secondary_reports"
        return chk(raw.q(f"SELECT * FROM {t} WHERE report_id=?", sid), lambda r: r["delivery_id"] in f["dels"],
                   "reported_on")
    if pre == "ad":
        return chk(raw.q("SELECT * FROM ads WHERE ad_id=?", sid), lambda r: r["ad_id"] in f["ads"], None)
    if pre == "ad-limit":
        return chk(raw.q("SELECT * FROM ad_limits WHERE limit_id=?", sid), lambda r: r["scope_id"] in f["scopes"],
                   "reported_on")
    if pre == "ab-test":
        rows = raw.q("SELECT * FROM ab_tests WHERE comparison_id=?", sid)
        return chk(rows, lambda r: any(x["delivery_id"] in f["dels"] for x in rows), "reported_on")
    if pre == "video-segment":
        return chk(raw.q("SELECT * FROM video_segment_metrics WHERE segment_report_id=?", sid),
                   lambda r: r["delivery_id"] in f["dels"], "reported_on")
    if sid and (sid.startswith("dataset/") or sid.startswith("media/")):
        p = DATASET.parent / sid if sid.startswith("dataset/") else DATASET / sid
        return [] if p.exists() else [f"{sid}: file does not exist"]
    return [f"{sid!r}: unknown ID form"]


def pair_numbers(raw: Raw, req: dict, f: dict, ad: str, scope: str) -> dict:
    """Pooled over the pair's deliveries by as_of, latest report per delivery."""
    as_of = req["as_of"]
    dels = [d for d in f["dels"].values() if d["ad_id"] == ad and d["scope_id"] == scope
            and d["delivery_date"] <= as_of]
    spend = sum(d["spend_usd"] for d in dels)
    n, settled_o, num, den, settled_s, missing, settles = 0, True, 0, 0, True, [], []
    for d in dels:
        o = raw.q("SELECT * FROM outcome_reports WHERE delivery_id=? AND event=? AND reported_on<=? "
                  "ORDER BY reported_on DESC, report_id DESC LIMIT 1", d["delivery_id"], req["success_event"], as_of)
        if not o or o[0]["count"] is None:
            missing.append(d["delivery_id"])
        else:
            n += o[0]["count"]
            settled_o &= (o[0]["settles_on"] or "") <= as_of
        s = raw.q("SELECT * FROM secondary_reports WHERE delivery_id=? AND metric=? AND reported_on<=? "
                  "ORDER BY reported_on DESC, report_id DESC LIMIT 1", d["delivery_id"], req["secondary_metric"], as_of)
        if not s or s[0]["numerator"] is None or s[0]["denominator"] is None:
            settled_s = False
        else:
            num, den = num + s[0]["numerator"], den + s[0]["denominator"]
            settles.append(s[0]["settles_on"] or "")
            settled_s &= (s[0]["settles_on"] or "") <= as_of
    return {"deliveries": len(dels), "spend": spend, "outcomes": None if missing else n, "outcomes_settled": settled_o,
            "cpo": spend / n if dels and not missing and n else None,
            "rate": 100 * num / den if den else None, "secondary_settled": settled_s and den > 0, "num": num, "den": den,
            "secondary_settles_on": max(settles) if settles else None}


def check_row(raw: Raw, req: dict, row: dict, seen_ids: set[str] | None = None) -> dict:
    """-> {"evidence": [...], "numbers": [...], "decision": [...], "warnings": [...]} lists of problems."""
    f = case_facts(raw, req)
    out = {"evidence": [], "numbers": [], "decision": [], "warnings": []}
    cells = {k: json.loads(row[k]) for k in row if k.endswith("_json")}
    cited = [e["source_id"] for e in cells["evidence_refs_json"]]
    cited += [c["source_id"] for c in cells["creative_recommendations_json"] if c.get("source_id")]
    cited += [c["comparison_id"] for c in cells["comparisons_json"] if c.get("comparison_id")]
    for sid in dict.fromkeys(cited):
        out["evidence"] += id_errors(raw, sid, req, f)
        if seen_ids is not None and sid not in seen_ids and not sid.startswith("dataset/"):
            out["warnings"].append(f"{sid}: cited but never returned to the planner by a tool or the case summary")
    # numbers
    for m in cells["decision_metrics_json"]:
        ad, sc = m["ad_variant_id"], m["scope"]["scope_id"]
        p, s = m.get("primary") or {}, m.get("secondary") or {}
        x = pair_numbers(raw, req, f, ad, sc)
        if p.get("name") == "cost_per_outcome" and p.get("status") == "confirmed":
            if x["cpo"] is None or abs(x["cpo"] - float(p["value"])) > TOL:
                out["numbers"].append(f"{ad}@{sc}: primary {p['value']} != recomputed {x['cpo']} "
                                      f"(spend {x['spend']:g} / outcomes {x['outcomes']})")
            elif not x["outcomes_settled"]:
                out["numbers"].append(f"{ad}@{sc}: primary marked confirmed but an outcome report settles after as_of")
        if s.get("status") == "confirmed" and s.get("value") is not None:
            if x["rate"] is None or abs(x["rate"] - float(s["value"])) > 0.051:
                out["numbers"].append(f"{ad}@{sc}: secondary {s['value']} != recomputed {x['rate']} "
                                      f"({x['num']}/{x['den']})")
            elif s.get("meets_limit") is not None and s["meets_limit"] != _ops(req["secondary_operator"], x["rate"],
                                                                             req["secondary_limit_pct"]):
                out["numbers"].append(f"{ad}@{sc}: meets_limit {s['meets_limit']} contradicts {x['rate']:.2f}% "
                                      f"{req['secondary_operator']} {req['secondary_limit_pct']:g}%")
    # decision
    allocs = [(a["ad_variant_id"], a["scope"]["scope_id"], float(a["allocation_usd"]))
              for a in cells["allocations_json"]]
    total = sum(x for *_, x in allocs)
    if abs(total + float(row["unallocated_budget_usd"]) - req["budget_usd"]) > TOL:
        out["decision"].append(f"allocated {total:g} + unallocated {row['unallocated_budget_usd']} != budget "
                               f"{req['budget_usd']:g}")
    per_scope = defaultdict(float)
    for ad, sc, x in allocs:
        if x <= 0:
            continue
        s = f["scopes"].get(sc)
        if s is None:
            out["decision"].append(f"{ad}@{sc}: scope not in this case")
            continue
        if not s["eligible"]:
            out["decision"].append(f"{ad}@{sc}: funds an ineligible scope")
        if ad not in f["ads"] or f["ads"][ad]["ad_source"] != "campaign":
            out["decision"].append(f"{ad}@{sc}: not one of the client's ads")
        per_scope[sc] += x
        lim = f["active"].get((sc, ad))
        if lim and lim["max_spend_usd"] is not None and x > lim["max_spend_usd"] + TOL:
            out["decision"].append(f"{ad}@{sc}: {x:g} over ad limit {lim['max_spend_usd']:g} ({lim['limit_id']})")
        n = pair_numbers(raw, req, f, ad, sc)
        if n["rate"] is None or not n["secondary_settled"]:
            out["decision"].append(f"{ad}@{sc}: funded without a settled secondary by as_of")
        elif not _ops(req["secondary_operator"], n["rate"], req["secondary_limit_pct"]):
            out["decision"].append(f"{ad}@{sc}: funded but secondary {n['rate']:.2f}% fails "
                                   f"{req['secondary_operator']} {req['secondary_limit_pct']:g}%")
    for sc, x in per_scope.items():
        cap = f["scopes"][sc]["max_spend_usd"]
        if cap is not None and x > cap + TOL:
            out["decision"].append(f"{sc}: {x:g} over scope max spend {cap:g}")
    return out
