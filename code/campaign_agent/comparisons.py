"""Comparison design (D52): what changed and what was held fixed in a completed A/B test, read once per comparison.

Code computes the catalog diff between the arms' ads; the model (role parser) lists changed elements and held-fixed
items with verbatim evidence; code grounds them and decides `isolated`: exactly one element changed, audience,
placement, offer and spend held fixed, and no held item contradicted by the catalog. Cached in
code/.cache/comparisons/<comparison_id>.json. All rows of a comparison share one reported_on (checked), so
the design text is visible exactly when the comparison is.
"""
import json
import re
from datetime import date
from pathlib import Path

from .data import REPO_ROOT, Repository
from .llm import LLM
from .models import ComparisonDesign, ComparisonDesignDraft

CACHE_DIR = REPO_ROOT / "code" / ".cache" / "comparisons"
PROMPT_PATH = Path(__file__).parent / "prompts" / "comparison_reader.md"
CATALOG_FIELDS = ("ad_copy", "cta", "media_paths")
REQUIRED_HELD = {"audience": ("audience",), "placement": ("placement",), "offer": ("offer",),
                 "spend": ("spend", "budget")}
# Discrete fields only: an added opening line changes ad_copy while the "original body copy" is truly held fixed.
FIELD_WORDS = {"cta": ("cta", "button", "call to action"),
               "media_paths": ("media", "image", "video", "attachment", "asset", "still")}


def _norm(s: str) -> str:
    return " ".join(s.replace("’", "'").replace("“", '"').replace("”", '"').casefold().split())


def catalog_diff(repo: Repository, rows) -> list[dict]:
    """Fields whose values differ between the arms' ads (first ad of each arm)."""
    ad_of = {d.delivery_id: d.ad_id for d in repo.deliveries(date.max, delivery_ids=[r.delivery_id for r in rows])}
    arm_ad: dict[str, str] = {}
    for r in rows:
        arm_ad.setdefault(r.arm_id, ad_of.get(r.delivery_id))
    ads = {a.ad_id: a for a in repo.ads([x for x in arm_ad.values() if x], date.max)}
    arms = sorted(arm_ad)
    out = []
    if len(arms) == 2 and all(arm_ad[a] in ads for a in arms):
        a, b = (ads[arm_ad[x]] for x in arms)
        for f in CATALOG_FIELDS:
            if getattr(a, f) != getattr(b, f):
                out.append({"field": f, arms[0]: getattr(a, f), arms[1]: getattr(b, f)})
    return out


def decide(draft: ComparisonDesignDraft, text: str, diff: list[dict]) -> tuple[bool, list[str], list[str]]:
    """(isolated, reasons, grounding_errors). Code's rule, not the model's."""
    t = _norm(text)
    diff_fields = {d["field"] for d in diff}
    errs = []
    for c in draft.changed_elements:
        if c.evidence.startswith("catalog:"):
            if c.evidence.split(":", 1)[1] not in diff_fields:
                errs.append(f"changed {c.element!r}: {c.evidence} is not in the catalog diff")
        elif _norm(c.evidence) not in t:
            errs.append(f"changed {c.element!r}: evidence not verbatim: {c.evidence!r}")
    for h in draft.held_fixed:
        if _norm(h.quote) not in t:
            errs.append(f"held {h.item!r}: quote not verbatim: {h.quote!r}")
    reasons = []
    changed = list(dict.fromkeys(c.element for c in draft.changed_elements))
    if len(changed) != 1:
        reasons.append(f"{len(changed)} elements changed ({', '.join(changed) or 'none recorded'}): credit the whole ad")
    held = " | ".join(_norm(h.item) for h in draft.held_fixed)
    for need, words in REQUIRED_HELD.items():
        if not any(w in held for w in words):
            reasons.append(f"{need} not stated as held fixed")
    for f in diff_fields & set(FIELD_WORDS):
        if any(any(w in _norm(h.item) for w in FIELD_WORDS[f]) for h in draft.held_fixed):
            reasons.append(f"the text says {f} was held fixed but the arms' ads differ in {f} (catalog)")
    if errs:
        reasons.append("ungrounded design extraction")
    return not reasons, reasons, errs


def design_text(rows) -> str:
    return "\n".join(f"[{r.arm_id} / {r.delivery_id}] changed_element: {r.changed_element}\n"
                     f"[{r.arm_id} / {r.delivery_id}] held_fixed: {r.held_fixed}" for r in rows)


def cache_path(comparison_id: str) -> Path:
    return CACHE_DIR / f"{comparison_id}.json"


def cached(comparison_id: str) -> ComparisonDesign | None:
    p = cache_path(comparison_id)
    return ComparisonDesign.model_validate_json(p.read_text(encoding="utf-8")) if p.exists() else None


def read_design(llm: LLM, repo: Repository, comparison_id: str) -> tuple[ComparisonDesign, bool]:
    if (c := cached(comparison_id)) is not None:
        return c, True
    rows = repo.ab_tests(date.max, comparison_ids=[comparison_id])
    diff = catalog_diff(repo, rows)
    text = design_text(rows)
    user = (f"Comparison {comparison_id}.\n\n{text}\n\nCatalog diff (code):\n"
            + (json.dumps(diff, ensure_ascii=False) if diff else "none: the arms' ads have the same copy, CTA and media"))
    system = PROMPT_PATH.read_text(encoding="utf-8").replace(
        "{{OUTPUT_SCHEMA}}", json.dumps(ComparisonDesignDraft.model_json_schema(), separators=(",", ":")))
    comp = llm.complete("parser", system, user, output_model=ComparisonDesignDraft, case_id=comparison_id)
    d = comp.parsed
    isolated, reasons, errs = decide(d, text, diff)
    rec = ComparisonDesign(comparison_id=comparison_id, catalog_diff=diff,
                           changed=list(dict.fromkeys(c.element for c in d.changed_elements)),
                           held_fixed=list(dict.fromkeys(h.item for h in d.held_fixed)), isolated=isolated,
                           reasons=reasons, grounding_errors=errs, model=comp.response.model)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_path(comparison_id).write_text(rec.model_dump_json(indent=1), encoding="utf-8")
    return rec, False


def all_comparison_ids(repo: Repository) -> list[str]:
    return sorted({r["comparison_id"] for r in repo._rows("SELECT DISTINCT comparison_id FROM ab_tests", ())},
                  key=lambda c: int(re.sub(r"\D", "", c) or 0))
