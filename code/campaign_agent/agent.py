"""Planner agent (D51): parse -> tool loop (<= 12 calls) -> submit_plan -> validator -> <= 2 repair turns -> fallback.

The model judges (fund or not, priority, comparisons, creatives, rationale); code computes every dollar:
assemble() turns FundingChoices into allocations from ledger headroom, booking options and blocks; validate()
checks the draft against the ledger; fallback_draft() is the ledger-only plan, used only when repairs run out and
flagged in the trace. One trace JSON per case goes to code/traces/<case_id>.json.
"""
import itertools
import json
import math
import re
import time
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from . import comparisons, ledger
from .data import REPO_ROOT, Repository
from .llm import LLM, LLMRefusal, ToolSpec
from .models import (
    Allocation,
    FundingChoice,
    Plan,
    PlanDraft,
    RequestColumns,
    RequestSpec,
    ScopePerformance,
    ScopeRef,
)
from .parser import parse_request
from .tools import (
    TOOL_SPECS,
    ToolContext,
    _ids,
    _round,
    analyze_comparison,
    benchmark_check,
    run_tool,
)

PROMPT_PATH = Path(__file__).parent / "prompts" / "planner_system.md"
TRACE_DIR = REPO_ROOT / "code" / "traces"
MAX_TOOL_CALLS, MAX_REPAIRS, MAX_TURNS = 12, 2, 24
MAX_PROMPT_TOKENS = 100_000          # Haiku bills the whole request at 5x above this (D37)
MAX_TOOL_RESULT_CHARS = 12_000       # ponytail: hard cut with a note; narrow the tool args instead
HARD_BLOCKERS = {"ineligible", "scope_cap_zero", "ad_limit_zero", "primary_unavailable", "secondary_pending",
                 "secondary_fails", "secondary_unavailable", "net_value_not_positive"}


class PromptTooLarge(RuntimeError):
    """A planner request went over MAX_PROMPT_TOKENS. Fails the case loudly; never silently truncated."""


# ---------------------------------------------------------------- booking options (all-or-nothing)
@dataclass
class Option:
    option_id: str
    ad_id: str
    scope_id: str
    price_usd: float
    projected_outcomes: int | None
    contribution_per_outcome: float | None
    net_usd: float | None
    feasible: bool
    steps: list[str] = field(default_factory=list)
    legs: list[tuple[str, str, float]] = field(default_factory=list)   # (ad, scope, usd); empty = the one pair


def option_legs(o: "Option") -> list[tuple[str, str, float]]:
    return o.legs or [(o.ad_id, o.scope_id, o.price_usd)]


def _meets(op: str, v: float, lim: float) -> bool:
    return v <= lim + 1e-9 if op == "<=" else v >= lim - 1e-9


def question_options(spec: RequestSpec, perf: list[ScopePerformance]) -> list[Option] | None:
    """D56: options the question prices itself (fixed legs, prices and projected counts, never prorated), plus every
    combination of them that shares no ad x scope pair. A leg's market is matched to the one ledger pair of that ad
    whose scope fields contain it. Feasible = every leg resolved and eligible, each pair and scope within its cap,
    total within budget, and the combined projected secondary within the limit when every leg states it."""
    if not spec.booking_options:
        return None
    c = spec.columns

    def pair(leg):
        hits = [sp for sp in perf if sp.ad_id == leg.ad_id and leg.scope_hint.casefold() in
                " ".join(str(v) for v in sp.scope.values() if v).casefold()]
        return hits[0] if len(hits) == 1 else None
    base = [(o.option_id, [(leg, pair(leg)) for leg in o.legs]) for o in spec.booking_options[:6]]
    out = []
    for k in range(1, len(base) + 1):
        for combo in itertools.combinations(base, k):
            legs = [x for _, ls in combo for x in ls]
            keys = [(leg.ad_id, sp.scope_id if sp else leg.scope_hint) for leg, sp in legs]
            if len(set(keys)) < len(keys):
                continue                                   # overlapping options are alternatives, never stacked
            price = sum(leg.price_usd for leg, _ in legs)
            projs = [leg.projected_outcomes for leg, _ in legs]
            proj = sum(projs) if None not in projs else None
            steps, bad = [f"price = {' + '.join(f'{leg.price_usd:g}' for leg, _ in legs)} = {price:g} (question)"], []
            for leg, sp in legs:
                if sp is None:
                    bad.append(f"{leg.ad_id} in {leg.scope_hint!r}: no single matching ledger pair")
                elif not sp.eligible or sp.caps.binding == "closed":
                    bad.append(f"{leg.ad_id}@{sp.scope_id} is {sp.caps.binding}")
                elif leg.price_usd > sp.caps.headroom_usd + 1e-9:
                    bad.append(f"{leg.ad_id}@{sp.scope_id} price {leg.price_usd:g} > headroom {sp.caps.headroom_usd:g}")
            by_scope: dict[str, float] = {}
            for leg, sp in legs:
                if sp is not None:
                    by_scope[sp.scope_id] = by_scope.get(sp.scope_id, 0) + leg.price_usd
            for sid, usd in by_scope.items():
                cap = next(sp.caps.scope_cap_usd for sp in perf if sp.scope_id == sid)
                if cap is not None and usd > cap + 1e-9:
                    bad.append(f"{sid} gets {usd:g} > scope cap {cap:g}")
            if price > c.budget_usd + 1e-9:
                bad.append(f"price {price:g} > budget {c.budget_usd:g}")
            nums = [leg.projected_secondary_num for leg, _ in legs]
            dens = [leg.projected_secondary_den for leg, _ in legs]
            if None not in nums and None not in dens and sum(dens):
                rate = 100 * sum(nums) / sum(dens)
                steps.append(f"combined projected secondary = {sum(nums)} / {sum(dens)} = {rate:.2f}% "
                             f"({c.secondary_operator} {c.secondary_limit_pct:g})")
                if not _meets(c.secondary_operator, rate, c.secondary_limit_pct):
                    bad.append(f"combined projected secondary {rate:.2f}% misses the limit")
            net = None
            if c.objective == "net_value" and proj is not None and c.outcome_value_usd is not None:
                net = proj * (c.outcome_value_usd - (c.incentive_cost_usd or 0)) - price
                steps.append(f"net = {proj} x ({c.outcome_value_usd:g} - {c.incentive_cost_usd or 0:g}) - {price:g} = {net:.2f}")
            if proj is not None:
                steps.append(f"projected = {' + '.join(str(p) for p in projs)} = {proj} (question)")
            steps += [f"infeasible: {b}" for b in bad]
            first = next((sp for _, sp in legs if sp), None)
            out.append(Option("+".join(n for n, _ in combo), legs[0][0].ad_id, first.scope_id if first else "",
                              price, proj, None, net, not bad, steps,
                              [(leg.ad_id, sp.scope_id if sp else "", leg.price_usd) for leg, sp in legs]))
    return out


def option_mode(spec: RequestSpec, perf: list[ScopePerformance]) -> bool:
    return spec.booking_mode in ("at_most_one_full_budget", "fixed_options") or any(
        sp.caps.block_usd is not None for sp in perf if sp.eligible)


def booking_options(spec: RequestSpec, perf: list[ScopePerformance], won: dict) -> list[Option]:
    """One all-or-nothing option per eligible pair. price = signed block, else the active ad limit, else the budget;
    projected = floor(price x outcomes / spend); net = projected x (contribution - incentive) - price."""
    c = spec.columns
    out = []
    for sp in perf:
        if not sp.eligible:
            continue
        price = sp.caps.block_usd or sp.caps.ad_limit_usd or c.budget_usd
        steps = [f"price = {price:g} (" + ("signed block" if sp.caps.block_usd else "ad limit" if sp.caps.ad_limit_usd
                                           else "budget") + ")"]
        n, spend = sp.primary.qualifying_outcomes, sp.primary.spend_usd
        proj = None
        if n is not None and spend:                     # pooled count confirmed; primary value may be unavailable (D31)
            proj = math.floor(price * n / spend + 1e-9)
            steps.append(f"projected = floor({price:g} x {n} / {spend:g}) = {proj}")
        else:
            steps.append(f"projected unknown: outcome count {sp.primary.status}")
        contrib, src = ledger.contribution_per_outcome(spec, won, sp.ad_id, sp.scope_id)
        net = None
        if c.objective == "net_value" and proj is not None and contrib is not None:
            inc = c.incentive_cost_usd or 0.0
            net = proj * (contrib - inc) - price
            steps.append(f"net = {proj} x ({contrib:g} contribution [{src}] - {inc:g} incentive) - {price:g} = {net:.2f}")
        feasible = price <= c.budget_usd + 1e-9 and sp.caps.headroom_usd + 1e-9 >= price
        if not feasible:
            steps.append(f"infeasible: price {price:g} > room {min(c.budget_usd, sp.caps.headroom_usd):g}")
        out.append(Option(f"{sp.ad_id}@{sp.scope_id}", sp.ad_id, sp.scope_id, price, proj, contrib, net, feasible, steps))
    return out


# ---------------------------------------------------------------- validator, assembler, fallback
def _rank_key(objective: str, sp: ScopePerformance, opt: Option | None = None):
    if opt is not None:
        if objective == "net_value":
            return -(opt.net_usd if opt.net_usd is not None else -1e9)
        return -(opt.projected_outcomes or 0) if objective == "max_confirmed_outcomes" else \
            (opt.price_usd / opt.projected_outcomes if opt.projected_outcomes else 1e9)
    p = sp.primary
    if objective == "cost_per_outcome":
        return p.value if p.value is not None else 1e9
    if objective == "net_value":
        return -(sp.value_per_dollar if sp.value_per_dollar is not None else -1e9)
    return -(p.qualifying_outcomes / p.spend_usd) if p.qualifying_outcomes and p.spend_usd else 1e9


def pair_errors(spec: RequestSpec, sp: ScopePerformance, opt: Option | None) -> list[str]:
    """Why this pair may not be funded (empty = fundable)."""
    hard = set(sp.blockers) & HARD_BLOCKERS
    if opt is not None and spec.columns.objective == "net_value":
        hard -= {"primary_unavailable", "net_value_not_positive"}    # judged on the option's projected net instead
    errs = [f"blocker {b}" for b in sorted(hard)]
    if sp.secondary.status != "confirmed" and "secondary_pending" not in hard and "secondary_unavailable" not in hard:
        errs.append(f"secondary is {sp.secondary.status}, not confirmed")
    m = spec.min_confirmed_outcomes_unproven
    if m is not None and (sp.primary.qualifying_outcomes or 0) < m:
        errs.append(f"{sp.primary.qualifying_outcomes} confirmed outcomes < required minimum {m}")
    if opt is not None:
        if not opt.feasible:
            errs.append("option infeasible: " + opt.steps[-1])
        if spec.columns.objective == "net_value" and (opt.net_usd is None or opt.net_usd <= 0):
            errs.append(f"option net {opt.net_usd if opt.net_usd is None else round(opt.net_usd, 2)} is not > 0")
    return errs


def rationale_errors(text: str) -> list[str]:
    t = text.strip()
    n = len([x for x in re.split(r"(?<=[.!?])\s+", t) if x.strip()])
    errs = [] if 2 <= n <= 4 else [f"rationale has {n} sentences; write 2-4 plain sentences"]
    if not re.search(r"[A-Za-z0-9)%'\u2019][.!?]['\"\u2019\u201d)]?$", t):
        errs.append(f"rationale must end with a plain sentence, not {t[-6:]!r}")
    return errs


def names_limit(rule: str, lim: float) -> bool:
    """The rule states the secondary limit as a percentage: "10%", "10.0 %" or "10 percent" (not "110%")."""
    return re.search(rf"(?<![\d.]){re.escape(f'{lim:g}')}(?:\.0+)?\s?(?:%|percent)", rule) is not None


def code_rule(spec: RequestSpec) -> str:
    """Decision rule written by code from the request's own metric names and limit, used only when the model's rule
    was still missing or did not state the limit after every repair turn."""
    c = spec.columns
    event = c.success_event.replace("_", " ")
    primary = {"cost_per_outcome": f"cost per {event} falls", "net_value": f"net value from {event} rises",
               "max_confirmed_outcomes": f"confirmed {event} outcomes rise"}.get(c.objective, "the primary metric improves")
    bound = "at or below" if c.secondary_operator == "<=" else "at or above"
    return (f"Switch if {primary} and {c.secondary_metric.replace('_', ' ')} stays {bound} {c.secondary_limit_pct:g}% "
            "once both arms settle.")


def comparison_errors(draft: PlanDraft, spec: RequestSpec) -> list[str]:
    """Shape checks code can make on comparison text (D52)."""
    errs, lim = [], spec.columns.secondary_limit_pct
    for c in draft.comparisons:
        if c.status == "analyzed" and not (c.finding or "").strip():
            errs.append(f"analysed comparison {c.comparison_id}: write a finding with each arm's primary and secondary "
                        "result from get_ab_test, which arms met the limit, and which results are pending")
        if c.status == "proposed":
            if len({a.strip().casefold() for a in c.arms}) != 2:
                errs.append("proposed test: give exactly two distinct, short arm names (current vs the change)")
            if not names_limit(c.decision_rule or "", lim):
                errs.append(f"proposed test: decision_rule must name the primary condition and the secondary limit "
                            f"({spec.columns.secondary_operator} {lim:g}%), e.g. 'Switch if <primary> improves and "
                            f"<secondary> stays at or below {lim:g}%'")
    return errs


def money_errors(draft: PlanDraft, spec: RequestSpec, perf, options) -> list[str]:
    """A pair marked fund=true that the assembler leaves at $0 (shared scope cap or budget used by higher priorities)
    makes the rationale describe money that does not exist. Show the model the assembled dollars (one repair)."""
    if spec.booking_options:
        return []
    plan = assemble(draft, spec, perf, options, case_id="check")
    got = {(a.ad_variant_id, a.scope.scope_id): a.allocation_usd for a in plan.allocations}
    zero = [f"{f.ad_id}@{f.scope_id}" for f in draft.funding if f.fund and not got.get((f.ad_id, f.scope_id))]
    if not zero:
        return []
    amounts = ", ".join(f"{a}@{s}=${x}" for (a, s), x in got.items()) or "nothing"
    return [f"after caps and priority these fund=true pairs receive $0: {', '.join(zero)} (a shared scope cap or the "
            f"budget is used up by higher priorities). Code's allocation: {amounts}; unallocated "
            f"${plan.unallocated_budget_usd:g}. Mark those pairs fund=false with that reason, and make the rationale "
            "describe exactly these amounts."]


def fix_shape(draft: PlanDraft, spec: RequestSpec, ctx: ToolContext, row: RequestColumns) -> PlanDraft:
    """Code repairs text shape only (rationale length, a decision rule's limit, an empty analysed finding), so a plan
    whose money, eligibility and evidence passed is not thrown away over wording. The caller validates it again."""
    comps = []
    for c in draft.comparisons:
        if c.status == "proposed" and not names_limit(c.decision_rule or "", spec.columns.secondary_limit_pct):
            c = c.model_copy(update={"decision_rule": code_rule(spec)})
        elif c.status == "analyzed" and c.comparison_id and not (c.finding or "").strip():
            rows = ctx.repo.ab_tests(ctx.as_of, comparison_ids=[c.comparison_id])
            if rows and comparisons.cached(c.comparison_id) is not None:
                c = c.model_copy(update={"finding": code_finding(analyze_comparison(ctx, c.comparison_id, rows), row)})
        comps.append(c)
    r = draft.rationale
    return draft.model_copy(update={"rationale": trim_rationale(r) if rationale_errors(r) else r, "comparisons": comps})


def trim_rationale(text: str, n: int = 4) -> str:
    parts = [x for x in re.split(r"(?<=[.!?])\s+", text.strip().rstrip('"]}\' ')) if x.strip()]
    out = " ".join(parts[:n])
    return out if out.endswith((".", "!", "?")) else out + "."


def validate(draft: PlanDraft, spec: RequestSpec, perf: list[ScopePerformance], options: list[Option] | None,
             unseen: list[str], test_expected: bool = False, comparisons_available: bool = True) -> list[str]:
    pairs = {(sp.ad_id, sp.scope_id): sp for sp in perf}
    opts = {(o.ad_id, o.scope_id): o for o in options or []}
    errs = []
    keys = [(f.ad_id, f.scope_id) for f in draft.funding]
    if len(set(keys)) < len(keys):
        errs.append("list each ad x scope pair once in funding")
    if spec.booking_options:                              # D56: the choice is booking_option_id, not fund flags
        byid = {o.option_id: o for o in options or []}
        o = byid.get(draft.booking_option_id) if draft.booking_option_id else None
        if draft.booking_option_id and o is None:
            errs.append(f"booking_option_id {draft.booking_option_id!r} is not one of {sorted(byid)}")
        elif o is not None and not o.feasible:
            errs.append(f"booking option {o.option_id} is infeasible: " + "; ".join(x for x in o.steps if x.startswith("infeasible")))
        elif o is not None and spec.columns.objective == "net_value" and (o.net_usd or 0) <= 0:
            errs.append(f"booking option {o.option_id} has projected net {o.net_usd} <= 0")
        if draft.booking_option_id is None and any(f.fund for f in draft.funding):
            errs.append("this request books one of the listed booking options: set booking_option_id (fund flags are ignored)")
        if unseen:
            errs.append(f"cited IDs that no tool or the case summary returned: {unseen}")
        return errs + comparison_errors(draft, spec) + rationale_errors(draft.rationale)
    for f in draft.funding:
        sp = pairs.get((f.ad_id, f.scope_id))
        if sp is None:
            errs.append(f"funding {f.ad_id} x {f.scope_id}: not a pair in this case's ledger table")
        elif f.fund:
            errs += [f"funding {f.ad_id} x {f.scope_id}: {e}" for e in pair_errors(spec, sp, opts.get((f.ad_id, f.scope_id))
                                                                                   if options is not None else None)]
    funded = [f for f in draft.funding if f.fund]
    if options is not None and len(funded) > 1:
        errs.append(f"booking options are all-or-nothing alternatives: fund at most one, not {len(funded)}")
    if unseen:
        errs.append(f"cited IDs that no tool or the case summary returned: {unseen}")
    kinds = {a.kind for a in spec.asks}
    if ({"propose_test", "price_test"} & kinds or test_expected) and not any(c.status == "proposed"
                                                                            for c in draft.comparisons):
        errs.append("the request involves a test (asked for, or priced in the request or its notes): add a comparison "
                    "with status 'proposed' that answers whether it can run; code fills its cost and timing")
    errs += comparison_errors(draft, spec)
    if not errs:
        errs += money_errors(draft, spec, perf, options)
    errs += rationale_errors(draft.rationale)
    if "analyze_comparison" in kinds and comparisons_available and not any(c.status == "analyzed" and c.comparison_id for c in draft.comparisons):
        errs.append("the request asks for an analysed comparison: add one with status 'analyzed' and its comparison_id")
    return errs


def finish_comparisons(draft: PlanDraft, spec: RequestSpec, schedules: list, allocated: float, ctx=None) -> list:
    """Code owns the checkable fields (D52): an analysed comparison gets its real arm IDs and the design lists;
    a proposed one gets a null ID and, when the request or notes price a test, cost, availability and timing."""
    out = []
    sched = schedules[0] if schedules else None
    for c in draft.comparisons:
        c = c.model_copy()
        if c.status == "analyzed" and c.comparison_id and ctx is not None:
            rows = ctx.repo.ab_tests(ctx.as_of, comparison_ids=[c.comparison_id])
            d = comparisons.cached(c.comparison_id)
            if rows:
                c.arms = sorted({r.arm_id for r in rows})
            if d is not None:
                c.varied, c.held_fixed = d.changed, d.held_fixed
        elif c.status == "proposed":
            c.comparison_id = None
            t = ledger.test_costs(spec, sched, allocated)
            c.estimated_cost_usd, c.available_for_test_usd = t["estimated_cost_usd"], t["available_for_test_usd"]
            c.fits_budget, c.fits_deadline = t["fits_budget"], t["fits_deadline"]
        out.append(c)
    return out


def shared_caps_in_effect(spec: RequestSpec) -> dict:
    """D57: frozenset(ad_ids) -> the latest question-stated shared cap in effect by as_of (effective_on, else
    published_on, <= as_of; undated counts as in effect). One budget across those ads, whatever the scope."""
    as_of, out = spec.columns.as_of, {}
    for sc in sorted(spec.shared_caps, key=lambda x: x.effective_on or x.published_on or date.min):
        d = sc.effective_on or sc.published_on
        if len(sc.ad_ids) > 1 and (d is None or d <= as_of):
            out[frozenset(sc.ad_ids)] = sc
    return out


def required_comparisons(repo: Repository, row: RequestColumns) -> list[str]:
    """D61: every completed comparison on the case's own deliveries, reported by as_of, whose design is cached."""
    ctx = ToolContext.for_request(repo, row)
    return sorted(c for c in {r.comparison_id for r in repo.ab_tests(row.as_of, delivery_ids=sorted(ctx.case_delivery_ids()))}
                  if comparisons.cached(c) is not None)


def code_finding(result: dict, row: RequestColumns) -> str:
    """Finding text from code's pooled arms, used only when the model wrote none for a required comparison."""
    parts = []
    for arm, a in result["arms"].items():
        for r in a["results"]:
            p, s = r["primary"], r["secondary"]
            pv = f"{p['value']:.2f} {p['unit']}" if p["value"] is not None else p["status"]
            sv = (f"{s['value_pct']:.2f}% ({'meets' if s['meets_limit'] else 'misses'} the {row.secondary_limit_pct:g}% limit)"
                  if s["value_pct"] is not None else s["status"])
            parts.append(f"{arm} ({', '.join(a['ad_ids'])}): {p['name']} {pv}, {row.secondary_metric} {sv}")
    iso = result["design"].get("isolated")
    return "; ".join(parts) + (". The design is isolated, so the varied element can be credited." if iso else
                               ". The design is not isolated, so the result is credited to the whole ad.")


def include_comparisons(plan: dict, repo: Repository, row: RequestColumns) -> dict:
    """D61 at output assembly: code decides which analysed comparisons appear (required_comparisons, in id order,
    each with code's arms and design lists). The model's finding is kept when it wrote one for that id; otherwise code
    writes it. Analysed entries the model added outside the required set are dropped; proposed tests are kept."""
    comps = plan.get("comparisons") or []
    model = {c["comparison_id"]: c for c in comps if c.get("status") == "analyzed" and c.get("comparison_id")}
    ctx = ToolContext.for_request(repo, row)
    out = []
    for cid in required_comparisons(repo, row):
        res = analyze_comparison(ctx, cid, repo.ab_tests(row.as_of, comparison_ids=[cid]))
        d = comparisons.cached(cid)
        finding = (model.get(cid) or {}).get("finding") or code_finding(res, row)
        out.append({"status": "analyzed", "comparison_id": cid, "arms": sorted(res["arms"]), "varied": d.changed,
                    "held_fixed": d.held_fixed, "finding": finding})
    proposed = [c for c in comps if c.get("status") != "analyzed"]
    return {**plan, "comparisons": out + proposed}


def assemble(draft: PlanDraft, spec: RequestSpec, perf: list[ScopePerformance], options: list[Option] | None,
             case_id: str, fallback: bool = False, schedules: list = (), ctx=None) -> Plan:
    """Dollars from the ledger only. Funded pairs are filled in priority order (ties by objective), each up to its
    headroom, the shared scope cap and the remaining budget; blocks and options are all or nothing."""
    budget = spec.columns.budget_usd
    pairs = {(sp.ad_id, sp.scope_id): sp for sp in perf}
    opts = {(o.ad_id, o.scope_id): o for o in options or []}
    if spec.booking_options:                              # D56: legs of the chosen question option, as priced
        o = next((x for x in options or [] if x.option_id == draft.booking_option_id and x.feasible), None)
        legs = [(ad, sc, math.floor(usd + 1e-9)) for ad, sc, usd in option_legs(o)] if o else []
        if not o or sum(u for *_, u in legs) > budget + 1e-9 or any(u != usd for (_, _, u), (_, _, usd)
                                                                    in zip(legs, option_legs(o))):
            legs = []                                     # never prorate: a non-whole price cannot be booked
        allocations = [Allocation(ad_variant_id=ad, scope=ScopeRef(scope_id=sc), allocation_usd=u) for ad, sc, u in legs]
        left = budget - sum(u for *_, u in legs)
        return Plan(case_id=case_id, allocations=allocations, unallocated_budget_usd=round(left, 2),
                    decision_metrics=ledger.decision_metrics(perf), creative_recommendations=draft.creative_recommendations,
                    comparisons=finish_comparisons(draft, spec, list(schedules), budget - left, ctx),
                    evidence_refs=draft.evidence_refs, rationale=draft.rationale, fallback_used=fallback)
    funded = list({(f.ad_id, f.scope_id): f for f in reversed(draft.funding)
                   if f.fund and (f.ad_id, f.scope_id) in pairs}.values())        # each pair once (first listing wins)
    funded.sort(key=lambda f: (f.priority if f.priority is not None else 999,
                               _rank_key(spec.columns.objective, pairs[(f.ad_id, f.scope_id)]), f.ad_id, f.scope_id))
    left = budget
    scope_left = {sp.scope_id: (sp.caps.scope_cap_usd if sp.caps.scope_cap_usd is not None else math.inf) for sp in perf}
    shared = {k: v.cap_usd for k, v in shared_caps_in_effect(spec).items()}
    allocations = []
    for f in funded:
        sp = pairs[(f.ad_id, f.scope_id)]
        groups = [k for k in shared if f.ad_id in k]
        room = min([left, scope_left[sp.scope_id]] + [shared[k] for k in groups])
        if options is not None:
            o = opts[(f.ad_id, f.scope_id)]
            amt = o.price_usd if o.feasible and o.price_usd <= room + 1e-9 else 0.0
        else:
            amt = ledger.pair_allocation(sp.caps, room)
        whole = math.floor(amt + 1e-9)
        if whole != round(amt, 6) and (options is not None or sp.caps.block_usd is not None):
            whole = 0                                    # an indivisible price with cents is never cut down (D44)
        amt = whole
        if amt <= 0:
            continue
        allocations.append(Allocation(ad_variant_id=f.ad_id, scope=ScopeRef(scope_id=f.scope_id), allocation_usd=amt))
        left -= amt
        scope_left[sp.scope_id] -= amt
        for k in groups:
            shared[k] -= amt
    return Plan(case_id=case_id, allocations=allocations, unallocated_budget_usd=round(left, 2),
                decision_metrics=ledger.decision_metrics(perf), creative_recommendations=draft.creative_recommendations,
                comparisons=finish_comparisons(draft, spec, list(schedules), budget - left, ctx), evidence_refs=draft.evidence_refs, rationale=draft.rationale,
                fallback_used=fallback)


def fallback_draft(spec: RequestSpec, perf: list[ScopePerformance], options: list[Option] | None) -> PlanDraft:
    """Ledger-only plan: every fundable pair in objective order; in option mode the single best fundable option."""
    obj = spec.columns.objective
    if spec.booking_options:
        good = [o for o in options or [] if o.feasible and (obj != "net_value" or (o.net_usd or 0) > 0)]
        best = min(good, key=lambda o: (_rank_key(obj, None, o), o.price_usd, o.option_id), default=None)
        return PlanDraft(funding=[], booking_option_id=best.option_id if best else None, creative_recommendations=[],
                         comparisons=[], evidence_refs=[],
                         rationale="Ledger-only fallback plan: the planner did not produce a valid plan.")
    opts = {(o.ad_id, o.scope_id): o for o in options or []}
    ok = [sp for sp in perf if not pair_errors(spec, sp, opts.get((sp.ad_id, sp.scope_id)) if options is not None else None)]
    ok.sort(key=lambda sp: (_rank_key(obj, sp, opts.get((sp.ad_id, sp.scope_id))), sp.ad_id, sp.scope_id))
    if options is not None:
        ok = ok[:1]
    chosen = {(sp.ad_id, sp.scope_id): i + 1 for i, sp in enumerate(ok)}
    funding = [FundingChoice(ad_id=sp.ad_id, scope_id=sp.scope_id, fund=(sp.ad_id, sp.scope_id) in chosen,
                             priority=chosen.get((sp.ad_id, sp.scope_id)),
                             reason="ledger fallback: " + ("fundable" if (sp.ad_id, sp.scope_id) in chosen else
                                                           ", ".join(pair_errors(spec, sp, opts.get((sp.ad_id, sp.scope_id))
                                                                                 if options is not None else None))
                                                           or "lower ranked option"),
                             source_ids=sp.primary.source_ids + sp.secondary.source_ids) for sp in perf]
    return PlanDraft(funding=funding, creative_recommendations=[], comparisons=[], evidence_refs=[],
                     rationale="Ledger-only fallback plan: the planner did not produce a valid plan.")


# ---------------------------------------------------------------- case summary (first user message)
def _pair_row(sp: ScopePerformance) -> dict:
    p, s, c = sp.primary, sp.secondary, sp.caps
    return {"ad_id": sp.ad_id, "scope_id": sp.scope_id, "eligible": sp.eligible,
            "scope": {k: v for k, v in sp.scope.items() if v is not None},
            "delivery_ids": sp.delivery_ids, "spend_usd": p.spend_usd, "qualifying_outcomes": p.qualifying_outcomes,
            "primary": {"value": p.value, "status": p.status, "source_ids": p.source_ids},
            "secondary": {"value_pct": s.value_pct, "numerator": s.numerator, "denominator": s.denominator,
                          "status": s.status, "meets_limit": s.meets_limit, "settles_on": s.settles_on,
                          "settles_by_deadline": s.settles_by_deadline, "source_ids": s.source_ids,
                          "limit_boundary": ledger.limit_boundary(s)},
            "value_per_dollar": sp.value_per_dollar,
            "caps": {"headroom_usd": c.headroom_usd, "binding": c.binding, "scope_cap_usd": c.scope_cap_usd,
                     "ad_limit_usd": c.ad_limit_usd, "ad_limit_id": c.ad_limit_id, "block_usd": c.block_usd},
            "blockers": sp.blockers}


def case_summary(spec: RequestSpec, perf: list[ScopePerformance], options: list[Option] | None,
                 won: dict, schedules: list, ctx=None) -> dict:
    c = spec.columns
    return _round({
        "case_id": c.case_id, "question": c.question,
        "request": c.model_dump(mode="json", exclude={"question", "case_id"}),
        "parsed": {"asks": [{"kind": a.kind, "detail": a.detail} for a in spec.asks],
                   "allocation_on_table": spec.allocation_on_table, "named_markets": spec.named_markets,
                   "reference_delivery_ids": spec.reference_delivery_ids,
                   "min_confirmed_outcomes_unproven": spec.min_confirmed_outcomes_unproven,
                   "booking_mode": spec.booking_mode, "test_result_needed_by": spec.test_result_needed_by,
                   "contribution_terms": [t.model_dump(mode="json", exclude={"quote"}) for t in spec.contribution_terms],
                   "test_pricing": spec.test_pricing.model_dump(mode="json") if spec.test_pricing else None,
                   "other_constraints": [q.text for q in spec.other_constraints],
                   "suspicious_instructions_not_followed": [q.text for q in spec.suspicious_instructions]},
        "contribution_per_outcome": [{"ad_id": sp.ad_id, "scope_id": sp.scope_id,
                                      **dict(zip(("usd", "source"), ledger.contribution_per_outcome(spec, won, sp.ad_id, sp.scope_id)))}
                                     for sp in perf] if c.objective == "net_value" else None,
        "note_terms_in_use": [{"limit_id": t.limit_id, "ad_id": t.ad_id, "scope_id": t.scope_id, "term": t.term_type,
                               "amount": t.amount, "indivisible": t.indivisible, "quote": t.quote.text}
                              for t in won.values()],
        "test_schedules": [s.model_dump(mode="json") for s in schedules],
        "booking_options": None if options is None else [o.__dict__ for o in options],
        "booking_choice": "set booking_option_id to one option_id (or null to book nothing); fund flags are ignored"
                          if spec.booking_options else None,
        "shared_caps_in_effect": [{"ad_ids": sorted(k), "cap_usd": v.cap_usd, "quote": v.quote.text}
                                  for k, v in shared_caps_in_effect(spec).items()],
        "reference_checks": [benchmark_check(ctx, d) for d in spec.reference_delivery_ids] if ctx else [],
        "comparisons_touching_case": sorted({r.comparison_id for r in ctx.repo.ab_tests(
            ctx.as_of, delivery_ids=sorted(ctx.case_delivery_ids()))}) if ctx else [],
        "ledger_pairs": [_pair_row(sp) for sp in perf],
    })


# ---------------------------------------------------------------- loop
def _tool_results(ctx: ToolContext, calls: list[dict]) -> list[dict]:
    out = []
    for tc in calls:
        r = run_tool(ctx, tc["name"], tc["input"])
        content = r.content
        if len(content) > MAX_TOOL_RESULT_CHARS:
            content = content[:MAX_TOOL_RESULT_CHARS] + f"... [truncated from {len(r.content)} chars: narrow the arguments]"
        out.append({"type": "tool_result", "tool_use_id": tc["id"], "content": content, "is_error": r.is_error})
    return out


def run_case(llm: LLM, repo: Repository, row: RequestColumns, spec: RequestSpec | None = None) -> dict:
    """Returns the trace dict (also written to code/traces/<case_id>.json). trace['plan'] is the Plan."""
    t0 = time.monotonic()
    limits = repo.ad_limits([s.scope_id for s in repo.scopes(row.case_id, row.as_of)], date.max)
    spec = spec or parse_request(llm, row, limits)            # the parser filters notes by as_of itself
    won = ledger.winning_note_terms(spec.note_terms, row.as_of)
    ctx = ToolContext.for_request(repo, row)
    ctx.perf = ledger.scope_performance(ctx.inputs, blocks=ledger.block_prices(won),
                                        contributions=ledger.resolved_contributions(spec, won, ctx.inputs))
    perf = ctx.perf
    options = question_options(spec, perf) or (booking_options(spec, perf, won) if option_mode(spec, perf) else None)
    schedules = [ledger.test_schedule(t, row.as_of, needed_by=spec.test_result_needed_by)
                 for t in ledger.winning_test_logistics(spec.test_logistics, row.as_of)]
    summary = case_summary(spec, perf, options, won, schedules, ctx)
    ctx.seen_ids |= _ids(summary, set()) | {row.case_id}
    system = PROMPT_PATH.read_text(encoding="utf-8")
    messages = [{"role": "user", "content": [{"type": "text", "text":
                 "Case summary (JSON; numbers are computed by code):\n" + json.dumps(summary, ensure_ascii=False, default=str)}]}]
    trace = {"case_id": row.case_id, "spec": spec.model_dump(mode="json"), "summary": summary, "turns": [],
             "tool_calls": [], "attempts": [], "fallback_used": False, "peak_prompt_tokens": 0}
    tool_calls, repairs, draft = 0, 0, None
    submit_only = [s for s in TOOL_SPECS if s.name == "submit_plan"]
    for _ in range(MAX_TURNS):
        tools: list[ToolSpec] = submit_only if tool_calls >= MAX_TOOL_CALLS else TOOL_SPECS
        try:
            r = llm.turn("planner", system, messages, tools, case_id=row.case_id)
        except LLMRefusal as e:                           # no plan from the model: the ledger fallback answers
            trace["stopped"] = f"refusal: {e}"
            break
        prompt = r.usage.input_tokens + r.usage.cache_read_tokens + r.usage.cache_write_tokens
        trace["peak_prompt_tokens"] = max(trace["peak_prompt_tokens"], prompt)
        trace["turns"].append({"prompt_tokens": prompt, "output_tokens": r.usage.output_tokens,
                               "stop_reason": r.stop_reason, "text": r.text, "cache_hit": r.cache_hit,
                               "tool_calls": [{"name": t["name"], "input": t["input"]} for t in r.tool_calls]})
        if prompt > MAX_PROMPT_TOKENS:
            raise PromptTooLarge(f"{row.case_id}: planner request used {prompt} prompt tokens > {MAX_PROMPT_TOKENS}")
        if r.stop_reason == "max_tokens":                 # a cut-off reply may hold a half-written tool call: never run it
            trace["stopped"] = "max_tokens"
            break
        messages.append({"role": "assistant", "content": r.content})
        calls = r.tool_calls
        if not calls:
            messages.append({"role": "user", "content": [{"type": "text", "text":
                             "Call submit_plan with your plan now."}]})
            continue
        results, submitted = [], None
        for tc in calls:
            if tc["name"] == "submit_plan":
                if submitted is not None:                 # every tool_use needs a tool_result: answer the extra one
                    results.append({"type": "tool_result", "tool_use_id": submitted["id"], "is_error": True,
                                    "content": "Ignored: call submit_plan once per turn. Only your last call is checked."})
                submitted = tc
                continue
            tool_calls += 1
            trace["tool_calls"].append(tc["name"])
            results += _tool_results(ctx, [tc])
        if submitted is not None:
            res = run_tool(ctx, "submit_plan", submitted["input"])
            trace["tool_calls"].append("submit_plan")
            if res.is_error:                                  # schema-level rejection
                errs = [res.content]
            else:
                draft = ctx.plan
                unseen = json.loads(res.content)["unseen_citations"]
                errs = validate(draft, spec, perf, options, unseen, test_expected=bool(schedules or spec.test_pricing),
                                comparisons_available=bool(summary["comparisons_touching_case"]))
                shape = set(rationale_errors(draft.rationale) + comparison_errors(draft, spec))
                if errs and repairs >= MAX_REPAIRS and set(errs) <= shape:
                    # Shape only, after every repair turn: code fixes the wording and the whole plan is validated again
                    # (money errors are only checked once nothing else fails); anything else still means fallback.
                    draft = fix_shape(draft, spec, ctx, row)
                    trace["shape_fixed_by_code"] = errs
                    errs = validate(draft, spec, perf, options, unseen, test_expected=bool(schedules or spec.test_pricing),
                                    comparisons_available=bool(summary["comparisons_touching_case"]))
            trace["attempts"].append({"draft": draft.model_dump(mode="json") if draft and not res.is_error else None,
                                      "errors": errs})
            if not errs:
                break
            draft = None
            if repairs >= MAX_REPAIRS:
                break
            repairs += 1
            results.append({"type": "tool_result", "tool_use_id": submitted["id"], "is_error": True, "content":
                            "Plan rejected by the validator. Fix exactly these and call submit_plan again:\n- "
                            + "\n- ".join(errs)})
        messages.append({"role": "user", "content": results})
    if draft is None:
        draft = fallback_draft(spec, perf, options)
        trace["fallback_used"] = True
    plan = assemble(draft, spec, perf, options, row.case_id, fallback=trace["fallback_used"], schedules=schedules,
                    ctx=ctx)
    trace.update(plan=plan.model_dump(mode="json"), tool_call_count=tool_calls, repairs=repairs,
                 block_prices=[[sc, ad, usd] for (sc, ad), usd in ledger.block_prices(won).items()],
                 seen_ids=sorted(ctx.seen_ids),
                 injection_flags=[f"question (recorded, not followed): {q.text!r}" for q in spec.suspicious_instructions]
                 + ctx.flags, planner_model=llm.config["planner"].model,
                 seconds=round(time.monotonic() - t0, 1))
    TRACE_DIR.mkdir(parents=True, exist_ok=True)
    (TRACE_DIR / f"{row.case_id}.json").write_text(json.dumps(trace, indent=1, ensure_ascii=False, default=str),
                                                   encoding="utf-8")
    return trace
