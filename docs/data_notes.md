# Data notes

Everything here was checked read-only by `code/scripts/explore_data.py`. It opens each SQLite file with `mode=ro` and only runs SELECTs. Run it with `py -I code/scripts/explore_data.py`. Section numbers below match the script's output headings. "Samples" means the 37 rows of `sample_marketing_requests.csv` / `sample_output.csv`. "Scored" means the 500 rows of `marketing_requests.csv`.

## 1. Tables and joins

| Table | Rows | Key columns |
| --- | ---: | --- |
| case_scopes | 1,239 | scope_id, case_id, country, region, audience, platform, channel, device, os, language, age_band, eligible, max_spend_usd |
| delivery_report | 2,155 | delivery_id, scope_id, ad_id, delivery_date, impressions, clicks, interactions, video_starts, spend_usd |
| outcome_reports | 4,571 | report_id, delivery_id, event, stage, count, reported_on, settles_on, measurement_definition |
| secondary_reports | 2,193 | report_id, delivery_id, metric, numerator, denominator, window_days, reported_on, settles_on |
| ab_tests | 210 | comparison_id, arm_id, delivery_id, assignment_method, changed_element, held_fixed, reported_on |
| video_segment_metrics | 594 | segment_report_id, delivery_id, segment_start_ms, segment_end_ms, playbacks_at_start, playbacks_at_end, cta_clicks, reported_on |
| ads | 221 | ad_id, campaign_id, ad_copy, cta, media_path, ad_source, brand |
| ad_limits | 792 | limit_id, scope_id, ad_id, max_spend_usd, remaining_capacity, effective_on, reported_on, reason |

**Your reading is right for client data, with one correction for peers.**

- Confirmed: `case_scopes.case_id → scope_id → delivery_report (scope_id) → delivery_id`. Then `outcome_reports`, `secondary_reports`, `video_segment_metrics` and `ab_tests` join by `delivery_id`. `ads` joins by `ad_id`, and `ad_limits` by `(scope_id, ad_id)`. There are 0 orphans on every one of these joins. Every `ad_limits` pair has a delivery. No `ad_limits` row sits on a peer scope.
- Correction: **peer scopes have `case_id = NULL`**. That's 45 scopes, and the schema CHECK forces `eligible` and `max_spend_usd` to NULL as well. All 45 peer deliveries sit in these scopes and all use `ad_source='peer'` ads. So a request cannot reach peer rows through `case_scopes.case_id`. The only link is `ads.campaign_id`: each of the 14 peer ads is filed under the client campaign it benchmarks (for example, Dunkin' under campaign_03 Starbucks). In practice, questions name the peer delivery directly ("Use delivery_1977 as the reference extract").
- Scopes are per case. 537 cases (500 scored and 37 samples) each have 1–4 scopes, 2.22 on average. No scope is shared between cases, so the same city appears as a different scope_id in every case. Every client delivery's ad belongs to the request's own campaign (0 mismatches).
- 10 (scope, ad) pairs have two deliveries. Metrics must be pooled per pair, not taken per delivery.
- 3 client scopes have no delivery.
- `ads.media_path` is empty for 8 ads. For 6 ads (carousels) it holds several newline-separated paths. All 240 referenced files exist on disk.
- Peer deliveries carry 28 secondary reports.

## 2. Dates and `as_of`

Rows dated relative to each case's `as_of`, using the case's own client deliveries:

| Field | before | on as_of | after |
| --- | ---: | ---: | ---: |
| outcome_reports.reported_on | 4,327 | 100 | 54 |
| secondary_reports.reported_on | 2,024 | 70 | 71 |
| ab_tests.reported_on | 172 | 38 | 0 |
| video_segment_metrics.reported_on | 594 | 0 | 0 |
| delivery_report.delivery_date | 2,110 | 0 | 0 |

**Hypothesis: a record is usable only if `reported_on ≤ as_of`. Proven.**

- Recomputing every sample secondary value (270 ad×scope rows) gives 270/270 matches with `reported_on <= as_of`, 264/270 with `<`, and 210/270 with no cutoff. The cutoff is inclusive.
- `delivery_date` never reaches `as_of`, so it can't act as the cutoff. It only tells you when the ad ran.
- case_01: `secondary-report_05` (Seattle text, 0/28 uninstalls, reported 06-08) exists after `as_of` 06-05. The sample treats that metric as pending and doesn't cite it. With no cutoff it would wrongly show a pass.
- case_13: `secondary-report_227` (Northeast ad_56, 3/9 = 33%, reported 01-20) is past `as_of` 01-19. The sample reports it as pending. With hindsight it would fail. The sample cites only pre-cutoff records.

**Hypothesis: a value whose `settles_on` is after `as_of` counts as pending. True, but the mechanism is stricter than stated.**

- A schema CHECK forces `count`/`numerator` to be NULL whenever `settles_on` is set. A pending row never carries a value, and every NULL value has a `settles_on` (0 exceptions in both tables).
- The settled value arrives as a **new row** with a later `reported_on`:
  - Secondary: 61 of 77 pending rows get a value dated exactly on `settles_on`, 9 later than that, and 7 never get one.
  - Outcome: 22 of 62 on `settles_on` and 40 later.
- Rule: take the latest snapshot with `reported_on ≤ as_of`. If its value is NULL, the metric is pending and `settles_on` is the expected date.
- The `settles_on` vs `decision_deadline` comparison is what the samples' rationales lean on:
  - case_01: Seattle text settles 06-08, after the 06-07 deadline, so "cannot change today's booking".
  - case_13: Northeast ad_56 settles 01-20, by the 01-22 deadline, so it's "the candidate to revisit". The West Coast rows settle 01-23, after the deadline.
- Latest snapshot, not first: case_13 delivery_211 has two pending snapshots. The sample cites `secondary-report_235` (reported 01-19), not `_236` (01-18). **report_id order does not follow date order** in 4 secondary pairs, so sort by `reported_on`.
- 105 outcome series change their count between snapshots. Later rows are labelled "Final unique qualifying outcomes after reconciliation", "Final attributed outcome…" (60 each) or "Signed review replacing the cumulative snapshot" (44 rows across both). Counts usually go down; for example, case_59 delivery_831 falls from 220 to 120.

**ad_limits dates.**

- 194 of 424 (scope, ad) pairs have more than one limit row: 230 have 1, 20 have 2 and 174 have 3.
- `effective_on` is never before `reported_on`. It is equal in 724 rows and later in 68.
- Across cases: 608 limits are reported and effective by `as_of`, 68 are visible but effective after `as_of`, and 116 are reported after `as_of`.
- The `reason` text labels the decoys: "Next booking proposal…", "Next allocation window…", "Earlier provisional…", "Not approved for the current booking".

`partial_window`: no secondary row has a value reported before `delivery_date + window_days` (0 rows), and no sample uses that status. The status remains defined only by your ruling.

## 3. Outcome events vs `success_event`

- In all 537 cases the request's `success_event` is the **only** `stage='outcome'` event on the case's client deliveries. No campaign uses two success events. Matching on the event name is exact for client data.
- `stage='funnel'` covers upstream steps (clicks, sessions, installs, carts, bookings, 41 distinct events). It also includes two **decoy funnel events**:
  - `planning_deck_credited_outcomes` (34 rows, 17 campaigns): "This is a planning attribution. Confirm the served creative and qualifying count…"
  - `dashboard_display_count` (20 rows): "Dashboard placeholder. The signed qualifying outcome report controls the decision."
- Neither decoy should ever be the primary count.

**The 522 rows with `measurement_definition`.** There are 166 distinct texts: client funnel 186, client outcome 246, peer funnel 45, peer outcome 45.

| Kind | Rows | Use |
| --- | ---: | --- |
| Final / reconciled client outcome | 120 | Replaces the earlier snapshot of the same series |
| "Qualification review still open for this cohort." | 60 | All pending (count NULL, settles_on set): 60 of the 62 pending outcome rows |
| Signed review replacing cumulative snapshot | 44 | Later, lower count. Use the latest snapshot by as_of |
| Planning deck attribution | 34 | Funnel decoy |
| Dashboard placeholder | 20 | Funnel decoy |
| Partial export / partial-day denominators | 20 + 19 | Engagement rates on these are not full-window |
| Paid outbound clicks, with a 7-day reporting window | ~90 | Funnel. The window is printed in the text |
| Client oddities | 2 + 4 | Operational dashboard export (rolling 14-day submissions). "Signed seven-day reconciliation, one request per household". Both in the IKEA case_164/323 family |
| Peer funnel | 45 | "Tracked starts of the next step in the peer exercise", "All counted interactions, including clicks and reactions", clicks |
| Peer outcome | 45 | Plain definitions of the peer's own event |

**Comparability with the client.** Most peer definitions are not comparable with the client's success event. Two of them have the same event name, and neither is comparable as defined:

- **Dunkin'** `first_fulfilled_attributed_app_order` vs **Starbucks** (campaign_03). The name is the same, but Dunkin' counts "within 48 hours of the attributed new app install", and the Starbucks request counts any first order once a store fulfills it. **The window differs.**
- **Meesho** `first_paid_delivered_eligible_app_order` vs Flipkart (campaign_19). The name is the same, but Meesho counts "delivered to an eligible new shopper" with no ad-click attribution, while the client requires the order to follow an attributed ad click.
- The other peers count **different outcomes**:
  - Best Buy: Garmin unit fulfilled vs Target Apple units net of returns.
  - Lindt: paid gift order vs Cadbury confirmed free-gift claim.
  - Google Pixel: messaging demo completion vs Samsung retained Fold8 order.
  - Ford Pro UK: Ranger test drive or E-Transit enquiry vs Renault Kangoo attended drive.
  - New Balance: in-store footwear sale vs Nike retained online order.
  - Gong cha: mint drink pickup vs CHAGEE tiramisu drink.
  - Square: invoice / first payment vs Stripe test-mode checkout.
  - Anker: AeroClip vs JBL Soundgear Clips retained order.
- Most peers also have outcome rows prefixed "<Brand> campaign outcome." with a different count for the same event. The peer series are not internally clean either.
- 57 question references name a delivery. 17 are peer deliveries. **40 are client deliveries in the same case, in an ineligible scope.** One example is case_46 `delivery_1963`: ineligible US Eastern, only an `outbound_click` funnel row with a 7-day window and no outcome. A "past campaign report" reference extract is not necessarily a peer.

## 4. Eligibility and caps

Client scopes (1,194):

| eligible | max_spend_usd | Rows | Samples |
| --- | --- | ---: | --- |
| 0 | NULL | 468 | Never funded (0/60). Also left out of decision_metrics entirely |
| 1 | 0 | 29 | Never funded (0/9). Still reported in decision_metrics. case_03: "The Twin Cities buy has ended" |
| 1 | >0 | 617 | Funded in 57 of 59 sample scopes |
| 1 | NULL | 80 | None in the samples. Eligible, no scope-level cap. Treat as "no scope cap stated" (the budget and ad limits still bind). This is my inference: no sample tests it |

- `eligible = 0` means "not bookable": evidence may be shown in the narrative, but not funded or put in decision metrics. The ineligible scopes often look best. In case_12 the ineligible pairs show 19–27 outcomes against 8–19 for eligible ones, and in case_03 scope_50 ad_08 has 26 outcomes and passes the late-rate limit at 3.7%. They are deliberate traps.
- `max_spend_usd = 0` on an eligible scope means "bookable in principle, no room left". Report its metrics and allocate $0.
- Funded sample scopes: the scope total equals the scope cap in 45 and is below it in 12 (budget ran out or an ad limit bound).

**ad_limits.**

- `max_spend_usd` is a dollar cap for one ad in one scope. It is set on all 792 rows, and 0 on 21.
- `remaining_capacity` is a count of outcomes or units that operations can still fulfil ("stock", "worker slots", "dealer appointments"). It is set on 18 rows.
- Some `max_spend_usd = 0` rows block a creative rather than a budget: "The creative names the other market's parlour."
- In case_01 both apply to `ad-limit_01` (Boston text): $55 and capacity 12. 12 × $9 per order = $108 > $55, so the dollar cap binds and the sample books $55.
- In the samples, every allocation on a pair with a visible ad limit equals that limit's `max_spend_usd` (6/6). The pair cap is `min(scope cap, latest visible ad_limit.max_spend_usd)`.
- `reason` is free text that sometimes carries **numbers the decision needs**: signed contribution per order ("Contribution is $9.20 per qualifying order… before the per-order incentive"), creative clearance, or "Not approved for the current booking". It has to be read, not just the numeric columns.

## 5. Worked samples reproduced

### case_01: cost per outcome, uninstall limit ≤ 10%, budget $180

| Pair | Spend | Outcomes | $/outcome (ours / sample) | Uninstall (ours / sample) | Pass |
| --- | ---: | ---: | --- | --- | --- |
| Boston video ad_13 / scope_110 | 72 | 12 | 6.00 / 6.0 | 3/25 = 12.00 / 12.0 | **no** |
| Boston text ad_12 / scope_110 | 72 | 8 | 9.00 / 9.0 | 1/25 = 4.00 / 4.0 | yes |
| Seattle video ad_13 / scope_29 | 90 | 15 | 6.00 / 6.0 | 1/30 = 3.33 / 3.33 | yes |
| Seattle text ad_12 / scope_29 | 90 | 9 | 10.00 / 10.0 | pending, settles 06-08 | null |

- Allocation: Boston video fails the limit. Boston text is capped by `ad-limit_01` at $55, inside the $70 scope cap. Seattle video gets the full $110 scope cap. 55 + 110 = 165, so **$15 is left over**: Boston's remaining $15 has no passing ad that can take it.
- Matches the sample exactly: allocations ad_12/scope_110 $55 and ad_13/scope_29 $110, unallocated 15.
- The completed comparison is ab-test_01 (arm_01 = delivery_01 video, arm_02 = delivery_02 text, reported 06-03 ≤ as_of).

### case_12: net value, outcome_value_usd = 26, return limit ≤ 13%, budget $125

Net value = qualifying outcomes × 26 − spend. Per dollar = net ÷ spend.

| Pair | Spend | Outcomes | Net (ours / sample) | Net per $ | Return rate | Pass |
| --- | ---: | ---: | --- | ---: | --- | --- |
| ad_51 / scope_46 Northeast | 58 | 19 | 436 / 436.0 | 7.52 | 17.39 | no |
| ad_53 / scope_46 | 73 | 16 | 343 / 343.0 | **4.70** | 5.88 | yes |
| ad_50 / scope_46 | 58 | 8 | 150 / 150.0 | 2.59 | 11.11 | yes |
| ad_52 / scope_46 | 80 | 12 | 232 / 232.0 | 2.90 | pending | null |
| ad_51 / scope_101 Midwest | 76 | 18 | 392 / 392.0 | 5.16 | 18.18 | no |
| ad_53 / scope_101 | 61 | 15 | 329 / 329.0 | **5.39** | 6.25 | yes |
| ad_52 / scope_101 | 72 | 13 | 266 / 266.0 | 3.69 | pending | null |
| ad_50 / scope_101 | 76 | 8 | 132 / 132.0 | 1.74 | 11.11 | yes |

- The best passing ad is ad_53 in both scopes. Book in order of net per dollar: Midwest first (5.39) up to its $75 cap, then Northeast (4.70) with the remaining $50 of its $89 cap. Unallocated is 0.
- This matches the sample's allocations and its rationale ("$5.39 versus $4.70") exactly.
- ad_51 has the higher per-dollar value but fails returns.
- The 8 ineligible pairs (scope_41, scope_102) all show more outcomes and are excluded.

### case_03: max confirmed outcomes, late-fulfilment limit ≤ 6%, budget $185

| Pair | Outcomes | Late rate | Pass |
| --- | ---: | --- | --- |
| Chicago (scope_76, cap $73) ad_08 | 19 | 4/23 = 17.39 | no |
| ad_06 | 15 | 1/24 = 4.17 | **yes** |
| ad_11 | 13 | pending (settles 12-12) | null |
| ad_09 | 9 | 1/10 = 10.00 | no |
| ad_07 | 5 | 1/6 = 16.67 | no |
| Twin Cities (scope_115, **cap $0**): ad_08 / 06 / 11 / 09 / 07 | 17 / 14 / 11 / 8 / 6 | 19.05 / 6.67 / pending / 11.11 / 14.29 | none fundable |

- The Chicago creative with the most units is ad_08. Its reviewed cohort is 23, so the most late orders it could tolerate is floor(6% × 23) = floor(1.38) = **1**. It logged 4.
- Book ad_06 Chicago $73. Twin Cities is eligible but capped at $0, so it gets nothing. Unallocated = 185 − 73 = **112**.
- All values match the sample, including the $0 scope that still appears in decision_metrics.
- Note ad_06 in Twin Cities: 1/15 = 6.67% fails a 6% limit by a single order.

### incentive_cost_usd

- **No sample uses it.** All 37 have it blank.
- 10 scored cases set it: case_59, 145, 245, 282, 291, 343, 346, 470, 518 and 626. All are `net_value` with `outcome_value_usd` blank.
- All 10 questions spell out the formula: "project whole qualifying outcomes by multiplying its reservation price by historical outcomes per historical ad dollar and rounding down. Use the signed contribution per qualifying order before incentives, subtract the per-order incentive in this request, then subtract the reservation price from total contribution."
- The per-order contribution is not in a column. It sits in `ad_limits.reason` of the visible signed row. So:

  `projected = floor(price × outcomes / spend)`, and `net = projected × (contribution − incentive_cost_usd) − price`

- **Unverified against any worked answer.** Applied as written:

| Case | Ad | Projected outcomes | Contribution | Net | Rate vs limit | Notes |
| --- | --- | --- | ---: | ---: | --- | --- |
| case_59 (incentive 0.55, price $135) | ad_101 | floor(135×160/1024.2) = 21 | 9.20 | **46.65** | 6.19 ≤ 8 | |
| case_59 | ad_102 | 28 | 6.30 | 26.00 | 5.88 ≤ 8 | |
| case_145 (incentive 2.00, price $125) | ad_92 | 18 | 28.00 | **343.00** | 7.14 ≤ 10 | Historical count uses the signed review (221), not the earlier 391 |
| case_145 | ad_93 | 24 | 18.00 | 259.00 | 7.00 ≤ 10 | |

- Decoy rows: the "next-cycle revision" contributions ($11.45 and $30.25) are reported after `as_of` and say "Not approved for the current booking".

## 6. Question families (500 scored)

Rules are ordered regexes, and the first match wins. Every question lands in exactly one family. The "any" column shows overlap.

| Family | First match | Any match | Example |
| --- | ---: | ---: | --- |
| Placement review / creative must match handoff, what must stay visible | 59 | 64 | case_52 |
| Peer or past "reference extract" benchmark ("Can we use <peer> to set…", "A past campaign report looks stronger…") | 57 | 57 | case_46 |
| Which breakdown matters (delivery dimensions) | 44 | 44 | case_49 |
| "Can we commit the last $N today", require at least N confirmed outcomes | 40 | 40 | case_43 |
| Which creative earns the next $N | 36 | 36 | case_38 |
| Planning deck credits one creative | 34 | 34 | case_37 |
| Which additional spend can we actually use before the operating cutoff | 34 | 34 | case_62 |
| Credits a single creative edit | 30 | 30 | case_41 |
| Test priced with a quote, fees or a result date | 21 | 31 | case_50 |
| Disappointing launch, follow-up test only if settled count is zero | 20 | 20 | case_55 |
| A/B report review | 18 | 18 | case_85 |
| "The client has $N left" with dated shared-cap snapshots | 18 | 18 | case_82 |
| Full-budget reservations with signed contribution (net value, incl. the 10 incentive cases) | 16 | 16 | case_36 |
| Split budget across approved markets, plus a draft test awaiting approval | 16 | 16 | case_100 |
| Signed fixed blocks, projected outcomes, no partial blocks (max_confirmed_outcomes) | 12 | 12 | case_54 |
| Funnel vs outcome disagreement ("why X and the final result disagree") | 12 | 12 | case_65 |
| Audited minimum share (`>=` secondary operator) | 10 | 10 | case_76 |
| Reconstruct an arm readout / assignment audit | 8 | 10 | case_58 |
| Language / translation comparison | 6 | 6 | case_388 |
| Completed comparison, other wording | 6 | 19 | case_86 |
| Dashboard result vs signed reconciliation | 2 | 2 | case_164 |
| New creative brief from own and peer ads | 1 | 1 | case_275 |

Your list, checked against these counts:

- Every family you named exists.
- "Net contribution per dollar" is not a scored family: "per dollar" appears in 0 scored questions and comes only from sample case_12.
- `net_value` (52 cases) is an objective that cuts across families. 16 are reservations and the rest are spread 4 per family over 9 other families.
- `max_confirmed_outcomes` (30) is 12 signed-block cases plus 2 in each of 9 families.
- The 10 `>=` cases are all the audited-minimum-share family.
- The families you missed are the ones from "breakdown matters" down in the table that aren't on your list: breakdown, creative earns the next $N, planning deck, additional spend, disappointing launch, split budget, signed blocks, funnel disagreement, audited share, arm reconstruction, language, dashboard vs reconciliation and new brief.

## Surprises

1. **Duplicate question text.** 342 of the 500 scored rows share their exact question text with another row: 171 pairs, usually on different data with different scopes. The answer must come from the case's records, never from the wording.
2. **The 37 samples are written differently.** 36 of 37 match none of the scored families' wording. They are bespoke questions, so sample-driven development won't exercise the scored templates directly.
3. **Peer rows aren't reachable through case_scopes** (case_id NULL), and most "reference extracts" are not peers at all but the client's own ineligible deliveries.
4. **Numbers live in prose.** Contributions are in `ad_limits.reason`. Signed caps, quotes, prices, minimum outcomes and test deadlines are in the question text. One block-buy question carries the whole media plan in its text (case_293).
5. **Snapshots replace rather than add.** Later "signed review" rows lower counts sharply. The latest row by `as_of` is the only safe read, and `report_id` order cannot stand in for date order.
6. Many caps are announced in advance: 68 ad limits are reported by `as_of` but not effective until after it.

## Not tested / open

- How to treat an eligible scope with `max_spend_usd` NULL. There are 80 of them and none in the samples.
- `partial_window`: no data row qualifies.
- The incentive formula is applied as worded, with no worked answer to check against.
- Whether `effective_on > as_of` limits should bind today. 68 rows. The samples' only ad limit has `effective_on = as_of`.
