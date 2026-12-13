"""Cutoff behaviour of data.Repository, proven on real dataset rows (found in P1), not mocks."""
import sqlite3
from datetime import date

import pytest

from campaign_agent.data import Repository, dataset_dir, load_requests


@pytest.fixture(scope="module")
def repo():
    r = Repository()
    yield r
    r.close()


@pytest.fixture(scope="module")
def requests():
    d = dataset_dir()
    return {r.case_id: r for f in ("marketing_requests.csv", "sample_marketing_requests.csv")
            for r in load_requests(d / f)}


def ids(records):
    return [r.report_id for r in records]


# ---------------------------------------------------------------- reported after as_of never comes back
def test_case_01_seattle_text_value_reported_after_as_of_is_hidden(repo):
    # secondary-report_05 (0/28 uninstalls) is reported 2026-06-08; case_01 as_of is 2026-06-05.
    latest = repo.secondaries(["delivery_04"], "2026-06-05", "seven_day_uninstall_rate")
    assert ids(latest) == ["secondary-report_04"]
    assert ids(repo.secondary_history(["delivery_04"], "2026-06-05")) == ["secondary-report_04"]
    # once the cutoff reaches its date, it is the latest snapshot
    after = repo.secondaries(["delivery_04"], "2026-06-08")
    assert ids(after) == ["secondary-report_05"] and (after[0].numerator, after[0].denominator) == (0, 28)


def test_case_13_northeast_ad_56_settled_value_is_hidden(repo):
    # secondary-report_227 (3/9) is reported 2026-01-20; case_13 as_of is 2026-01-19.
    assert ids(repo.secondary_history(["delivery_203"], "2026-01-19")) == ["secondary-report_226"]


def test_case_59_signed_review_after_as_of_is_hidden(repo):
    # outcome-report_1669 (count 120) is reported 2026-07-25; case_59 as_of is 2026-07-24.
    ev = "fulfilled_paid_featured_tiramisu_drink_order"
    latest = repo.outcomes(["delivery_831"], "2026-07-24", ev)
    assert ids(latest) == ["outcome-report_1666"] and latest[0].count == 220
    assert "outcome-report_1669" not in ids(repo.outcome_history(["delivery_831"], "2026-07-24"))
    assert repo.outcomes(["delivery_831"], "2026-07-25", ev)[0].count == 120


def test_as_of_is_inclusive(repo):
    # secondary-report_04 is reported exactly on case_01's as_of.
    assert ids(repo.secondaries(["delivery_04"], "2026-06-05")) == ["secondary-report_04"]
    assert repo.secondaries(["delivery_04"], "2026-06-04") == []


def test_latest_snapshot_is_by_reported_on_not_report_id(repo):
    # case_13 delivery_211: secondary-report_236 is reported 01-18, secondary-report_235 on 01-19.
    assert ids(repo.secondary_history(["delivery_211"], "2026-01-19")) == ["secondary-report_236", "secondary-report_235"]
    assert ids(repo.secondaries(["delivery_211"], "2026-01-19")) == ["secondary-report_235"]


# ---------------------------------------------------------------- settles after as_of comes back pending
def test_case_01_seattle_text_secondary_is_pending(repo):
    (r,) = repo.secondaries(["delivery_04"], "2026-06-05")
    assert r.is_pending and r.numerator is None and r.denominator == 28
    assert r.settles_on == date(2026, 6, 8)


def test_case_13_pending_secondaries_and_their_settle_dates(repo):
    got = {r.delivery_id: (r.is_pending, r.settles_on) for r in
           repo.secondaries(["delivery_203", "delivery_209", "delivery_201"], "2026-01-19")}
    assert got == {
        "delivery_203": (True, date(2026, 1, 20)),   # settles before the 01-22 deadline
        "delivery_209": (True, date(2026, 1, 23)),   # settles after the deadline
        "delivery_201": (False, None),               # settled: 5/20
    }


def test_case_118_pending_outcome(repo):
    # outcome-report_1793: reported 2026-11-01, settles 2026-11-09; case_118 as_of 2026-11-04.
    (r,) = repo.outcomes(["delivery_885"], "2026-11-04", "first_completed_eligible_trade_in_estimate")
    assert r.report_id == "outcome-report_1793" and r.is_pending and r.settles_on == date(2026, 11, 9)


def test_case_102_outcome_settled_before_as_of_is_confirmed(repo):
    # outcome-report_1743 was pending until 2026-06-01; the value (22) is reported then; case_102 as_of 2026-06-02.
    (r,) = repo.outcomes(["delivery_863"], "2026-06-02", "first_fulfilled_attributed_app_order")
    assert r.report_id == "outcome-report_1744" and not r.is_pending and r.count == 22


# ---------------------------------------------------------------- ad limits apply once effective_on <= as_of
def test_case_82_future_effective_limit_is_visible_but_not_active(repo):
    # scope_1381/ad_135: ad-limit_489 $84 (09-29, provisional), ad-limit_490 $72 (10-05, current signed),
    # ad-limit_492 $125 reported 10-06 = as_of but effective 10-10.
    visible = [l.limit_id for l in repo.ad_limits(["scope_1381"], "2026-10-06")]
    assert visible == ["ad-limit_489", "ad-limit_490", "ad-limit_492"]
    active = repo.active_ad_limits(["scope_1381"], "2026-10-06")[("scope_1381", "ad_135")]
    assert active.limit_id == "ad-limit_490" and active.max_spend_usd == 72
    assert repo.active_ad_limits(["scope_1381"], "2026-10-10")[("scope_1381", "ad_135")].limit_id == "ad-limit_492"


def test_latest_limit_wins_even_when_looser(repo):
    # case_100: ad-limit_493 $75 (04-28, provisional) then ad-limit_494 $95 (05-04, current signed).
    target = next(l for l in repo.ad_limits(_scopes_of(repo, "case_100"), "2026-05-05") if l.limit_id == "ad-limit_494")
    active = repo.active_ad_limits([target.scope_id], "2026-05-05")[(target.scope_id, target.ad_id)]
    assert active.limit_id == "ad-limit_494" and active.max_spend_usd == 95


def test_case_59_limit_reported_after_as_of_is_invisible(repo):
    # ad-limit_738 (next-cycle revision) is reported 2026-07-25; case_59 as_of 2026-07-24.
    assert "ad-limit_738" not in [l.limit_id for l in repo.ad_limits(["scope_340"], "2026-07-24")]
    assert repo.active_ad_limits(["scope_340"], "2026-07-24")[("scope_340", "ad_101")].limit_id == "ad-limit_737"


def test_case_01_limit_effective_on_as_of_applies(repo):
    lim = repo.active_ad_limits(["scope_110"], "2026-06-05")[("scope_110", "ad_12")]
    assert lim.limit_id == "ad-limit_01" and lim.max_spend_usd == 55 and lim.remaining_capacity == 12
    assert repo.active_ad_limits(["scope_110"], "2026-06-04") == {}


def _scopes_of(repo, case_id):
    return [s.scope_id for s in repo.scopes(case_id, "2026-12-31")]


# ---------------------------------------------------------------- every case, every table
def test_no_case_ever_sees_a_row_after_its_as_of(repo, requests):
    future_dated_visible = 0
    for case_id, req in requests.items():
        a = req.as_of
        scope_ids = _scopes_of(repo, case_id)
        dels = repo.deliveries(a, scope_ids=scope_ids)
        dids = [d.delivery_id for d in dels]
        assert all(d.delivery_date <= a for d in dels)
        for recs in (repo.outcome_history(dids, a), repo.secondary_history(dids, a),
                     repo.ad_limits(scope_ids, a), repo.ab_tests(a, delivery_ids=dids)):
            assert all(r.reported_on <= a for r in recs), case_id
        assert all(s.reported_on <= a for s in repo.video_segments(dids, a))
        active = repo.active_ad_limits(scope_ids, a)
        assert all(l.effective_on <= a for l in active.values())
        visible = repo.ad_limits(scope_ids, a)
        future_dated_visible += sum(l.effective_on > a for l in visible)
        assert not {l.limit_id for l in visible if l.effective_on > a} & {l.limit_id for l in active.values()}
    assert future_dated_visible == 68   # the 68 limits from P1: visible, none in effect


# ---------------------------------------------------------------- scope of access
def test_peers_reachable_only_through_campaign(repo):
    peers = repo.peer_deliveries("campaign_03", "2026-06-05")
    assert peers and {a.brand for a in repo.ads([p.ad_id for p in peers], "2026-06-05")} == {"Dunkin’"}
    assert all(s.case_id == "case_01" for s in repo.scopes("case_01", "2026-06-05"))


def test_repository_is_read_only(repo):
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        repo._db.execute("UPDATE ads SET brand='x' WHERE ad_id='ad_12'")
