"""Output contract check. Refuses (returns errors) when: the header differs, the row count differs from the
input, a case_id is missing or duplicated, a JSON cell is not an array of objects, allocations exceed the budget
or a hard cap (ineligible scope, scope max spend shared across ads, active ad limit), a block allocation is not
exactly its price, or unallocated != budget - sum. Caps are recomputed from the raw tables at as_of."""
import csv
import io
import json
from collections import defaultdict

from .data import Repository
from .models import RequestColumns
from .output import HEADER

JSON_COLS = [c for c in HEADER if c.endswith("_json")]
TOL = 0.01


def check(text: str, requests: list[RequestColumns], repo: Repository,
          blocks: dict[str, dict[tuple[str, str], float]] | None = None) -> list[str]:
    errs: list[str] = []
    if "\r" in text:
        errs.append("line endings must be LF")
    rdr = csv.DictReader(io.StringIO(text))
    if rdr.fieldnames != HEADER:
        return errs + [f"header {rdr.fieldnames} != {HEADER}"]
    rows = list(rdr)
    want = [r.case_id for r in requests]
    if len(rows) != len(want):
        errs.append(f"{len(rows)} rows for {len(want)} input requests")
    seen = defaultdict(int)
    for r in rows:
        seen[r["case_id"]] += 1
    errs += [f"{c}: duplicated ({n} rows)" for c, n in seen.items() if n > 1]
    errs += [f"{c}: missing" for c in want if c not in seen]
    errs += [f"{c}: not in the input" for c in seen if c not in set(want)]
    reqs = {r.case_id: r for r in requests}
    for r in rows:
        cid = r["case_id"]
        cells = {}
        for col in JSON_COLS:
            try:
                v = json.loads(r[col])
            except (json.JSONDecodeError, TypeError):
                errs.append(f"{cid}: {col} is not JSON")
                continue
            if not isinstance(v, list) or not all(isinstance(x, dict) for x in v):
                errs.append(f"{cid}: {col} is not an array of objects")
                continue
            cells[col] = v
        if cid not in reqs or "allocations_json" not in cells:
            continue
        errs += _money(cid, cells["allocations_json"], r["unallocated_budget_usd"], reqs[cid], repo,
                       (blocks or {}).get(cid, {}))
    return errs


def _money(cid, allocs, unalloc_cell, req: RequestColumns, repo: Repository, blocks) -> list[str]:
    errs = []
    try:
        amounts = [(a["ad_variant_id"], a["scope"]["scope_id"], float(a["allocation_usd"])) for a in allocs]
    except (KeyError, TypeError, ValueError):
        return [f"{cid}: allocation missing ad_variant_id / scope.scope_id / allocation_usd"]
    total = sum(x for _, _, x in amounts)
    if total > req.budget_usd + TOL:
        errs.append(f"{cid}: allocations {total:g} exceed budget {req.budget_usd:g}")
    try:
        un = float(unalloc_cell)
        if abs(un - (req.budget_usd - total)) > TOL:
            errs.append(f"{cid}: unallocated {un:g} != budget {req.budget_usd:g} - allocated {total:g}")
    except ValueError:
        errs.append(f"{cid}: unallocated_budget_usd {unalloc_cell!r} is not a number")
    scopes = {s.scope_id: s for s in repo.scopes(cid, req.as_of)}
    limits = repo.active_ad_limits(list(scopes), req.as_of)
    per_scope = defaultdict(float)
    for ad, sc, x in amounts:
        if x < 0:
            errs.append(f"{cid}: {ad}@{sc} negative allocation")
        if sc not in scopes:
            errs.append(f"{cid}: {sc} is not a scope of this case")
            continue
        per_scope[sc] += x
        if x > 0 and not scopes[sc].eligible:
            errs.append(f"{cid}: {ad}@{sc} funds an ineligible scope")
        lim = limits.get((sc, ad))
        if lim and lim.max_spend_usd is not None and x > lim.max_spend_usd + TOL:
            errs.append(f"{cid}: {ad}@{sc} {x:g} exceeds ad limit {lim.max_spend_usd:g} ({lim.limit_id})")
        if (sc, ad) in blocks and abs(x - blocks[(sc, ad)]) > TOL:
            errs.append(f"{cid}: {ad}@{sc} {x:g} is not its indivisible block price {blocks[(sc, ad)]:g}")
    for sc, x in per_scope.items():
        cap = scopes[sc].max_spend_usd
        if cap is not None and x > cap + TOL:
            errs.append(f"{cid}: {sc} total {x:g} exceeds scope max spend {cap:g}")
    return errs
