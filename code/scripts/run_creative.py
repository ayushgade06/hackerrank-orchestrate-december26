"""Observe every client media asset once (D48); cached in code/.cache/creative/<sha256>.json.

Run from the repo root:  .venv/Scripts/python code/scripts/run_creative.py [--only PATH ...] [--show PATH ...]
"""
import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.stdout.reconfigure(encoding="utf-8")

from campaign_agent import creative
from campaign_agent.data import Repository, dataset_dir
from campaign_agent.llm import LLM, LLMError


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="*", help="observe only these media paths")
    ap.add_argument("--show", nargs="*", default=[], help="print these observations in full")
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args()

    repo = Repository()
    media = repo.client_media(date.max)
    if a.only:
        media = {p: ads for p, ads in media.items() if p in a.only}
    # byte-identical files share one observation: one call, with every ad that uses any copy of the file
    groups: dict[str, list[str]] = {}
    for p in media:
        groups.setdefault(creative.sha256(dataset_dir() / p), []).append(p)
    dupes = {g[0]: g[1:] for g in groups.values() if len(g) > 1}
    media = {g[0]: [ad for q in g for ad in media[q]] for g in groups.values()}
    # sqlite stays on this thread: boundaries are fetched up front through a repo shim
    bounds = {p: repo.segment_boundaries_ms([x.ad_id for x in ads], date.max) for p, ads in media.items()}

    class Bounds:
        def __init__(self, p): self.p = p
        def segment_boundaries_ms(self, ad_ids, as_of): return bounds[self.p]

    llm = LLM()

    def one(item):
        p, ads = item
        try:
            rec, hit = creative.observe(llm, Bounds(p), p, ads)
            return p, rec, hit, None
        except (LLMError, RuntimeError) as e:
            return p, None, False, f"{type(e).__name__}: {e}"

    with ThreadPoolExecutor(a.workers) as ex:
        results = list(ex.map(one, media.items()))

    for p, rec, hit, err in results:
        if err:
            print(f"ERROR {p}: {err}")
            continue
        o = rec.observation
        print(f"{rec.kind:5} {'cached' if hit else 'new   '} frames={len(rec.frames):2} text={len(o.on_screen_text):2} "
              f"risks={len(o.placement_risks)} flags={len(rec.flags)} gerr={len(rec.grounding_errors)} {p}")
        for f in rec.flags + rec.grounding_errors:
            print(f"    {f}")
    for p in a.show:
        rec = next((r for q, r, *_ in results if q == p and r), None) or creative.cached(p)
        print(f"\n=== {p}\n" + json.dumps(rec.model_dump(mode="json", exclude={"sha256"}), indent=1, ensure_ascii=False))

    usage = [json.loads(line) for line in llm.usage_path.read_text(encoding="utf-8").splitlines()] if llm.usage_path.exists() else []
    for p, same in dupes.items():
        print(f"same bytes as {p}: {', '.join(same)}")
    print(f"\nfiles={len(results) + sum(map(len, dupes.values()))} unique_assets={len(results)} images={sum(r.kind == 'image' for _, r, *_ in results if r)} "
          f"videos={sum(r.kind == 'video' for _, r, *_ in results if r)} errors={sum(1 for *_, e in results if e)} "
          f"cache_hits={sum(h for _, _, h, _ in results)} calls={len(usage)} "
          f"in={sum(u['input_tokens'] for u in usage)} out={sum(u['output_tokens'] for u in usage)} "
          f"cache_read={sum(u['cache_read_tokens'] for u in usage)} cache_write={sum(u['cache_write_tokens'] for u in usage)} "
          f"cost_est=${sum(u['cost_usd_est'] or 0 for u in usage):.4f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
