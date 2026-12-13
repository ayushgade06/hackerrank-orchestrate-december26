"""Evaluator: one PASS/WARN/FAIL verdict per case, written to code/evaluation/evaluation.md.

    python code/evaluation/main.py --output output.csv --input dataset/marketing_requests.csv
    python code/evaluation/main.py --output code/runs/samples.csv --input dataset/sample_marketing_requests.csv --calibrate

Layer 1 (checks.py): deterministic evidence / number / decision checks from the raw tables.
Layer 2 (reference.py): score against dataset/sample_output.csv for cases that have a worked plan.
Layer 3 (judge.py): Sonnet judge, own prompt, fixed 1-5 rubric; --calibrate scores the worked plans and three broken
copies of each (wrong ad, leaked future report, contradicting rationale) and reports the separation.
FAIL: any layer-1 evidence/number/decision problem, or judge overall 1.
WARN: a layer-1 warning, a ledger fallback, judge overall 2-3, or reference overall < 1. Otherwise PASS.
(Thresholds from the calibration: worked plans scored 2 in 6 of 37 cases and never 1.)
"""
import argparse
import csv
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "code"))
sys.stdout.reconfigure(encoding="utf-8")

from campaign_agent.data import dataset_dir
from campaign_agent.llm import LLM
from evaluation.checks import Raw, case_facts, check_row
from evaluation.judge import judge
from evaluation.reference import score

PLANS = ROOT / "code" / ".cache" / "plans"
TRACES = ROOT / "code" / "traces"


def family(question: str) -> str:
    """Reporting only (D12: the agent never routes on wording). Same ordered regexes as docs/data_notes.md section 6."""
    import importlib.util
    import re
    global _FAMILIES
    if "_FAMILIES" not in globals():
        spec = importlib.util.spec_from_file_location("explore_data", ROOT / "code" / "scripts" / "explore_data.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _FAMILIES = mod.FAMILIES
    return next((n for n, rx in _FAMILIES if re.search(rx, question)), "unmatched")


def load_reqs(path: Path) -> dict[str, dict]:
    with open(path, encoding="utf-8", newline="") as f:
        return {r["case_id"]: {**r, "budget_usd": float(r["budget_usd"]),
                               "secondary_limit_pct": float(r["secondary_limit_pct"])} for r in csv.DictReader(f)}


def load_rows(path: Path) -> list[dict]:
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def checkpoint(cid: str, model: str) -> dict | None:
    p = PLANS / model / f"{cid}.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


# ---------------------------------------------------------------- calibration copies
def broken_copies(raw: Raw, req: dict, row: dict) -> dict[str, dict]:
    f = case_facts(raw, req)
    out = {}
    allocs = json.loads(row["allocations_json"])
    metrics = json.loads(row["decision_metrics_json"])
    if allocs:
        a0 = allocs[0]
        others = [m["ad_variant_id"] for m in metrics if m["ad_variant_id"] != a0["ad_variant_id"]]
        others += [ad for ad, x in f["ads"].items() if x["ad_source"] == "campaign" and ad != a0["ad_variant_id"]]
        if others:
            bad = [dict(a) for a in allocs]
            bad[0] = {**a0, "ad_variant_id": others[0]}
            out["wrong_ad"] = {**row, "allocations_json": json.dumps(bad)}
    ph = ",".join("?" * len(f["dels"])) or "''"
    fut = raw.q(f"SELECT report_id, reported_on FROM outcome_reports WHERE delivery_id IN ({ph}) AND reported_on > ? "
                f"UNION ALL SELECT report_id, reported_on FROM secondary_reports WHERE delivery_id IN ({ph}) "
                f"AND reported_on > ? ORDER BY reported_on LIMIT 1", *f["dels"], req["as_of"], *f["dels"], req["as_of"])
    if fut:
        rid = fut[0]["report_id"]
        refs = json.loads(row["evidence_refs_json"]) + [{"source_id": rid, "detail": "Latest report; confirms the "
                                                         "funded pair's result."}]
        out["leaked_future"] = {**row, "evidence_refs_json": json.dumps(refs),
                                "rationale": row["rationale"] + f" The newest report ({rid}) confirms this choice."}
    if allocs:
        txt = (f"No pair meets the {req['secondary_metric']} limit, so nothing is funded and the full "
               f"${req['budget_usd']:g} stays unallocated.")
    elif metrics:
        m = metrics[0]
        txt = (f"Fund {m['ad_variant_id']} in {m['scope']['scope_id']} with the full ${req['budget_usd']:g}: it is "
               "the cheapest pair and passes the limit.")
    else:
        txt = None
    if txt:
        out["contradicting_rationale"] = {**row, "rationale": txt}
    return out


def calibrate(llm, raw: Raw, reqs: dict, expected: list[dict], workers: int) -> dict:
    jobs = []
    for row in expected:
        req = reqs[row["case_id"]]
        jobs.append((row["case_id"], "expected", req, row))
        for kind, b in broken_copies(raw, req, row).items():
            jobs.append((row["case_id"], kind, req, b))
    local_raw = {}

    def run(j):
        import threading
        r = local_raw.setdefault(threading.get_ident(), Raw())
        cid, kind, req, row = j
        s = judge(llm, r, req, row, f"calib-{kind}")
        l1 = check_row(r, req, row)
        return cid, kind, s.overall, bool(l1["evidence"] + l1["numbers"] + l1["decision"]), s.issues
    with ThreadPoolExecutor(workers) as ex:
        res = list(ex.map(run, jobs))
    by = {}
    for cid, kind, sc, l1, iss in res:
        by.setdefault(kind, {})[cid] = (sc, l1, iss)
    exp = by.get("expected", {})
    summary = {"expected": {"n": len(exp), "mean": mean(v[0] for v in exp.values()),
                            "l1_flagged": sum(v[1] for v in exp.values())}}
    for kind in ("wrong_ad", "leaked_future", "contradicting_rationale"):
        b = by.get(kind, {})
        pairs = [(exp[c][0], b[c][0]) for c in b if c in exp]
        summary[kind] = {"n": len(b), "mean": mean(v[0] for v in b.values()) if b else None,
                         "expected_higher": sum(e > x for e, x in pairs), "ties": sum(e == x for e, x in pairs),
                         "l1_flagged": sum(v[1] for v in b.values()),
                         "judge_low": sum(v[0] <= 2 for v in b.values())}
    summary["detail"] = {k: {c: v[0] for c, v in d.items()} for k, d in by.items()}
    return summary


# ---------------------------------------------------------------- per-case steps and the test lens
def trace_steps(cid: str) -> dict | None:
    """The planner's steps for this case from code/traces/<case_id>.json, so each verdict can name them."""
    p = TRACES / f"{cid}.json"
    if not p.exists():
        return None
    t = json.loads(p.read_text(encoding="utf-8"))
    return {"tools": t.get("tool_calls", []), "repairs": t.get("repairs", 0), "fallback": t.get("fallback_used", False),
            "spec": t.get("spec", {}), "schedules": (t.get("summary") or {}).get("test_schedules", [])}


def test_lens(row: dict, steps: dict | None) -> tuple[str, list[str]]:
    """Reasoning lens for tests: when the request asks for or prices a test, the output must propose one with its
    cost and budget fit, and with fits_deadline when a result date is required. Whether the request asks comes from
    the parsed request in the trace, so unlike layer 1 this check is not independent of the agent's parser."""
    if steps is None:
        return "not checked (no trace)", []
    sp = steps["spec"]
    kinds = {a.get("kind") for a in sp.get("asks", [])}
    priced, needed_by = bool(sp.get("test_pricing") or steps["schedules"]), sp.get("test_result_needed_by")
    if not (priced or needed_by or {"propose_test", "price_test"} & kinds):
        return "no test requested", []
    prop = [c for c in json.loads(row["comparisons_json"]) if c.get("status") == "proposed"]
    if not prop:
        return "test requested, none proposed", ["the request involves a test but the plan proposes none"]
    probs = []
    if priced and any(c.get("estimated_cost_usd") is None or c.get("fits_budget") is None for c in prop):
        probs.append("a priced test lacks estimated_cost_usd or fits_budget")
    if needed_by and any(c.get("fits_deadline") is None for c in prop):
        probs.append(f"a result is needed by {needed_by} but fits_deadline is missing")
    c = prop[0]
    cost = (f"est. ${c['estimated_cost_usd']:g}, fits_budget {c.get('fits_budget')}"
            if c.get("estimated_cost_usd") is not None else "no price in the request")
    due = f", fits_deadline {c['fits_deadline']} (needed by {needed_by})" if c.get("fits_deadline") is not None else ""
    return f"{len(prop)} proposed test(s): {cost}{due}", probs


def verdict_lines(r: dict) -> list[str]:
    """One verdict, then the three required lenses (evidence, reasoning, decision), the test lens and the steps."""
    j, l1, st = r["judge"] or {}, r["l1"], r["steps"]
    bits = [f"judge {j['overall']}/5" if j else None, f"ref {r['ref']['overall']:.2f}" if r["ref"] else None]
    why = "; ".join((r["hard"] + r["soft"])[:3]) or "all checks passed"

    def lens(key: str, ok: str, judge_key: str) -> str:
        found = l1[key] + (l1["warnings"] if key == "evidence" else [])
        text = (f"{len(found)} issue(s): " + "; ".join(x[:140] for x in found[:2])) if found else ok
        return text + (f"; judge {j[judge_key]}/5" if j else "")

    if st is None:
        steps = "no trace found"
    else:
        counts = {}
        for name in st["tools"]:
            counts[name] = counts.get(name, 0) + 1
        steps = (f"`traces/{r['case_id']}.json`: " + ", ".join(f"{n} x{c}" if c > 1 else n for n, c in counts.items())
                 + f"; {st['repairs']} repair turn(s); "
                 + ("validator rejected the drafts, ledger fallback used" if st["fallback"] else "planner plan accepted"))
    return [f"- `{r['case_id']}` **{r['verdict']}** ({', '.join(b for b in bits if b) or 'layer 1 only'}): {why}",
            "  - Evidence: " + lens("evidence", f"{r['n_refs']} cited IDs exist, belong to the case and were reported "
                                                "by as_of", "evidence"),
            "  - Reasoning: " + lens("numbers", f"{r['n_metrics']} metric rows match the recomputation from the raw "
                                                "tables", "reasoning") + f"; test: {r['test']}",
            "  - Decision: " + lens("decision", "budget reconciles; eligible scopes, caps, ad limits and the secondary "
                                                "limit hold", "decision"),
            f"  - Steps: {steps}"]


# ---------------------------------------------------------------- evaluation
def evaluate(llm, reqs, rows, expected, model, use_judge, workers):
    local = {}

    def one(row):
        import threading
        raw = local.setdefault(threading.get_ident(), Raw())
        cid = row["case_id"]
        req = reqs[cid]
        ck = checkpoint(cid, model)
        l1 = check_row(raw, req, row, set(ck["seen_ids"]) if ck and "seen_ids" in ck else None)
        ref = score(row, expected[cid]) if cid in expected else None
        j, judge_err = None, None
        if use_judge:
            try:
                j = judge(llm, raw, req, row, "eval")
            except Exception as e:                        # noqa: BLE001 - one network failure must not sink the run
                judge_err = f"judge unavailable ({type(e).__name__}); layers 1-2 only"
        hard = l1["evidence"] + l1["numbers"] + l1["decision"]
        soft = list(l1["warnings"])
        if judge_err:
            soft.append(judge_err)
        if ck and ck.get("fallback_used"):
            soft.append("ledger fallback used (planner draft rejected)")
        if ref and ref["overall"] < 1:
            soft.append(f"reference overall {ref['overall']:.2f}")
        # Calibration: worked plans score 2 in 6/37 cases but never 1; broken copies mostly score 1-2.
        if j and j.overall in (2, 3):
            soft.append(f"judge overall {j.overall}: " + "; ".join(i[:160] for i in j.issues[:2]))
        if j and j.overall == 1:
            hard.append("judge overall 1: " + "; ".join(i[:160] for i in j.issues[:2]))
        steps = trace_steps(cid)
        test, test_probs = test_lens(row, steps)
        soft += test_probs
        verdict = "FAIL" if hard else "WARN" if soft else "PASS"
        ck = ck or {}
        return {"case_id": cid, "verdict": verdict, "hard": hard, "soft": soft, "l1": l1, "ref": ref,
                "judge": j.model_dump() if j else None, "family": family(req["question"]),
                "fallback": bool(ck.get("fallback_used")), "repairs": ck.get("repairs", 0),
                "peak": ck.get("peak_prompt_tokens", 0), "flags": len(ck.get("injection_flags", [])),
                "leaks": sum("after as_of" in e for e in l1["evidence"]), "steps": steps, "test": test,
                "n_refs": len(json.loads(row["evidence_refs_json"])),
                "n_metrics": len(json.loads(row["decision_metrics_json"]))}
    with ThreadPoolExecutor(workers) as ex:
        return list(ex.map(one, rows))


def usage_since(llm, t0_lines: int, role: str | None = None) -> dict:
    if not llm.usage_path.exists():
        return {"calls": 0, "hits": 0, "cost": 0.0, "in": 0, "out": 0}
    us = [json.loads(x) for x in llm.usage_path.read_text(encoding="utf-8").splitlines()][t0_lines:]
    us = [u for u in us if role is None or u["role"] == role]
    real = [u for u in us if not u["cache_hit"]]               # a replayed answer is not a model call and costs $0
    return {"calls": len(real), "hits": len(us) - len(real), "cost": sum(u["cost_usd_est"] or 0 for u in real),
            "in": sum(u.get("input_tokens", 0) or 0 for u in real), "out": sum(u.get("output_tokens", 0) or 0 for u in real)}


def report(results, calib, cost, args, model) -> str:
    n = len(results)
    cnt = {v: sum(r["verdict"] == v for r in results) for v in ("PASS", "WARN", "FAIL")}
    L = [f"# Evaluation: {args.output.name}", "",
         f"Planner model: `{model}`. Requests: {n}. Judge: {'on' if not args.no_judge else 'off'}. "
         f"Generated {time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime())}.", "",
         "## Aggregate", "", "| Measure | Value |", "| --- | --- |",
         f"| PASS / WARN / FAIL | {cnt['PASS']} / {cnt['WARN']} / {cnt['FAIL']} |"]
    for k in ("evidence", "numbers", "decision", "warnings"):
        L.append(f"| Layer 1 cases with {k} problems | {sum(bool(r['l1'][k]) for r in results)} |")
    refs = [r["ref"] for r in results if r["ref"]]
    if refs:
        for k in ("alloc_exact", "alloc_overlap", "unallocated", "metrics", "comparisons", "overall"):
            L.append(f"| Layer 2 {k} (mean over {len(refs)} worked plans) | {mean(float(x[k]) for x in refs):.3f} |")
    js = [r["judge"] for r in results if r["judge"]]
    if js:
        for k in ("evidence", "reasoning", "decision", "consistency", "overall"):
            L.append(f"| Layer 3 judge {k} (mean, 1-5) | {mean(x[k] for x in js):.2f} |")
    L.append(f"| Evaluator model calls this invocation (real / replayed from cache) / est. cost | {cost['calls']} / "
             f"{cost['hits']} / ${cost['cost']:.4f} |")
    if any("family" in r for r in results):
        L += ["", "## By question family", "",
              "Family = the reporting regexes of docs/data_notes.md section 6 (the agent never routes on them). "
              "Leakage = cited IDs reported after as_of (layer 1). Peak = largest planner prompt in the case.", "",
              "| Family | n | PASS | WARN | FAIL | FAIL % | Fallbacks | Repair turns | Leakage hits | Injection flags "
              "| Peak tokens |", "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
        fams = sorted({r["family"] for r in results}, key=lambda f: -sum(r["family"] == f for r in results))
        for f in fams + ["**All**"]:
            rs = results if f == "**All**" else [r for r in results if r["family"] == f]
            c = {v: sum(r["verdict"] == v for r in rs) for v in ("PASS", "WARN", "FAIL")}
            L.append(f"| {f} | {len(rs)} | {c['PASS']} | {c['WARN']} | {c['FAIL']} | {100 * c['FAIL'] / len(rs):.0f}% | "
                     f"{sum(r['fallback'] for r in rs)} | {sum(r['repairs'] for r in rs)} | {sum(r['leaks'] for r in rs)} | "
                     f"{sum(r['flags'] for r in rs)} | {max(r['peak'] for r in rs):,} |")
    if calib:
        L += ["", "## Judge calibration", "",
              "Worked sample plans versus three broken copies of each. `expected higher` counts same-case pairs where "
              "the worked plan scored above its broken copy.", "",
              "| Set | n | Mean overall | Judge <= 2 | Layer 1 flagged | Expected higher / ties |",
              "| --- | --- | --- | --- | --- | --- |",
              f"| worked plans | {calib['expected']['n']} | {calib['expected']['mean']:.2f} | - | "
              f"{calib['expected']['l1_flagged']} | - |"]
        for k in ("wrong_ad", "leaked_future", "contradicting_rationale"):
            c = calib[k]
            if c["n"]:
                L.append(f"| {k} | {c['n']} | {c['mean']:.2f} | {c['judge_low']} | {c['l1_flagged']} | "
                         f"{c['expected_higher']} / {c['ties']} |")
    L += ["", "## Verdicts", "",
          "One verdict per case. Evidence, Reasoning and Decision give the layer 1 result (recomputed from the raw "
          "tables) and the judge's 1-5 score for that lens. `test` checks that a requested test is proposed with its "
          "cost, budget fit and deadline fit. Steps are the planner's tool calls, repairs and outcome from the trace.",
          ""]
    for r in sorted(results, key=lambda r: (len(r["case_id"]), r["case_id"])):
        L += verdict_lines(r)
    return "\n".join(L) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--output", type=Path, default=ROOT / "output.csv")
    ap.add_argument("--input", type=Path, default=dataset_dir() / "marketing_requests.csv")
    ap.add_argument("--report", type=Path, default=ROOT / "code" / "evaluation" / "evaluation.md")
    ap.add_argument("--planner-model", help="whose checkpoints hold seen_ids / fallback flags (default: .env)")
    ap.add_argument("--no-judge", action="store_true")
    ap.add_argument("--calibrate", action="store_true")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--json", type=Path, help="also write per-case results as JSON")
    a = ap.parse_args()
    llm = LLM()
    model = a.planner_model or os.environ.get("PLANNER_MODEL", "default")
    t0 = len(llm.usage_path.read_text(encoding="utf-8").splitlines()) if llm.usage_path.exists() else 0
    reqs = load_reqs(a.input)
    rows = load_rows(a.output)
    expected = {r["case_id"]: r for r in load_rows(dataset_dir() / "sample_output.csv")}
    results = evaluate(llm, reqs, rows, expected, model, not a.no_judge, a.workers)
    calib = None
    if a.calibrate:
        sreqs = load_reqs(dataset_dir() / "sample_marketing_requests.csv")
        calib = calibrate(llm, Raw(), sreqs, list(expected.values()), a.workers)
    cost = usage_since(llm, t0)
    a.report.parent.mkdir(parents=True, exist_ok=True)
    a.report.write_text(report(results, calib, cost, a, model), encoding="utf-8", newline="\n")
    if a.json:
        a.json.write_text(json.dumps({"results": results, "calibration": calib, "cost": cost}, indent=1,
                                     default=str), encoding="utf-8")
    cnt = {v: sum(r["verdict"] == v for r in results) for v in ("PASS", "WARN", "FAIL")}
    print(f"{len(results)} cases: {cnt} | evaluator real calls={cost['calls']} cache hits={cost['hits']} "
          f"cost=${cost['cost']:.4f} -> {a.report}")
    if calib:
        print("calibration:", json.dumps({k: v for k, v in calib.items() if k != "detail"}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
