"""Usage report from usage ledgers (code/runs/usage-*.jsonl) -> markdown.

    python code/scripts/usage_report.py --ledger code/runs/usage-A.jsonl code/runs/usage-B.jsonl --requests 500 \
        --judge-ledger code/runs/usage-J.jsonl --build-ledger code/runs/usage-V.jsonl \
        --out code/evaluation/usage_report.md

--ledger is the run that produced output.csv; its per-request averages divide by --requests, not by calls.
--judge-ledger (the evaluator's Sonnet judge) and --build-ledger (one-time creative / comparison cache builds the run
read) get their own sections and are never mixed into the run's totals.
Real API calls and local response-cache hits are counted apart: a cache hit replays a stored answer, costs $0, and
its token counts are the original call's, so they are never added to billed totals. "Input" is uncached input; prompt-
cache reads and writes are separate columns. Costs are ESTIMATES at the list prices in campaign_agent/llm.py.
"""
import argparse
import json
from collections import defaultdict
from pathlib import Path

K = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")


def load(paths: list[Path]) -> list[dict]:
    return [json.loads(x) for p in paths for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


def sums(rows: list[dict]) -> dict:
    real = [u for u in rows if not u["cache_hit"]]
    s = {k: sum(u[k] or 0 for u in real) for k in K}
    s["total_tokens"] = sum(s[k] for k in K)
    return {**s, "calls": len(real), "hits": len(rows) - len(real), "cost": sum(u["cost_usd_est"] or 0 for u in real)}


def table(rows: list[dict], group) -> list[str]:
    g = defaultdict(list)
    for u in rows:
        g[group(u)].append(u)
    out = ["| Group | Real calls | Cache hits | Input | Output | Cache read | Cache write | Total tokens | Est. cost |",
           "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for name in [*sorted(g), "**Total**"]:
        s = sums(rows if name == "**Total**" else g[name])
        out.append(f"| {name} | {s['calls']:,} | {s['hits']:,} | {s['input_tokens']:,} | {s['output_tokens']:,} "
                   f"| {s['cache_read_tokens']:,} | {s['cache_write_tokens']:,} | {s['total_tokens']:,} | ${s['cost']:.4f} |")
    return out


def section(title: str, paths: list[Path], rows: list[dict], n: int | None, note: str = "") -> list[str]:
    """Totals, then per-model and per-role tables. n = requests to average over (None: no per-request rows)."""
    s = sums(rows)
    out = [f"## {title}", "", note, "", "Ledgers: " + ", ".join(f"`{p.name}`" for p in paths) + ".", "",
           "| Measure | Value |", "| --- | --- |",
           f"| Providers | {', '.join(sorted({u['provider'] for u in rows}))} |",
           f"| Models | {', '.join(sorted({u['model'] for u in rows}))} |",
           f"| Model calls (real API calls) | {s['calls']:,} |",
           f"| Input tokens (uncached) | {s['input_tokens']:,} |",
           f"| Output tokens | {s['output_tokens']:,} |",
           f"| Prompt-cache read / write tokens | {s['cache_read_tokens']:,} / {s['cache_write_tokens']:,} |",
           f"| Total tokens (input + output + cache read + cache write) | {s['total_tokens']:,} |"]
    if n:
        out += [f"| Requests | {n:,} |",
                f"| Average tokens per request (total / {n}) | {s['total_tokens'] / n:,.0f} |",
                f"| Average input-side tokens per request (input + cache read + write) "
                f"| {(s['total_tokens'] - s['output_tokens']) / n:,.0f} |",
                f"| Average output tokens per request | {s['output_tokens'] / n:,.0f} |"]
    out.append(f"| Estimated total cost | ${s['cost']:.4f} |")
    if n:
        out.append(f"| Estimated cost per request (total / {n}) | ${s['cost'] / n:.5f} |")
    out += [f"| Local response-cache hits (not billed, not in the totals) | {s['hits']:,} |", "",
            f"### {title}: per model", "", *table(rows, lambda u: f"{u['provider']} / {u['model']}"), "",
            f"### {title}: per role", "", *table(rows, lambda u: f"{u['role']} ({u['model']})"), ""]
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ledger", type=Path, nargs="+", required=True, help="the run that produced output.csv")
    ap.add_argument("--requests", type=int, required=True, help="scored requests the run produced")
    ap.add_argument("--judge-ledger", type=Path, nargs="*", default=[], help="evaluator judge calls (own section)")
    ap.add_argument("--build-ledger", type=Path, nargs="*", default=[], help="one-time cache builds (own section)")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--title", default="Full run that generated output.csv")
    ap.add_argument("--note", default="")
    a = ap.parse_args()
    run = load(a.ledger)
    s = sums(run)
    L = [f"# Usage report: {a.title}", "",
         f"Scored requests: {a.requests}. Costs are estimates at the list prices in `code/campaign_agent/llm.py`. "
         "Per-request averages divide by the requests, not by the calls.", "",
         *section("Planning run (parser + planner): the run that produced output.csv", a.ledger, run, a.requests, a.note)]
    grand = [("Planning run", s)]
    if a.build_ledger:
        b = load(a.build_ledger)
        L += section("One-time cache builds read by the run (vision observations, comparison designs)", a.build_ledger,
                     b, None, "Built once per media file or comparison and cached; the planning run reads only the "
                     "cache. A cold checkout rebuilds them automatically (main.py calls the build scripts).")
        grand.append(("Cache builds", sums(b)))
    if a.judge_ledger:
        j = load(a.judge_ledger)
        L += section("Evaluator: LLM judge (separate from the run)", a.judge_ledger, j, a.requests,
                     "The Sonnet judge in `evaluation/main.py`. Unchanged plans replay the judge's cached answer, so the "
                     "listed ledgers together cover every judged plan in evaluation.md.")
        grand.append(("Evaluator judge", sums(j)))
    if len(grand) > 1:
        L += ["## Overall totals", "", "| Part | Real calls | Total tokens | Est. cost |", "| --- | ---: | ---: | ---: |"]
        L += [f"| {name} | {x['calls']:,} | {x['total_tokens']:,} | ${x['cost']:.4f} |" for name, x in grand]
        L += [f"| **All** | {sum(x['calls'] for _, x in grand):,} | {sum(x['total_tokens'] for _, x in grand):,} "
              f"| ${sum(x['cost'] for _, x in grand):.4f} |", ""]
    a.out.write_text("\n".join(L), encoding="utf-8", newline="\n")
    print(f"run: real={s['calls']} hits={s['hits']} cost=${s['cost']:.4f} per_request=${s['cost'] / a.requests:.5f} "
          f"-> {a.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
