# Evaluation: samples_haiku_ab.csv

Planner model: `claude-haiku-5-5`. Requests: 37. Judge: on. Generated 2026-12-12 20:10 UTC.

## Aggregate

| Measure | Value |
| --- | --- |
| PASS / WARN / FAIL | 16 / 21 / 0 |
| Layer 1 cases with evidence problems | 0 |
| Layer 1 cases with numbers problems | 0 |
| Layer 1 cases with decision problems | 0 |
| Layer 1 cases with warnings problems | 0 |
| Layer 2 alloc_exact (mean over 37 worked plans) | 1.000 |
| Layer 2 alloc_overlap (mean over 37 worked plans) | 1.000 |
| Layer 2 unallocated (mean over 37 worked plans) | 1.000 |
| Layer 2 metrics (mean over 37 worked plans) | 1.000 |
| Layer 2 comparisons (mean over 37 worked plans) | 1.000 |
| Layer 2 overall (mean over 37 worked plans) | 1.000 |
| Layer 3 judge evidence (mean, 1-5) | 4.76 |
| Layer 3 judge reasoning (mean, 1-5) | 3.70 |
| Layer 3 judge decision (mean, 1-5) | 4.22 |
| Layer 3 judge consistency (mean, 1-5) | 3.30 |
| Layer 3 judge overall (mean, 1-5) | 3.46 |
| Evaluator model calls / est. cost | 37 / $0.5423 |

## Verdicts

- `case_01` **PASS** (judge 4/5, ref 1.00): all checks passed
- `case_02` **WARN** (judge 3/5, ref 1.00): judge overall 3: Allocations fund ad_05/scope_54 at $77 and ad_04/scope_40 at $77, but scope_max_spend_usd is 77 and is shared by all ads in a scope. The plan skips other passin; The rationale says ad_01 scope_40 and ad_03 scope_54 are fundable but their caps or the budget are used up. That is vague: the scope caps are shared and fully u
- `case_03` **PASS** (judge 4/5, ref 1.00): all checks passed
- `case_04` **PASS** (judge 4/5, ref 1.00): all checks passed
- `case_05` **PASS** (judge 4/5, ref 1.00): all checks passed
- `case_06` **WARN** (judge 3/5, ref 1.00): judge overall 3: The request asks for one pooled cost-per-download figure for ad_27 across US and Canada. The plan never states it. Pooling the pack values gives 105/37 ≈ $2.84,; The rationale says only ad_27 meets the 7% limit, but it says nothing on how the form-submission count differs in numbers. This is a generic explanation with no
- `case_07` **WARN** (judge 2/5, ref 1.00): judge overall 2: Rationale says billing figures cover 'three supported ads' (13 + 13 + 7 = 33 households) and 3 port failures in 36 transfers (~8.3%). The request asks for the c; The 33 figure includes ad_30 DFW (7 outcomes, 1/8 failures), which was not booked. The rationale and the allocations therefore disagree about which ads are book
- `case_08` **PASS** (judge 4/5, ref 1.00): all checks passed
- `case_09` **PASS** (judge 4/5, ref 1.00): all checks passed
- `case_10` **WARN** (judge 3/5, ref 1.00): judge overall 3: evidence_refs_json: secondary-report_171 detail says California 1 of 15, 6.67% which matches the pack, but secondary-report_180 is labeled 'Texas: 1 of 14', als; rationale: says 'ad_45 in California fails it too' (14.29% > 8%, true) but then lumps 'two pending Texas and California secondaries' ambiguously; also says ad_4
- `case_11` **WARN** (judge 3/5, ref 1.00): judge overall 3: Rationale says ad_47 Northeast and ad_48 West Coast are funded at "scope headroom of 78 and 66". The pack gives scope_max_spend_usd of 78 and 66, but historical; Rationale says the pending ad_46 pairs "can be reconsidered" and settle 2026-08-08. The pack has secondary_settles_on as null for them, so the settlement date i
- `case_12` **WARN** (judge 3/5, ref 1.00): judge overall 3: Allocation gives ad_53 scope_101 $75 (the scope cap) and scope_46 $50, which fits caps, but ad_50 is also eligible and passing; with $125 spent entirely on ad_5; Rationale says net contribution per dollar is computed, but no per-dollar figures appear in the plan (comparisons_json is empty), so the request's ask to show n
- `case_13` **PASS** (judge 4/5, ref 1.00): all checks passed
- `case_14` **PASS** (judge 4/5, ref 1.00): all checks passed
- `case_15` **PASS** (judge 4/5, ref 1.00): all checks passed
- `case_16` **PASS** (judge 5/5, ref 1.00): all checks passed
- `case_17` **WARN** (judge 3/5, ref 1.00): judge overall 3: Rationale says ad_73 Nashik 'is fundable but ranks third' and gets nothing; by cost per outcome ad_73 Nashik (4.00) is behind ad_74 Nashik (3.94, but pending), ; Rationale says ad_71 in Nashik gets 'the rest of the $128 budget' ($59), but the Nashik scope cap is 71 and ad_71 Nashik has no ad limit, so the split is just 6
- `case_18` **WARN** (judge 2/5, ref 1.00): judge overall 2: Rationale says ad_79 (both regions) and ad_80 West Midlands are fundable but held back because 'scope cap and budget are used up', yet $54 stays unallocated and; The $54 unallocated is correct given caps (78+68=146 of 200), but the 'budget used up' wording is inconsistent with it.
- `case_19` **WARN** (judge 3/5, ref 1.00): judge overall 3: Rationale says ad_84's substitution rate 'settles on 2026-07-08, before the 2026-07-10 deadline', but the pack shows secondary_settles_on is null/unknown for ad; Plan says ad_83 'gets nothing because the shared cap is used up'. This is accurate, but the 'ad_84 would be worth revisiting ahead of ad_82 within the same 81 U
- `case_20` **WARN** (judge 3/5, ref 1.00): judge overall 3: Rationale says ad_89 and ad_86 are unfunded because 'the allocation leaves no budget for them', but $23 is left unallocated. Pune scope_09 is capped at 74 and a; The request asks for the share of order starts that reached delivery in each scope. The plan says the funnel share cannot be shown, and creative_recommendations
- `case_21` **PASS** (judge 5/5, ref 1.00): all checks passed
- `case_22` **WARN** (judge 3/5, ref 1.00): judge overall 3: Decision: ad_99 in Texas (scope_23) and ad_100 in Colorado (scope_109) each get $78, which is the full scope cap, yet the other eligible passing pairs in those ; Decision: ordering contradicts the primary metric. In Colorado, ad_100 (4.33) is funded ahead of ad_99 (4.35) with a negligible gap, which is fine. But with the
- `case_23` **WARN** (judge 3/5, ref 1.00): judge overall 3: Rationale and evidence_refs say ad_104 is in an 'ineligible Instagram scope' with 33 outcomes and 8 of 41 cancelled (19.51%). The pack has no Instagram pair for; The rationale says the apparent volume winner in Orange County is ad_104, but in the pack ad_102 has the most Orange County outcomes (25) and 19.35% cancellatio
- `case_24` **WARN** (judge 3/5, ref 1.00): judge overall 3: Evidence ref for secondary-report_445 claims the pending report 'settles 2026-10-09 before the 2026-10-11 deadline'; the pack shows secondary_settles_on null fo; Rationale says pending state blocks ad_112 Eastern until 'reports settle on 2026-10-09', but the pack shows no settle date for ad_112 scope_38 either.
- `case_25` **WARN** (judge 3/5, ref 1.00): judge overall 3: Evidence ref secondary-report_463 says ad_114 on scope_94 'settles 2026-02-16', but the pack shows secondary_settles_on as null, so that date is unverified.; Rationale says ad_113/scope_94 is capped at 65 USD and ad_114 'is already covered by ad_113', but ad_114's pending status is the actual reason it is not fundabl
- `case_26` **WARN** (judge 3/5, ref 1.00): judge overall 3: Rationale says ad_120 Florida secondary is '1/17' and California '1/18', which matches the pack, but says ad_118 in California 'shares the same scope cap and ca; The plan's rationale says pending secondaries 'settle 2026-07-24, before the deadline'. The pack shows secondary_settles_on null for these pairs, so this date i
- `case_27` **WARN** (judge 3/5, ref 1.00): judge overall 3: Rationale and request call for observed net contribution per selected variant and the dollar impact of one reversed order, but creative_recommendations_json and; Rationale says 'higher net value per dollar' for NY ad_124 (620/52 ≈ 11.9 vs 536/52 ≈ 10.3), which is supported, but it never states net contribution figures. N
- `case_28` **WARN** (judge 3/5, ref 1.00): judge overall 3: Evidence detail for secondary-report_519 says ad_129 Midwest 1/14 (7.14%), consistent with pack, but secondary-report_510 and the other citations are labeled co; The rationale says 'the lowest cost per outcome among fundable pairs' for ad_128 Midwest, but ad_129 Midwest (4.77) is higher, while ad_128 at 4.10 is lower, so
- `case_29` **WARN** (judge 3/5, ref 1.00): judge overall 3: Rationale says ad_131 in Texas 'settles 2026-09-09, before the deadline', but the pack shows secondary_settles_on as null for ad_131/scope_55, so the date is un; Rationale says the plan 'can take the 96 USD scope-cap headroom', but the pack shows historical spend of 60 for ad_132 in scope_55 and no shown remaining capaci
- `case_30` **WARN** (judge 3/5, ref 1.00): judge overall 3: Rationale says pending pairs 'settle on 2026-10-22, before the deadline', but the pack shows secondary_settles_on null for ad_136/scope_27 and ad_138/scope_71, ; Rationale says 'the other fundable pairs share a scope cap already used', but ad_137/scope_71 (CPO 5.60, secondary 9.09% passing) is a passing pair that shares 
- `case_31` **WARN** (judge 3/5, ref 1.00): judge overall 3: Rationale says 'all non-US-West/Northeast scopes are ineligible', but scope_61 is West Coast in the pack; the region claim is loosely worded and unverified.; Allocation to scope_61 is 72 USD, but ad_139 scope_61 has scope_max_spend_usd 79 and historical spend 60; the 72 is allowed, but 'within their headroom' is not 
- `case_32` **PASS** (judge 4/5, ref 1.00): all checks passed
- `case_33` **PASS** (judge 4/5, ref 1.00): all checks passed
- `case_34` **PASS** (judge 5/5, ref 1.00): all checks passed
- `case_35` **PASS** (judge 5/5, ref 1.00): all checks passed
- `case_636` **WARN** (judge 2/5, ref 1.00): judge overall 2: Allocation of $90 to ad_139 plus a $50 experiment reserve doesn't fit the story: unallocated_budget_usd is 60 and available_for_test_usd 60, but 150-90=60 means; The rationale says the room above the experiment's minimum is 'left for code to compute', so the buyer is never told the figure. With 60 available and 50 minimu
- `case_637` **PASS** (judge 4/5, ref 1.00): all checks passed
