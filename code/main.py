"""Campaign allocation agent: one plan per request -> output.csv.

    python code/main.py --input dataset/marketing_requests.csv --output output.csv
    python code/main.py --input dataset/sample_marketing_requests.csv --output code/runs/samples.csv --cases case_01
    python code/main.py --validate output.csv [--input dataset/marketing_requests.csv]

Defaults reproduce the submission. Each finished case is checkpointed to code/.cache/plans/<case_id>.json and
reused on the next run (--no-resume to recompute). The file is written only if the contract check passes.
"""
import argparse
import json
import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.stdout.reconfigure(encoding="utf-8")

from campaign_agent import comparisons, contract, creative, output
from campaign_agent.agent import include_comparisons, run_case
from campaign_agent.data import REPO_ROOT, Repository, dataset_dir, load_requests
from campaign_agent.llm import LLM

PLAN_DIR = REPO_ROOT / "code" / ".cache" / "plans"


def checkpoint(cid: str) -> Path:
    """Per planner model, so an A/B run never resumes the other model's plans."""
    return PLAN_DIR / os.environ.get("PLANNER_MODEL", "default") / f"{cid}.json"


def load_blocks(cids) -> dict:
    out = {}
    for c in cids:
        if checkpoint(c).exists():
            ck = json.loads(checkpoint(c).read_text(encoding="utf-8"))
            out[c] = {(s, a): p for s, a, p in ck.get("block_prices", [])}
    return out


def ensure_caches() -> None:
    """Build the creative-observation and comparison-design caches if any entry is missing (each script skips what
    is cached, so this is a no-op on a warm checkout)."""
    repo = Repository()
    media = [p for p in repo.client_media(date.max) if (dataset_dir() / p).is_file() and creative.cached(p) is None]
    comps = [c for c in comparisons.all_comparison_ids(repo) if comparisons.cached(c) is None]
    repo.close()
    for missing, script in ((media, "run_creative.py"), (comps, "run_comparisons.py")):
        if missing:
            print(f"building cache: {len(missing)} missing -> scripts/{script}", flush=True)
            subprocess.run([sys.executable, str(Path(__file__).parent / "scripts" / script)], check=True)


def validate(path: Path, input_path: Path) -> int:
    reqs = load_requests(input_path)
    text = path.read_bytes().decode("utf-8")
    errs = contract.check(text, reqs, Repository(), load_blocks(r.case_id for r in reqs))
    for e in errs:
        print("CONTRACT:", e)
    print(f"{path}: {'REFUSED, ' + str(len(errs)) + ' problem(s)' if errs else 'OK'} ({len(reqs)} requests)")
    return 1 if errs else 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", type=Path, default=dataset_dir() / "marketing_requests.csv")
    ap.add_argument("--output", type=Path, default=REPO_ROOT / "output.csv")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--cases", nargs="+")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--no-resume", action="store_true")
    ap.add_argument("--validate", type=Path, help="check an existing output file against --input and exit")
    ap.add_argument("--planner-model", help="override PLANNER_MODEL from code/.env (for A/B runs)")
    a = ap.parse_args()
    from dotenv import load_dotenv
    load_dotenv(REPO_ROOT / "code" / ".env")
    if a.planner_model:
        os.environ["PLANNER_MODEL"] = a.planner_model
    if a.validate:
        return validate(a.validate, a.input)

    ensure_caches()
    reqs = load_requests(a.input)
    if a.cases:
        reqs = [r for r in reqs if r.case_id in set(a.cases)]
    if a.limit:
        reqs = reqs[:a.limit]
    llm, local, t0 = LLM(), threading.local(), time.monotonic()

    def one(row):
        ck = checkpoint(row.case_id)
        if not a.no_resume and ck.exists():
            return json.loads(ck.read_text(encoding="utf-8")), True
        if not hasattr(local, "repo"):
            local.repo = Repository()              # sqlite handles stay on their own thread
        t = run_case(llm, local.repo, row)
        ck.parent.mkdir(parents=True, exist_ok=True)
        rec = {"plan": t["plan"], "block_prices": t["block_prices"], "fallback_used": t["fallback_used"],
               "seen_ids": t["seen_ids"], "injection_flags": t["injection_flags"], "planner_model": t["planner_model"], "repairs": t["repairs"],
               "tool_call_count": t["tool_call_count"],
               "peak_prompt_tokens": t["peak_prompt_tokens"], "seconds": t["seconds"]}
        ck.write_text(json.dumps(rec, ensure_ascii=False, default=str), encoding="utf-8")
        return rec, False

    done, failed = {}, []
    with ThreadPoolExecutor(a.workers) as ex:
        futs = {ex.submit(one, r): r.case_id for r in reqs}
        for f in as_completed(futs):
            cid = futs[f]
            try:
                rec, hit = f.result()
                done[cid] = rec
                print(f"{len(done):4}/{len(reqs)} {cid} {'resumed' if hit else str(rec['seconds']) + 's'}"
                      f"{' FALLBACK' if rec['fallback_used'] else ''}", flush=True)
            except Exception as e:                       # noqa: BLE001 - reported, and the contract then refuses
                failed.append(cid)
                print(f"FAILED {cid}: {type(e).__name__}: {e}", flush=True)
    repo = Repository()
    rows = [output.row(include_comparisons(done[r.case_id]["plan"], repo, r)) for r in reqs if r.case_id in done]
    text = output.render(rows)
    errs = contract.check(text, reqs, Repository(), {c: {(s, ad): p for s, ad, p in r["block_prices"]}
                                                     for c, r in done.items()})
    for e in errs:
        print("CONTRACT:", e)
    usage = [json.loads(x) for x in llm.usage_path.read_text(encoding="utf-8").splitlines()] if llm.usage_path.exists() else []
    print(f"cases={len(done)} failed={len(failed)} fallbacks={sum(r['fallback_used'] for r in done.values())} "
          f"model_calls={len(usage)} cost_est=${sum(u['cost_usd_est'] or 0 for u in usage):.4f} "
          f"wall={time.monotonic() - t0:.0f}s usage={llm.usage_path}")
    if errs:
        print(f"REFUSED to write {a.output}: {len(errs)} contract problem(s)")
        return 1
    a.output.parent.mkdir(parents=True, exist_ok=True)
    a.output.write_bytes(text.encode("utf-8"))
    print(f"wrote {a.output} ({len(rows)} rows)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
