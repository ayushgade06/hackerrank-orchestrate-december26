"""Compare ledger decision metrics with sample_output.csv on the ad x scope pairs present in both.

Run from the repo root: .venv/Scripts/python code/scripts/check_ledger_vs_samples.py
Exit code 1 if any compared field mismatches.
"""
import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from campaign_agent.data import Repository, dataset_dir, load_requests
from campaign_agent.ledger import decision_metrics, scope_performance

FIELDS = {
    "primary value": lambda m: m["primary"]["value"],
    "primary status": lambda m: m["primary"]["status"],
    "secondary value": lambda m: m["secondary"]["value"],
    "secondary status": lambda m: m["secondary"]["status"],
    "meets_limit": lambda m: m["secondary"]["meets_limit"],
}


def same(a, b) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool) and not isinstance(b, bool):
        return abs(a - b) < 0.005
    return a == b


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    d = dataset_dir()
    reqs = {r.case_id: r for r in load_requests(d / "sample_marketing_requests.csv")}
    with open(d / "sample_output.csv", encoding="utf-8", newline="") as f:
        expected = {r["case_id"]: json.loads(r["decision_metrics_json"]) for r in csv.DictReader(f)}
    repo = Repository()
    tally = {k: [0, 0] for k in FIELDS}
    mismatches, only_ours, only_theirs = [], [], []
    for cid, req in reqs.items():
        ours = {(m["ad_variant_id"], m["scope"]["scope_id"]): m
                for m in decision_metrics(scope_performance(repo.case_inputs(req)))}
        theirs = {(m["ad_variant_id"], m["scope"]["scope_id"]): m for m in expected[cid]}
        only_ours += [(cid, *k) for k in ours.keys() - theirs.keys()]
        only_theirs += [(cid, *k) for k in theirs.keys() - ours.keys()]
        for key in sorted(ours.keys() & theirs.keys()):
            for name, get in FIELDS.items():
                a, b = get(ours[key]), get(theirs[key])
                tally[name][1] += 1
                if same(a, b):
                    tally[name][0] += 1
                else:
                    mismatches.append((cid, *key, name, a, b))
    repo.close()

    pairs = tally["primary value"][1]
    print(f"cases: {len(reqs)}  pairs compared: {pairs}  only in ours: {len(only_ours)}  only in sample: {len(only_theirs)}\n")
    print("| Field | Matches | Compared | Rate |\n| --- | ---: | ---: | ---: |")
    for name, (ok, n) in tally.items():
        print(f"| {name} | {ok} | {n} | {100 * ok / n:.1f}% |")
    if only_ours or only_theirs:
        print("\npair-set differences:", only_ours[:20], only_theirs[:20])
    print(f"\nmismatches: {len(mismatches)}")
    for cid, ad, sc, name, a, b in mismatches:
        print(f"  {cid} {ad} {sc} {name}: ours={a!r} sample={b!r}")
    return 1 if (mismatches or only_ours or only_theirs) else 0


if __name__ == "__main__":
    sys.exit(main())
