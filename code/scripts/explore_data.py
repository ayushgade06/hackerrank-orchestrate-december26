"""Read-only exploration of the Orchestrate dataset.

Opens every SQLite file with mode=ro and only runs SELECTs. Prints the evidence
behind docs/data_notes.md. Run: python -I code/scripts/explore_data.py
"""
import collections
import csv
import json
import math
import re
import sqlite3
import sys
from pathlib import Path

DATA = Path(__file__).resolve().parents[2] / "dataset"
TABLES = ["ab_tests", "ad_limits", "ads", "case_scopes", "delivery_report",
          "outcome_reports", "secondary_reports", "video_segment_metrics"]

db = sqlite3.connect("file::memory:", uri=True)
for t in TABLES:
    db.execute(f"ATTACH 'file:{(DATA / (t + '.sqlite')).as_posix()}?mode=ro' AS {t}")


def rows(sql, *args):
    return db.execute(sql, args).fetchall()


def one(sql, *args):
    return rows(sql, *args)[0]


def show(label, sql, *args):
    print(f"-- {label}")
    for r in rows(sql, *args):
        print("  ", r)


def read_csv(name):
    with open(DATA / name, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


REQ = {r["case_id"]: r for r in read_csv("marketing_requests.csv")}
SREQ = {r["case_id"]: r for r in read_csv("sample_marketing_requests.csv")}
SOUT = {r["case_id"]: r for r in read_csv("sample_output.csv")}
ALLREQ = {**REQ, **SREQ}


def h(title):
    print("\n" + "=" * 78 + f"\n{title}\n" + "=" * 78)


# ---------------------------------------------------------------- 1. tables
def tables_and_joins():
    h("1. TABLES, COLUMNS, ROW COUNTS")
    for t in TABLES:
        cols = [c[1] for c in rows(f"PRAGMA {t}.table_info({t})")]
        print(f"{t}: {one(f'SELECT count(*) FROM {t}')[0]} rows; {', '.join(cols)}")

    h("1b. JOIN INTEGRITY")
    checks = {
        "delivery.scope_id not in case_scopes": "SELECT count(*) FROM delivery_report d LEFT JOIN case_scopes s USING(scope_id) WHERE s.scope_id IS NULL",
        "delivery.ad_id not in ads": "SELECT count(*) FROM delivery_report d LEFT JOIN ads a USING(ad_id) WHERE a.ad_id IS NULL",
        "outcome.delivery_id orphan": "SELECT count(*) FROM outcome_reports x LEFT JOIN delivery_report d USING(delivery_id) WHERE d.delivery_id IS NULL",
        "secondary.delivery_id orphan": "SELECT count(*) FROM secondary_reports x LEFT JOIN delivery_report d USING(delivery_id) WHERE d.delivery_id IS NULL",
        "video.delivery_id orphan": "SELECT count(*) FROM video_segment_metrics x LEFT JOIN delivery_report d USING(delivery_id) WHERE d.delivery_id IS NULL",
        "ab_tests.delivery_id orphan": "SELECT count(*) FROM ab_tests x LEFT JOIN delivery_report d USING(delivery_id) WHERE d.delivery_id IS NULL",
        "ad_limits (scope,ad) with no delivery": "SELECT count(*) FROM ad_limits l WHERE NOT EXISTS (SELECT 1 FROM delivery_report d WHERE d.scope_id=l.scope_id AND d.ad_id=l.ad_id)",
        "ad_limits on peer (case_id NULL) scopes": "SELECT count(*) FROM ad_limits l JOIN case_scopes s USING(scope_id) WHERE s.case_id IS NULL",
        "client scopes with no delivery": "SELECT count(*) FROM case_scopes WHERE case_id IS NOT NULL AND scope_id NOT IN (SELECT scope_id FROM delivery_report)",
        "ads.media_path empty": "SELECT count(*) FROM ads WHERE media_path=''",
    }
    for k, sql in checks.items():
        print(f"{k}: {one(sql)[0]}")
    paths = [x for (p,) in rows("SELECT media_path FROM ads WHERE media_path<>''") for x in p.splitlines()]
    multi = one("SELECT count(*) FROM ads WHERE media_path LIKE '%'||char(10)||'%'")[0]
    print(f"ads whose media_path lists several files (newline-separated): {multi}; files referenced {len(paths)}, missing on disk {sum(not (DATA / x).exists() for x in paths)}")

    show("case_scopes: case_id NULL (peer scopes) vs set", "SELECT case_id IS NULL AS peer_scope, count(*) FROM case_scopes GROUP BY 1")
    show("cases covered by case_scopes", "SELECT count(DISTINCT case_id) FROM case_scopes")
    print(f"requests: scored {len(REQ)}, samples {len(SREQ)}, union {len(ALLREQ)}; "
          f"request case_ids without scopes: {len(set(ALLREQ) - {c for (c,) in rows('SELECT DISTINCT case_id FROM case_scopes')})}")
    show("deliveries: scope kind x ads.ad_source",
         "SELECT s.case_id IS NULL AS peer_scope, a.ad_source, count(*) FROM delivery_report d JOIN case_scopes s USING(scope_id) JOIN ads a USING(ad_id) GROUP BY 1,2")
    show("scopes per case (min,max,avg)", "SELECT min(n),max(n),round(avg(n),2) FROM (SELECT case_id,count(*) n FROM case_scopes WHERE case_id IS NOT NULL GROUP BY 1)")
    show("deliveries per (scope, ad): how many pairs have >1 delivery", "SELECT n, count(*) FROM (SELECT scope_id,ad_id,count(*) n FROM delivery_report GROUP BY 1,2) GROUP BY 1")
    show("is a delivery_id ever shared by two cases? (scopes are per case)", "SELECT count(*) FROM (SELECT scope_id FROM case_scopes GROUP BY 1 HAVING count(DISTINCT case_id)>1)")
    # peer scopes have no case_id, so the only link from a request to peer rows is ads.campaign_id
    show("peer ads: brand -> client campaign_id they are filed under, deliveries",
         "SELECT a.campaign_id, a.brand, count(*) FROM delivery_report d JOIN ads a USING(ad_id) WHERE a.ad_source='peer' GROUP BY 1,2")
    ref = collections.Counter()
    for cid, r in ALLREQ.items():
        for did in re.findall(r"delivery_\d+", r["question"]):
            kind = rows("SELECT s.case_id IS NULL, a.campaign_id=? FROM delivery_report d JOIN case_scopes s USING(scope_id) JOIN ads a USING(ad_id) WHERE delivery_id=?", r["campaign_id"], did)
            same_case = one("SELECT count(*) FROM delivery_report d JOIN case_scopes s USING(scope_id) WHERE d.delivery_id=? AND s.case_id=?", did, cid)[0]
            ref[("peer" if kind and kind[0][0] else "client", "same campaign" if kind and kind[0][1] else "other campaign",
                 "in this case's scopes" if same_case else "outside this case")] += 1
    print(f"delivery_ids named in question text -> (scope kind, ad.campaign_id == request campaign): {dict(ref)}")
    show("secondary reports on peer deliveries", "SELECT count(*) FROM secondary_reports r JOIN delivery_report d USING(delivery_id) JOIN ads a USING(ad_id) WHERE a.ad_source='peer'")
    show("peer ads delivered in client scopes", "SELECT count(*) FROM delivery_report d JOIN case_scopes s USING(scope_id) JOIN ads a USING(ad_id) WHERE s.case_id IS NOT NULL AND a.ad_source='peer'")
    mism = 0
    for cid, r in ALLREQ.items():
        mism += one("SELECT count(*) FROM delivery_report d JOIN case_scopes s USING(scope_id) JOIN ads a USING(ad_id) WHERE s.case_id=? AND a.campaign_id<>?", cid, r["campaign_id"])[0]
    print(f"client deliveries whose ad belongs to another campaign: {mism}")


# ---------------------------------------------------------------- 2. dates
def per_case(table, date_col, extra=""):
    """count rows of table (joined to case) with date_col <=, == and > the case's as_of"""
    c = collections.Counter()
    for cid, r in ALLREQ.items():
        a = r["as_of"]
        le, eq, gt = one(f"""SELECT sum(x.{date_col}<?), sum(x.{date_col}=?), sum(x.{date_col}>?) FROM {table} x
            JOIN delivery_report d USING(delivery_id) JOIN case_scopes s ON s.scope_id=d.scope_id WHERE s.case_id=? {extra}""", a, a, a, cid)
        c["before"] += le or 0; c["on as_of"] += eq or 0; c["after"] += gt or 0
    return dict(c)


def dates():
    h("2. DATE FIELDS VS as_of")
    for t in ["outcome_reports", "secondary_reports", "video_segment_metrics", "ab_tests"]:
        print(f"{t}.reported_on vs case as_of (client deliveries): {per_case(t, 'reported_on')}")
    c = collections.Counter()
    for cid, r in ALLREQ.items():
        a = r["as_of"]
        for (dd,) in rows("SELECT d.delivery_date FROM delivery_report d JOIN case_scopes s USING(scope_id) WHERE s.case_id=?", cid):
            c["before" if dd < a else "on" if dd == a else "after"] += 1
        for (eff, rep) in rows("SELECT l.effective_on, l.reported_on FROM ad_limits l JOIN case_scopes s USING(scope_id) WHERE s.case_id=?", cid):
            c[f"limit reported {'<=' if rep <= a else '>'} as_of, effective {'<=' if eff <= a else '>'} as_of"] += 1
            if rep <= a < eff <= r["decision_deadline"]:
                c["limit visible, effective after as_of but by deadline"] += 1
    print(f"delivery_date vs as_of + ad_limit dates: {dict(c)}")

    show("pending rows: settles_on set => count/numerator NULL (schema CHECK). outcome rows with settles_on",
         "SELECT count(*), sum(count IS NULL) FROM outcome_reports WHERE settles_on IS NOT NULL")
    show("secondary rows with settles_on / with NULL numerator / NULL numerator and no settles_on",
         "SELECT sum(settles_on IS NOT NULL), sum(numerator IS NULL), sum(numerator IS NULL AND settles_on IS NULL) FROM secondary_reports")
    show("outcome rows with NULL count and no settles_on", "SELECT count(*) FROM outcome_reports WHERE count IS NULL AND settles_on IS NULL")
    # does every pending secondary row get a later valued snapshot dated exactly settles_on?
    p = rows("""SELECT p.report_id, p.settles_on, (SELECT min(v.reported_on) FROM secondary_reports v WHERE v.delivery_id=p.delivery_id
                AND v.metric=p.metric AND v.numerator IS NOT NULL AND v.reported_on>p.reported_on) FROM secondary_reports p WHERE p.settles_on IS NOT NULL""")
    cc = collections.Counter("no later value" if v is None else "value on settles_on" if v == s else "value later than settles_on" if v > s else "value before settles_on" for _, s, v in p)
    print(f"pending secondary rows -> next valued snapshot: {dict(cc)}")
    p = rows("""SELECT p.settles_on, (SELECT min(v.reported_on) FROM outcome_reports v WHERE v.delivery_id=p.delivery_id
                AND v.event=p.event AND v.count IS NOT NULL AND v.reported_on>p.reported_on) FROM outcome_reports p WHERE p.settles_on IS NOT NULL""")
    cc = collections.Counter("no later value" if v is None else "value on settles_on" if v == s else "value later than settles_on" if v > s else "value before settles_on" for s, v in p)
    print(f"pending outcome rows -> next valued snapshot: {dict(cc)}")
    show("secondary snapshots per (delivery,metric)", "SELECT n,count(*) FROM (SELECT delivery_id,metric,count(*) n FROM secondary_reports GROUP BY 1,2) GROUP BY 1")
    show("outcome snapshots per (delivery,event)", "SELECT n,count(*) FROM (SELECT delivery_id,event,count(*) n FROM outcome_reports GROUP BY 1,2) GROUP BY 1")
    show("outcome multi-snapshot series whose count changes", """SELECT count(*) FROM (SELECT delivery_id,event FROM outcome_reports WHERE count IS NOT NULL
         GROUP BY 1,2 HAVING count(DISTINCT count)>1)""")
    show("examples of definitions on later replacing snapshots", """SELECT substr(measurement_definition,1,90), count(*) FROM outcome_reports o WHERE count IS NOT NULL AND EXISTS
         (SELECT 1 FROM outcome_reports e WHERE e.delivery_id=o.delivery_id AND e.event=o.event AND e.reported_on<o.reported_on) GROUP BY 1 ORDER BY 2 DESC LIMIT 6""")
    show("report_id order vs reported_on order disagree (secondary, same delivery+metric)", """SELECT count(*) FROM secondary_reports a JOIN secondary_reports b
         ON a.delivery_id=b.delivery_id AND a.metric=b.metric AND a.reported_on<b.reported_on
         AND CAST(substr(a.report_id,18) AS INT)>CAST(substr(b.report_id,18) AS INT)""")
    show("reported_on earlier than delivery_date (outcome)", "SELECT count(*) FROM outcome_reports o JOIN delivery_report d USING(delivery_id) WHERE o.reported_on<d.delivery_date")
    show("secondary valued before delivery_date + window_days (partial window?)",
         "SELECT count(*) FROM secondary_reports r JOIN delivery_report d USING(delivery_id) WHERE r.numerator IS NOT NULL AND r.reported_on < date(d.delivery_date, '+'||r.window_days||' days')")
    show("ad_limits: snapshots per (scope,ad)", "SELECT n,count(*) FROM (SELECT scope_id,ad_id,count(*) n FROM ad_limits GROUP BY 1,2) GROUP BY 1")
    show("ad_limits: effective_on vs reported_on", "SELECT sum(effective_on<reported_on), sum(effective_on=reported_on), sum(effective_on>reported_on) FROM ad_limits")

    for cid in ["case_01", "case_13"]:
        r = ALLREQ[cid]
        a, dl = r["as_of"], r["decision_deadline"]
        print(f"\n## {cid}: as_of={a} deadline={dl}")
        for sql, lab in [
            ("SELECT r.report_id, r.delivery_id, d.ad_id, s.scope_id, s.eligible, r.numerator, r.denominator, r.reported_on, r.settles_on FROM secondary_reports r JOIN delivery_report d USING(delivery_id) JOIN case_scopes s ON s.scope_id=d.scope_id WHERE s.case_id=? ORDER BY d.delivery_id, r.reported_on", "secondary"),
            ("SELECT l.limit_id, l.scope_id, l.ad_id, l.max_spend_usd, l.remaining_capacity, l.effective_on, l.reported_on FROM ad_limits l JOIN case_scopes s USING(scope_id) WHERE s.case_id=?", "ad_limits"),
        ]:
            for row in rows(sql, cid):
                rep = row[7] if lab == "secondary" else row[6]
                settles = row[8] if lab == "secondary" else None
                tag = "INVISIBLE (reported after as_of)" if rep > a else (
                    f"PENDING, settles {settles} ({'by' if settles <= dl else 'after'} deadline)" if settles else "visible")
                print(f"  {lab}: {row} -> {tag}")
        cited = {x["source_id"] for x in json.loads(SOUT[cid]["evidence_refs_json"])}
        fut = {rid for (rid,) in rows("SELECT r.report_id FROM secondary_reports r JOIN delivery_report d USING(delivery_id) JOIN case_scopes s ON s.scope_id=d.scope_id WHERE s.case_id=? AND r.reported_on>?", cid, a)}
        fut |= {rid for (rid,) in rows("SELECT o.report_id FROM outcome_reports o JOIN delivery_report d USING(delivery_id) JOIN case_scopes s ON s.scope_id=d.scope_id WHERE s.case_id=? AND o.reported_on>?", cid, a)}
        cited_sec = sorted(x for x in cited if x.startswith("secondary-report_"))
        print(f"  secondary reports cited by the sample: {cited_sec}")
        print(f"  sample cites a post-as_of record? {sorted(cited & fut) or 'no'}; post-as_of records: {sorted(fut)}")
        mets = json.loads(SOUT[cid]["decision_metrics_json"])
        print("  sample secondary statuses:", [(m["ad_variant_id"], m["scope"]["scope_id"], m["secondary"]["value"], m["secondary"]["status"]) for m in mets])

    # sample-wide test: recompute secondary with each cutoff rule and compare to sample values
    h("2b. CUTOFF RULE TESTED ON ALL 37 SAMPLES (secondary value per ad x scope)")
    for rule, op in [("reported_on <= as_of", "<="), ("reported_on < as_of", "<"), ("no cutoff", None)]:
        ok = tot = 0
        for cid, out in SOUT.items():
            a = SREQ[cid]["as_of"]
            for m in json.loads(out["decision_metrics_json"]):
                tot += 1
                ad, sc = m["ad_variant_id"], m["scope"]["scope_id"]
                cut = f"AND r.reported_on {op} ?" if op else ""
                args = (sc, ad, a) if op else (sc, ad)
                snaps = rows(f"""SELECT r.delivery_id, r.numerator, r.denominator, r.reported_on FROM secondary_reports r JOIN delivery_report d USING(delivery_id)
                     WHERE d.scope_id=? AND d.ad_id=? {cut} ORDER BY r.reported_on""", *args)
                latest = {}
                for did, n, dnm, _ in snaps:
                    latest[did] = (n, dnm)
                vals = list(latest.values())
                if not vals or any(n is None for n, _ in vals):
                    mine = None
                else:
                    mine = round(100 * sum(n for n, _ in vals) / sum(d for _, d in vals), 2)
                ok += mine == m["secondary"]["value"]
        print(f"  {rule}: {ok}/{tot} sample secondary values reproduced")


# ---------------------------------------------------------------- 3. events
def events():
    h("3. OUTCOME EVENTS VS success_event")
    c = collections.Counter()
    for cid, r in ALLREQ.items():
        evs = {e for (e,) in rows("SELECT DISTINCT o.event FROM outcome_reports o JOIN delivery_report d USING(delivery_id) JOIN case_scopes s ON s.scope_id=d.scope_id WHERE s.case_id=? AND o.stage='outcome'", cid)}
        c["success_event is the only outcome-stage event" if evs == {r["success_event"]} else f"other: {sorted(evs)} vs {r['success_event']}"] += 1
    for k, v in c.items():
        print(f"  {v} cases: {k}")
    sev = collections.defaultdict(set)
    for r in ALLREQ.values():
        sev[r["campaign_id"]].add(r["success_event"])
    print(f"  campaigns with >1 success_event across requests: {[k for k, v in sev.items() if len(v) > 1]}")
    show("stage x row count x distinct events", "SELECT stage, count(*), count(DISTINCT event) FROM outcome_reports GROUP BY 1")
    show("funnel events across all campaigns (rows, campaigns)",
         "SELECT o.event, count(*), count(DISTINCT a.campaign_id) FROM outcome_reports o JOIN delivery_report d USING(delivery_id) JOIN ads a USING(ad_id) WHERE o.stage='funnel' GROUP BY 1 ORDER BY 3 DESC, 2 DESC LIMIT 14")
    show("rows with measurement_definition: stage x ad_source",
         "SELECT o.stage, a.ad_source, count(*) FROM outcome_reports o JOIN delivery_report d USING(delivery_id) JOIN ads a USING(ad_id) WHERE measurement_definition IS NOT NULL GROUP BY 1,2")
    defs = rows("""SELECT o.report_id, o.stage, o.event, a.ad_source, o.measurement_definition FROM outcome_reports o
                   JOIN delivery_report d USING(delivery_id) JOIN ads a USING(ad_id) WHERE measurement_definition IS NOT NULL""")
    print(f"  total rows with a definition: {len(defs)}, distinct texts: {len({d[4] for d in defs})}")
    kinds = [
        ("planning deck attribution (not a measured outcome)", r"^Planning deck"),
        ("dashboard placeholder", r"Dashboard placeholder"),
        ("partial export / partial day", r"partial export|first six hours|only the first"),
        ("pooled across placements", r"[Pp]ooled"),
        ("final / reconciled outcome", r"Final (unique qualifying|attributed outcome)"),
        ("signed review replacing snapshot", r"Signed review replacing"),
        ("plain event definition (peer style)", r"campaign outcome\.|^A |^An |^One |^The first|^A merchant"),
    ]
    kc = collections.Counter()
    for d in defs:
        for name, rx in kinds:
            if re.search(rx, d[4]):
                kc[(d[3], d[1], name)] += 1
                break
        else:
            kc[(d[3], d[1], "other: " + d[4][:70])] += 1
    for k, v in sorted(kc.items(), key=lambda x: -x[1]):
        print(f"  {v:4} {k}")

    print("\n-- peer outcome rows: event and definition vs the client success event (name match is not enough)")
    for camp, brand, ev, cnt, rep, md in rows("""SELECT a.campaign_id, a.brand, o.event, count(*), min(o.reported_on), min(o.measurement_definition) FROM outcome_reports o
            JOIN delivery_report d USING(delivery_id) JOIN ads a USING(ad_id) WHERE a.ad_source='peer' AND o.stage='outcome' GROUP BY 1,2,3"""):
        sev_ = sorted({r["success_event"] for r in ALLREQ.values() if r["campaign_id"] == camp})
        print(f"  {camp} {brand}: {ev} ({cnt} rows) same name as client={ev in sev_} :: {md[:95]}")


# ---------------------------------------------------------------- 4. caps
def caps():
    h("4. ELIGIBILITY AND SPEND CAPS")
    show("client scopes: eligible x max_spend NULL/0/>0",
         "SELECT eligible, CASE WHEN max_spend_usd IS NULL THEN 'NULL' WHEN max_spend_usd=0 THEN '0' ELSE '>0' END, count(*) FROM case_scopes WHERE case_id IS NOT NULL GROUP BY 1,2")
    show("ad_limits: max_spend NULL/0/>0 x remaining_capacity NULL/set",
         "SELECT CASE WHEN max_spend_usd IS NULL THEN 'NULL' WHEN max_spend_usd=0 THEN '0' ELSE '>0' END, remaining_capacity IS NULL, count(*) FROM ad_limits GROUP BY 1,2")
    show("ad_limits reason texts, most common prefixes", "SELECT substr(reason,1,70), count(*) FROM ad_limits GROUP BY 1 ORDER BY 2 DESC LIMIT 12")
    show("ad_limits with remaining_capacity: reasons", "SELECT substr(reason,1,110), count(*) FROM ad_limits WHERE remaining_capacity IS NOT NULL GROUP BY 1 ORDER BY 2 DESC LIMIT 6")
    show("ad_limits with max_spend 0: reasons", "SELECT substr(reason,1,110) FROM ad_limits WHERE max_spend_usd=0 LIMIT 6")

    # what samples do with each scope class
    c = collections.Counter()
    alloc_vs_cap = collections.Counter()
    for cid, out in SOUT.items():
        a = SREQ[cid]["as_of"]
        allocs = json.loads(out["allocations_json"])
        funded = collections.defaultdict(float)
        for x in allocs:
            funded[x["scope"]["scope_id"]] += x["allocation_usd"]
        for sid, el, ms in rows("SELECT scope_id, eligible, max_spend_usd FROM case_scopes WHERE case_id=?", cid):
            cls = f"eligible={el}, max_spend={'NULL' if ms is None else '0' if ms == 0 else '>0'}"
            c[(cls, "funded" if funded.get(sid) else "not funded")] += 1
            if ms is not None and funded.get(sid):
                alloc_vs_cap["scope total == scope cap" if funded[sid] == ms else "scope total < scope cap" if funded[sid] < ms else "OVER cap"] += 1
        for x in allocs:
            sid, ad = x["scope"]["scope_id"], x["ad_variant_id"]
            lim = rows("SELECT max_spend_usd, remaining_capacity, effective_on, reported_on FROM ad_limits WHERE scope_id=? AND ad_id=? AND reported_on<=? ORDER BY reported_on DESC", sid, ad, a)
            if lim and lim[0][0] is not None:
                alloc_vs_cap["alloc == latest visible ad_limit.max_spend" if x["allocation_usd"] == lim[0][0] else
                             "alloc < ad_limit" if x["allocation_usd"] < lim[0][0] else "alloc > ad_limit"] += 1
    print("-- samples: scope class x funded")
    for k, v in sorted(c.items()):
        print(f"   {v:3} {k}")
    print(f"-- samples: allocation vs caps {dict(alloc_vs_cap)}")
    rc = rows("""SELECT l.limit_id, s.case_id, l.scope_id, l.ad_id, l.max_spend_usd, l.remaining_capacity, l.reported_on FROM ad_limits l JOIN case_scopes s USING(scope_id)
                 WHERE l.remaining_capacity IS NOT NULL AND s.case_id IN (%s)""" % ",".join("?" * len(SREQ)), *SREQ)
    print("-- sample ad_limits with remaining_capacity and what the sample allocated")
    for lid, cid, sid, ad, ms, rcap, rep in rc:
        al = [x["allocation_usd"] for x in json.loads(SOUT[cid]["allocations_json"]) if x["ad_variant_id"] == ad and x["scope"]["scope_id"] == sid]
        print(f"   {lid} {cid} {sid} {ad} max_spend={ms} remaining_capacity={rcap} reported={rep} as_of={SREQ[cid]['as_of']} -> allocated {al}")


# ---------------------------------------------------------------- 5. worked samples
def latest(table, key_col, did, key, a):
    val = "count" if table == "outcome_reports" else "numerator, denominator"
    r = rows(f"SELECT report_id, {val}, reported_on, settles_on FROM {table} WHERE delivery_id=? AND {key_col}=? AND reported_on<=? ORDER BY reported_on DESC LIMIT 1", did, key, a)
    return r[0] if r else None


def pair_metrics(cid):
    r = ALLREQ[cid]
    a = r["as_of"]
    out = []
    for sid, el, ms in rows("SELECT scope_id, eligible, max_spend_usd FROM case_scopes WHERE case_id=? ORDER BY scope_id", cid):
        for (ad,) in rows("SELECT DISTINCT ad_id FROM delivery_report WHERE scope_id=?", sid):
            dels = rows("SELECT delivery_id, spend_usd FROM delivery_report WHERE scope_id=? AND ad_id=?", sid, ad)
            spend = sum(s for _, s in dels)
            outs = [latest("outcome_reports", "event", d, r["success_event"], a) for d, _ in dels]
            secs = [latest("secondary_reports", "metric", d, r["secondary_metric"], a) for d, _ in dels]
            n = None if any(o is None or o[1] is None for o in outs) else sum(o[1] for o in outs)
            pend = any(s is None or s[1] is None for s in secs)
            rate = None if pend else round(100 * sum(s[1] for s in secs) / sum(s[2] for s in secs), 2)
            lim = rows("SELECT limit_id, max_spend_usd, remaining_capacity FROM ad_limits WHERE scope_id=? AND ad_id=? AND reported_on<=? ORDER BY reported_on DESC LIMIT 1", sid, ad, a)
            out.append(dict(scope=sid, eligible=el, scope_cap=ms, ad=ad, spend=spend, outcomes=n, rate=rate,
                            sec=[(s[0], s[1], s[2], s[4]) for s in secs if s], out_ids=[o[0] for o in outs if o],
                            ad_limit=lim[0] if lim else None))
    return out


def sample_metrics(cid):
    return {(m["ad_variant_id"], m["scope"]["scope_id"]): m for m in json.loads(SOUT[cid]["decision_metrics_json"])}


def worked():
    h("5. WORKED SAMPLES REPRODUCED")
    for cid in ["case_01", "case_12", "case_03"]:
        r = ALLREQ[cid]
        lim, obj = float(r["secondary_limit_pct"]), r["objective"]
        val = float(r["outcome_value_usd"] or 0)
        print(f"\n## {cid} objective={obj} budget={r['budget_usd']} limit {r['secondary_operator']} {lim}% outcome_value_usd={r['outcome_value_usd'] or '-'}")
        sm = sample_metrics(cid)
        for p in pair_metrics(cid):
            if not p["eligible"]:
                print(f"  [ineligible] {p['scope']} {p['ad']}: spend {p['spend']} outcomes {p['outcomes']} rate {p['rate']} (excluded from sample metrics: {(p['ad'], p['scope']) not in sm})")
                continue
            if obj == "cost_per_outcome":
                prim = round(p["spend"] / p["outcomes"], 2) if p["outcomes"] else None
            elif obj == "net_value":
                prim = round(p["outcomes"] * val - p["spend"], 2)
            else:
                prim = p["outcomes"]
            passes = None if p["rate"] is None else p["rate"] <= lim
            s = sm.get((p["ad"], p["scope"]))
            sp, ss = (s["primary"]["value"], s["secondary"]["value"]) if s else ("-", "-")
            extra = f" per$={round(prim / p['spend'], 2)}" if obj == "net_value" else ""
            print(f"  {p['scope']} cap={p['scope_cap']} {p['ad']}: spend={p['spend']} outcomes={p['outcomes']} primary={prim}{extra} "
                  f"secondary={p['rate']} pass={passes} | sample primary={sp} secondary={ss} | ad_limit={p['ad_limit']} sec={p['sec']}")
        print(f"  sample allocations: {SOUT[cid]['allocations_json']}  unallocated={SOUT[cid]['unallocated_budget_usd']}")

    # case_03 tolerance arithmetic
    r = ALLREQ["case_03"]
    lim = float(r["secondary_limit_pct"])
    ps = [p for p in pair_metrics("case_03") if p["eligible"] and p["scope"] == "scope_76"]
    top = max(ps, key=lambda p: p["outcomes"] or -1)
    den = top["sec"][0][2]
    print(f"\n  case_03 Chicago top creative by outcomes: {top['ad']} ({top['outcomes']}). reviewed cohort={den}, "
          f"max late tolerated = floor({lim}% x {den}) = {math.floor(lim / 100 * den)}; observed {top['sec'][0][1]}")

    h("5b. INCENTIVE COST")
    print(f"samples with incentive_cost_usd: {[c for c, r in SREQ.items() if r['incentive_cost_usd']]}")
    inc = [c for c, r in REQ.items() if r["incentive_cost_usd"]]
    print(f"scored with incentive_cost_usd: {len(inc)} {inc}")
    print(f"  of those, outcome_value_usd set: {[c for c in inc if REQ[c]['outcome_value_usd']]}; objective: {collections.Counter(REQ[c]['objective'] for c in inc)}")
    rule = "subtract the per-order incentive in this request"
    print(f"  question text states the formula ('{rule}'): {sum(rule in REQ[c]['question'] for c in inc)}/{len(inc)}")
    for cid in inc[:2]:
        r = REQ[cid]
        a, incv = r["as_of"], float(r["incentive_cost_usd"])
        print(f"\n  {cid} as_of={a} incentive={incv} limit<={r['secondary_limit_pct']}")
        for p in pair_metrics(cid):
            if not p["eligible"]:
                continue
            terms = rows("SELECT limit_id, max_spend_usd, reported_on, reason FROM ad_limits WHERE scope_id=? AND ad_id=? ORDER BY reported_on", p["scope"], p["ad"])
            for lid, price, rep, reason in terms:
                m = re.search(r"[Cc]ontribution (?:is )?\$([\d.]+)", reason)
                contrib = float(m.group(1)) if m else None
                usable = rep <= a and "Not approved" not in reason
                proj = math.floor(price * p["outcomes"] / p["spend"]) if p["outcomes"] else None
                net = round(proj * (contrib - incv) - price, 2) if (proj is not None and contrib) else None
                print(f"    {p['ad']} {lid} reported={rep} usable={usable} price={price} contrib={contrib} hist={p['outcomes']}/{p['spend']} "
                      f"-> projected=floor({price}*{p['outcomes']}/{p['spend']})={proj}, net=proj*(contrib-incentive)-price={net}; rate={p['rate']}")


# ---------------------------------------------------------------- 6. families
FAMILIES = [  # ordered: the first match is the family; any-match counts show overlap
    ("A/B report review", r"Review the A/B report"),
    ("peer reference-extract benchmark", r"reference extract|Can we use .{2,30} to set an? "),
    ("credits a single creative edit", r"credits a single creative edit"),
    ("planning deck credits one creative", r"performance deck credits|planning deck"),
    ("full-budget reservations / signed contribution (net value)", r"full-budget alternatives|signed contribution terms|signed (per-order|basket|whole-order|per-basket) contribution"),
    ("signed blocks / projected outcomes (no partial blocks)", r"complete block|fixed booking options|No partial blocks"),
    ("client has $N left + shared cap snapshots", r"The client has \$[\d,.]+ left|shared cap"),
    ("commit the last $N today: require at least N confirmed outcomes", r"[Rr]equire at least \d+ confirmed"),
    ("new creative brief from own + peer ads", r"brief for one new|new still-image ad"),
    ("dashboard result vs signed reconciliation", r"signed seven-day reconciliation|newer result than"),
    ("language / translation comparison", r"Telugu|Spanish|translation|approved language"),
    ("test priced with quote/fees and a result date", r"quote|production note|price the test|[Pp]rice the .{0,30}experiment|separate test slot|report by|settle by|result by|result deadline"),
    ("placement review / creative must match handoff (what stays visible)",
     r"placement review|keep visible|must be displayed|clearance|handoff|placement note|placement approval|sign-off|signed render|inventory note|artwork|visual cue|survive a refresh|carry over|should stay|address visible|signed creative|playback window|inventory-approved|actual (clips|footage|art|shoe|product image|delivered)"),
    ("funnel vs outcome disagreement", r"The client asks why .* disagree"),
    ("disappointing launch / settled count of zero", r"disappointing launch|settled count of zero"),
    ("which breakdown matters (delivery dimensions)", r"which breakdown matters"),
    ("additional spend before operating cutoff", r"additional spend can we actually use"),
    ("split budget across approved markets + draft test", r"How should we split"),
    ("which creative earns the next $N", r"Which creative earns the next"),
    ("audited minimum share (>= secondary)", r"minimum share|audited rate must be at least"),
    ("reconstruct an arm readout / assignment audit", r"assigned-arm|assignment audit|eligibility audit|[Rr]econstruct|delivery blocks|different assignment"),
    ("completed comparison, other wording", r"completed (comparison|trial|test)|readout|finished A/B"),
]


def families():
    h("6. QUESTION FAMILIES (500 scored requests; first matching rule wins, then all-rule overlap)")
    first = collections.Counter()
    overlap = collections.Counter()
    ex = {}
    unmatched = []
    for cid, r in REQ.items():
        q = r["question"]
        hits = [name for name, rx in FAMILIES if re.search(rx, q)]
        for x in hits:
            overlap[x] += 1
        if hits:
            first[hits[0]] += 1
            ex.setdefault(hits[0], cid)
        else:
            unmatched.append(cid)
    for name, _ in FAMILIES:
        print(f"  {first[name]:4} first-match | {overlap[name]:4} any-match | {name}  e.g. {ex.get(name, '-')}")
    print(f"  {len(unmatched):4} unmatched: {unmatched}")
    print(f"  objectives: {dict(collections.Counter(r['objective'] for r in REQ.values()))}")
    print(f"  secondary operators: {dict(collections.Counter(r['secondary_operator'] for r in REQ.values()))}")
    print(f"  outcome_value_usd set: {sum(bool(r['outcome_value_usd']) for r in REQ.values())}; incentive set: {sum(bool(r['incentive_cost_usd']) for r in REQ.values())}")
    tmpl = collections.Counter(" ".join(re.sub(r"[$\d][\d,.]*", "N", r["question"]).split()[:7]) for r in REQ.values())
    print(f"  distinct 7-word openings: {len(tmpl)}; openings used once or twice: {sum(1 for v in tmpl.values() if v <= 2)}")
    sf = collections.Counter(next((n for n, rx in FAMILIES if re.search(rx, r["question"])), "unmatched") for r in SREQ.values())
    print(f"  the 37 samples under the same rules: {dict(sf)}")
    dup = collections.Counter(r["question"] for r in REQ.values())
    print(f"  scored questions whose exact text appears more than once: {sum(v for v in dup.values() if v > 1)} rows in {sum(1 for v in dup.values() if v > 1)} texts")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    tables_and_joins()
    dates()
    events()
    caps()
    worked()
    families()
