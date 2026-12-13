"""The only module that touches sqlite. Every Repository method takes as_of.

Cutoff rules (docs/decisions.md):
- D01: a row is visible only if reported_on <= as_of (inclusive); the latest visible snapshot wins.
- D02: a visible snapshot with a NULL value is pending; settles_on says when the value is expected.
- D22: an ad limit applies once reported_on <= as_of and effective_on <= as_of; the latest such limit wins.
- Deliveries are visible when delivery_date <= as_of.
Scopes, ads and briefs carry no dates; their methods take as_of for a uniform interface and so call sites
cannot forget it.
"""
import csv
import os
import re
import sqlite3
from collections.abc import Iterable, Sequence
from datetime import date
from pathlib import Path

from dotenv import load_dotenv

from .models import (
    AbTestArmRecord,
    AdLimitRecord,
    AdRecord,
    Brief,
    CaseInputs,
    DeliveryRecord,
    OutcomeRecord,
    RequestColumns,
    ScopeRecord,
    SecondaryRecord,
    VideoSegmentRecord,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
TABLES = ("ab_tests", "ad_limits", "ads", "case_scopes", "delivery_report",
          "outcome_reports", "secondary_reports", "video_segment_metrics")


def dataset_dir() -> Path:
    load_dotenv(REPO_ROOT / "code" / ".env")
    p = Path(os.environ.get("DATASET_DIR", "dataset"))
    return p if p.is_absolute() else REPO_ROOT / p


def _d(as_of: date | str) -> str:
    return as_of.isoformat() if isinstance(as_of, date) else date.fromisoformat(as_of).isoformat()


def _in(values: Iterable[str]) -> tuple[str, list[str]]:
    vals = list(dict.fromkeys(values))
    return ",".join("?" * len(vals)), vals


def _num(v: str) -> float | None:
    return float(v) if v.strip() else None


def load_requests(path: Path) -> list[RequestColumns]:
    """Typed rows of marketing_requests.csv or sample_marketing_requests.csv (CSV, not sqlite)."""
    with open(path, encoding="utf-8", newline="") as f:
        return [RequestColumns(
            case_id=r["case_id"], campaign_id=r["campaign_id"], question=r["question"], as_of=r["as_of"],
            decision_deadline=r["decision_deadline"], budget_usd=float(r["budget_usd"]), objective=r["objective"],
            success_event=r["success_event"], outcome_value_usd=_num(r["outcome_value_usd"]),
            incentive_cost_usd=_num(r["incentive_cost_usd"]), secondary_metric=r["secondary_metric"],
            secondary_operator=r["secondary_operator"], secondary_limit_pct=float(r["secondary_limit_pct"]),
        ) for r in csv.DictReader(f)]


class Repository:
    def __init__(self, root: Path | None = None):
        self.root = root or dataset_dir()
        self._db = sqlite3.connect("file::memory:", uri=True)
        self._db.row_factory = sqlite3.Row
        for t in TABLES:
            f = self.root / f"{t}.sqlite"
            if not f.exists():
                raise FileNotFoundError(f)
            self._db.execute(f"ATTACH DATABASE ? AS {t}", (f"{f.as_uri()}?mode=ro",))
        self._briefs: dict[str, Path] | None = None

    def close(self) -> None:
        self._db.close()

    def _rows(self, sql: str, args: Sequence) -> list[dict]:
        return [dict(r) for r in self._db.execute(sql, args)]

    # ------------------------------------------------------------ undated
    def scopes(self, case_id: str, as_of: date | str) -> list[ScopeRecord]:
        _d(as_of)
        return [ScopeRecord(**r) for r in self._rows(
            "SELECT * FROM case_scopes WHERE case_id=? ORDER BY scope_id", (case_id,))]

    def scopes_by_id(self, scope_ids: Iterable[str], as_of: date | str) -> list[ScopeRecord]:
        _d(as_of)
        ph, vals = _in(scope_ids)
        return [ScopeRecord(**r) for r in self._rows(
            f"SELECT * FROM case_scopes WHERE scope_id IN ({ph}) ORDER BY scope_id", vals)] if vals else []

    def ads(self, ad_ids: Iterable[str], as_of: date | str) -> list[AdRecord]:
        _d(as_of)
        ph, vals = _in(ad_ids)
        if not vals:
            return []
        out = []
        for r in self._rows(f"SELECT * FROM ads WHERE ad_id IN ({ph}) ORDER BY ad_id", vals):
            r["media_paths"] = [p for p in (r.pop("media_path") or "").splitlines() if p.strip()]
            out.append(AdRecord(**r))
        return out

    def client_media(self, as_of: date | str) -> dict[str, list[AdRecord]]:
        """media path (dataset-relative) -> the client (campaign) ads that use it."""
        ids = [r["ad_id"] for r in self._rows("SELECT ad_id FROM ads WHERE ad_source='campaign'", ())]
        out: dict[str, list[AdRecord]] = {}
        for ad in self.ads(ids, as_of):
            for p in ad.media_paths:
                out.setdefault(p.strip(), []).append(ad)
        return dict(sorted(out.items()))

    def segment_boundaries_ms(self, ad_ids: Iterable[str], as_of: date | str) -> list[int]:
        """Distinct segment start/end times over every visible video segment report of these ads' deliveries.
        Structure only (no playback or click counts)."""
        ph, vals = _in(ad_ids)
        if not vals:
            return []
        rows = self._rows(f"""SELECT DISTINCT v.segment_start_ms AS a, v.segment_end_ms AS b
            FROM video_segment_metrics v JOIN delivery_report d USING(delivery_id)
            WHERE d.ad_id IN ({ph}) AND v.reported_on <= ?""", [*vals, _d(as_of)])
        return sorted({r["a"] for r in rows} | {r["b"] for r in rows})

    def brief(self, campaign_id: str, as_of: date | str) -> Brief | None:
        _d(as_of)
        if self._briefs is None:
            self._briefs = {}
            for p in sorted((self.root / "campaign_briefs").glob("*.md")):
                m = re.search(r"Campaign ID\*\*\s*`([^`]+)`", p.read_text(encoding="utf-8"))
                if m:
                    self._briefs[m.group(1)] = p
        p = self._briefs.get(campaign_id)
        return Brief(campaign_id=campaign_id, path=p.relative_to(REPO_ROOT).as_posix() if p.is_relative_to(REPO_ROOT)
                     else p.name, text=p.read_text(encoding="utf-8")) if p else None

    # ------------------------------------------------------------ dated
    def deliveries(self, as_of: date | str, *, scope_ids: Iterable[str] = (),
                   delivery_ids: Iterable[str] = ()) -> list[DeliveryRecord]:
        sp, svals = _in(scope_ids)
        dp, dvals = _in(delivery_ids)
        if not svals and not dvals:
            return []
        where = " OR ".join(w for w, v in ((f"scope_id IN ({sp})", svals), (f"delivery_id IN ({dp})", dvals)) if v)
        return [DeliveryRecord(**r) for r in self._rows(
            f"SELECT * FROM delivery_report WHERE ({where}) AND delivery_date <= ? ORDER BY delivery_id",
            [*svals, *dvals, _d(as_of)])]

    def peer_deliveries(self, campaign_id: str, as_of: date | str) -> list[DeliveryRecord]:
        """Peer scopes have case_id NULL; peers are linked to a client only through ads.campaign_id."""
        return [DeliveryRecord(**r) for r in self._rows(
            """SELECT d.* FROM delivery_report d JOIN case_scopes s USING(scope_id) JOIN ads a USING(ad_id)
               WHERE s.case_id IS NULL AND a.ad_source='peer' AND a.campaign_id=? AND d.delivery_date <= ?
               ORDER BY d.delivery_id""", (campaign_id, _d(as_of)))]

    def _latest(self, table: str, key: str, model, delivery_ids, as_of, key_value, history: bool):
        ph, vals = _in(delivery_ids)
        if not vals:
            return []
        extra, args = (f" AND {key}=?", [key_value]) if key_value else ("", [])
        visible = f"SELECT * FROM {table} WHERE delivery_id IN ({ph}) AND reported_on <= ?{extra}"
        if history:
            sql = f"{visible} ORDER BY delivery_id, {key}, reported_on"
        else:
            sql = f"""SELECT * FROM (SELECT *, ROW_NUMBER() OVER (PARTITION BY delivery_id, {key}
                      ORDER BY reported_on DESC) AS rn FROM ({visible})) WHERE rn = 1 ORDER BY delivery_id, {key}"""
        rows = self._rows(sql, [*vals, _d(as_of), *args])
        for r in rows:
            r.pop("rn", None)
        return [model(**r) for r in rows]

    def outcomes(self, delivery_ids: Iterable[str], as_of: date | str, event: str | None = None) -> list[OutcomeRecord]:
        """Latest visible snapshot per (delivery, event)."""
        return self._latest("outcome_reports", "event", OutcomeRecord, delivery_ids, as_of, event, False)

    def outcome_history(self, delivery_ids: Iterable[str], as_of: date | str,
                        event: str | None = None) -> list[OutcomeRecord]:
        """Every visible snapshot, oldest first."""
        return self._latest("outcome_reports", "event", OutcomeRecord, delivery_ids, as_of, event, True)

    def secondaries(self, delivery_ids: Iterable[str], as_of: date | str,
                    metric: str | None = None) -> list[SecondaryRecord]:
        return self._latest("secondary_reports", "metric", SecondaryRecord, delivery_ids, as_of, metric, False)

    def secondary_history(self, delivery_ids: Iterable[str], as_of: date | str,
                          metric: str | None = None) -> list[SecondaryRecord]:
        return self._latest("secondary_reports", "metric", SecondaryRecord, delivery_ids, as_of, metric, True)

    def ad_limits(self, scope_ids: Iterable[str], as_of: date | str) -> list[AdLimitRecord]:
        """Every limit reported by as_of, including ones not yet in effect (their reason text can matter)."""
        ph, vals = _in(scope_ids)
        return [AdLimitRecord(**r) for r in self._rows(
            f"""SELECT * FROM ad_limits WHERE scope_id IN ({ph}) AND reported_on <= ?
                ORDER BY scope_id, ad_id, reported_on, effective_on""", [*vals, _d(as_of)])] if vals else []

    def active_ad_limits(self, scope_ids: Iterable[str], as_of: date | str) -> dict[tuple[str, str], AdLimitRecord]:
        """(scope_id, ad_id) -> the latest limit in effect by as_of (D22)."""
        a = _d(as_of)
        out: dict[tuple[str, str], AdLimitRecord] = {}
        for lim in self.ad_limits(scope_ids, a):   # ordered oldest first, so later ones overwrite
            if lim.effective_on.isoformat() <= a:
                out[(lim.scope_id, lim.ad_id)] = lim
        return out

    def ab_tests(self, as_of: date | str, *, delivery_ids: Iterable[str] = (),
                 comparison_ids: Iterable[str] = ()) -> list[AbTestArmRecord]:
        dp, dvals = _in(delivery_ids)
        cp, cvals = _in(comparison_ids)
        if not dvals and not cvals:
            return []
        where = " OR ".join(w for w, v in ((f"delivery_id IN ({dp})", dvals), (f"comparison_id IN ({cp})", cvals)) if v)
        return [AbTestArmRecord(**r) for r in self._rows(
            f"SELECT * FROM ab_tests WHERE ({where}) AND reported_on <= ? ORDER BY comparison_id, arm_id, delivery_id",
            [*dvals, *cvals, _d(as_of)])]

    def video_segments(self, delivery_ids: Iterable[str], as_of: date | str) -> list[VideoSegmentRecord]:
        ph, vals = _in(delivery_ids)
        return [VideoSegmentRecord(**r) for r in self._rows(
            f"""SELECT * FROM video_segment_metrics WHERE delivery_id IN ({ph}) AND reported_on <= ?
                ORDER BY delivery_id, segment_start_ms""", [*vals, _d(as_of)])] if vals else []

    def case_inputs(self, request: RequestColumns) -> CaseInputs:
        """The ledger's inputs for one request, all filtered by its as_of."""
        a = request.as_of
        scopes = self.scopes(request.case_id, a)
        scope_ids = [s.scope_id for s in scopes]
        deliveries = self.deliveries(a, scope_ids=scope_ids)
        dids = [d.delivery_id for d in deliveries]
        return CaseInputs(request=request, scopes=scopes, deliveries=deliveries,
                          outcomes=self.outcomes(dids, a),
                          secondaries=self.secondaries(dids, a, request.secondary_metric),
                          active_limits=list(self.active_ad_limits(scope_ids, a).values()))
