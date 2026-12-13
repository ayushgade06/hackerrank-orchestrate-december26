"""Read every comparison design once (D52); cached in code/.cache/comparisons/<comparison_id>.json.

Run from the repo root:  .venv/Scripts/python code/scripts/run_comparisons.py
"""
import json
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.stdout.reconfigure(encoding="utf-8")

from campaign_agent import comparisons
from campaign_agent.data import Repository
from campaign_agent.llm import LLM

repo, llm = Repository(), LLM()
ids = comparisons.all_comparison_ids(repo)
rows = {c: repo.ab_tests(__import__("datetime").date.max, comparison_ids=[c]) for c in ids}   # sqlite on this thread
diffs = {c: comparisons.catalog_diff(repo, rows[c]) for c in ids}


class Pre:            # hands the pre-fetched rows to read_design without touching sqlite from worker threads
    def ab_tests(self, as_of, comparison_ids): return rows[comparison_ids[0]]


def one(c):
    return comparisons.read_design(llm, Pre(), c)


comparisons.catalog_diff = lambda _repo, r: diffs[r[0].comparison_id]
with ThreadPoolExecutor(4) as ex:
    out = list(ex.map(one, ids))
for rec, hit in out:
    flag = "ISOLATED" if rec.isolated else "not isolated"
    print(f"{rec.comparison_id:12} {flag:12} varied={rec.changed} held={rec.held_fixed} "
          f"{'gerr=' + str(rec.grounding_errors) if rec.grounding_errors else ''}")
print(Counter(r.isolated for r, _ in out), "grounding errors:", sum(bool(r.grounding_errors) for r, _ in out))
usage = [json.loads(x) for x in llm.usage_path.read_text(encoding="utf-8").splitlines()] if llm.usage_path.exists() else []
print(f"comparisons={len(out)} cache_hits={sum(h for _, h in out)} calls={len(usage)} "
      f"cost_est=${sum(u['cost_usd_est'] or 0 for u in usage):.4f}")
