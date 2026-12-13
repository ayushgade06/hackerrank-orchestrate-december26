# Evaluation: samples_sonnet.csv

Planner model: `claude-sonnet-5-5`. Requests: 37. Judge: on. Generated 2026-12-12 20:11 UTC.

## Aggregate

| Measure | Value |
| --- | --- |
| PASS / WARN / FAIL | 19 / 18 / 0 |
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
| Layer 3 judge evidence (mean, 1-5) | 4.70 |
| Layer 3 judge reasoning (mean, 1-5) | 3.73 |
| Layer 3 judge decision (mean, 1-5) | 4.19 |
| Layer 3 judge consistency (mean, 1-5) | 3.22 |
| Layer 3 judge overall (mean, 1-5) | 3.49 |
| Evaluator model calls / est. cost | 37 / $0.4782 |

## Verdicts

- `case_01` **PASS** (judge 4/5, ref 1.00): all checks passed
- `case_02` **WARN** (judge 3/5, ref 1.00): judge overall 3: Rationale says pending ad_02 (Chicago) and ad_04 (NYC) 'settle 2026-01-18'; the pack shows secondary_settles_on null for both, so the settlement date is unsuppo; Rationale says the lowest cost per outcome pairs are funded, but ad_01/scope_40 (4.77) and ad_03/scope_54 (5.00) also pass the limit and were left out. This is 
- `case_03` **PASS** (judge 4/5, ref 1.00): all checks passed
- `case_04` **PASS** (judge 4/5, ref 1.00): all checks passed
- `case_05` **PASS** (judge 4/5, ref 1.00): all checks passed
- `case_06` **PASS** (judge 4/5, ref 1.00): all checks passed
- `case_07` **PASS** (judge 4/5, ref 1.00): all checks passed
- `case_08` **PASS** (judge 4/5, ref 1.00): all checks passed
- `case_09` **PASS** (judge 4/5, ref 1.00): all checks passed
- `case_10` **PASS** (judge 4/5, ref 1.00): all checks passed
- `case_11` **PASS** (judge 4/5, ref 1.00): all checks passed
- `case_12` **PASS** (judge 5/5, ref 1.00): all checks passed
- `case_13` **WARN** (judge 3/5, ref 1.00): judge overall 3: Rationale says ad_56 must have 'at most 1 of 9' no-shows to clear; the pack shows ad_56 Northeast outcomes=8 and secondary counts 0/0, so the 9-denominator is u; The pack records no settle date for the cited ad_56 Northeast secondary (secondary_settles_on null) or for West Coast. The 2026-01-20 and 2026-01-23 dates come 
- `case_14` **WARN** (judge 3/5, ref 1.00): judge overall 3: Allocations fund ad_59/scope_57 ($69, passes at 94.44%, cap 69) and ad_60/scope_14 ($88, passes at 94.12%, cap 88). Both are eligible and pass. But the skipped ; Rationale says 'lowest-cost eligible pairs'; ad_59/scope_57 at 4.29 vs ad_60/scope_14 at 4.31 fits, but the scope_57 cap is shared, so ad_60/scope_57 cannot be 
- `case_15` **WARN** (judge 3/5, ref 1.00): judge overall 3: Rationale says ad_65 in scope_99 "settles 2026-09-21", but the pack shows secondary_settles_on is null for that pair, so the date is unverified; the citation de; Rationale names an "es-US archive scope" and "area A en-US/es-US" audiences, and calls scope_99 "en-US Android". The pack shows only scopes scope_73 (area A, ca
- `case_16` **WARN** (judge 3/5, ref 1.00): judge overall 3: Rationale says 'ad_68 West Midlands gets nothing because the shared cap is used up', but ad_68 WM has a passing secondary (7.69%) and cost per outcome 6.33, whi; Rationale says pairs are 'in ineligible scopes' get nothing, but the pack shows every pair is eligible. This claim is unsupported.
- `case_17` **WARN** (judge 3/5, ref 1.00): judge overall 3: The plan gives only one citation, the campaign brief, and it ignores the live-ad wording and approval records the question asks for. The citation itself is vali; creative_recommendations_json and comparisons_json are empty. The rationale admits it did not check the live ad wording or approval records, so the question abo
- `case_18` **WARN** (judge 2/5, ref 1.00): judge overall 2: Allocations fund ad_76 in scope_12 ($78) and ad_75 in scope_122 ($68). The ad_76/scope_12 pair is correct (CPO 3.85, secondary 7.14% settled). The ad_75/scope_1; Decision gap: scope_12 cap is 78 and ad_76 has historical spend of only 50 and is funded $78 (full cap), which is consistent. But ad_79/scope_12 (CPO 5.27, pass
- `case_19` **WARN** (judge 3/5, ref 1.00): judge overall 3: Rationale and evidence_refs say ad_84's substitution review settles 2026-07-08, but the pack shows secondary_settles_on null for ad_84 in Atlanta. The date is u; The plan claims ad_84 would settle before the 2026-07-10 deadline, which the pack does not support.
- `case_20` **PASS** (judge 4/5, ref 1.00): all checks passed
- `case_21` **WARN** (judge 3/5, ref 1.00): judge overall 3: Allocation for ad_94 in scope_08 (New York) is 55 USD, but the pack's scope_max_spend_usd for scope_08 is 71.0, so up to 71 could be funded; leaving 16 USD unal; The rationale says 'Money beyond what the two funded pairs can absorb stays unallocated', but unallocated_budget_usd is 0 while the NY pair could absorb 71, so 
- `case_22` **WARN** (judge 3/5, ref 1.00): judge overall 3: Decision: ad_100 in Colorado (scope_109, $4.33) is funded $78 although ad_99 in Colorado passes the limit (2.22%) with a nearly identical cost ($4.35). Cost ord; Rationale: it says the remaining $44 stays unallocated and that other qualifying pairs get $0 because scope caps are used up. Each scope has a $78 cap and the b
- `case_23` **PASS** (judge 4/5, ref 1.00): all checks passed
- `case_24` **PASS** (judge 4/5, ref 1.00): all checks passed
- `case_25` **WARN** (judge 3/5, ref 1.00): judge overall 3: Rationale says ad_114 West Coast settles 2026-02-16, but the pack shows secondary_settles_on null for that pair; the claim is unsupported and the cited report 4; Rationale says the 'one verified project failed' scenario drops verified to 46 and the rate to 92%, but this is never stated as a rate, so the requested calcula
- `case_26` **WARN** (judge 2/5, ref 1.00): judge overall 2: Allocations: ad_120 Florida (scope_70) $25 and ad_117 Florida (scope_70) $50 total $75 in scope_70, within the 105 cap. ad_120 California $87 fills scope_113 ca; The rationale says ad_117 in California and ad_118 in Florida 'settle 2026-07-24, before the deadline'. The pack shows secondary_settles_on null for both, so th
- `case_27` **PASS** (judge 4/5, ref 1.00): all checks passed
- `case_28` **WARN** (judge 3/5, ref 1.00): judge overall 3: Decision: ad_129 in scope_22 (cpo 4.77, 1/14 = 7.14%) and ad_129 in scope_81 pass the limit, but ad_128 scope_22 at 4.10 is cheaper and funded, so ordering is f; Consistency: rationale says 'Both have one substitution at the limit boundary, so ... no tolerance', but the pack shows 1/21 = 4.76%, well under 9%; the second-
- `case_29` **WARN** (judge 3/5, ref 1.00): judge overall 3: Rationale says ad_131 Texas 'settles 2026-09-09, before the deadline', but the pack shows secondary_settles_on null for ad_131/scope_55, so the date is unsuppor; Rationale says Mexico City 27 and Dublin are overseas scopes; the pack does not show these scopes. They are unverified, though outcome-report_962 is cited as ok
- `case_30` **WARN** (judge 3/5, ref 1.00): judge overall 3: Rationale says pending pairs 'settle 2026-10-22', but the pack shows secondary_settles_on as null for ad_136/scope_27 and ad_138/scope_71, so this date is unsup; Rationale says ad_138 in the Northeast also meets the limit but gets nothing because caps are used up. The pack agrees it passes (11.11%), but it is a weaker CP
- `case_31` **WARN** (judge 2/5, ref 1.00): judge overall 2: Allocation: ad_139 scope_82 gets 79 and scope_61 gets 72, but the scope cap in scope_61 is 79 with 60 already spent historically. Whether 'allocation' means inc; Rationale says ad_139 Northeast iOS ranks first as cheaper (3.06 vs 3.75). This matches the pack, but the plan lists West Coast Android as the smaller allocatio
- `case_32` **PASS** (judge 4/5, ref 1.00): all checks passed
- `case_33` **WARN** (judge 3/5, ref 1.00): judge overall 3: rationale says spend is 'capped by scope headroom with the rest left unallocated', but allocations_json funds the full $50 and unallocated_budget_usd is 0; pack shows scope_max_spend_usd 50.0 and historical spend 40.0; the plan does not say whether the $50 is the new booking or a cap-limited amount, so the headroom
- `case_34` **PASS** (judge 5/5, ref 1.00): all checks passed
- `case_35` **PASS** (judge 4/5, ref 1.00): all checks passed
- `case_636` **WARN** (judge 3/5, ref 1.00): judge overall 3: Test cost: the request reserves $25 per arm, so two arms cost $50, which matches estimated_cost_usd 50.0. But available_for_test_usd is 60.0, which is just the ; Rationale says ad_139 is 'booked up to its ad limit', and the allocation of 90 does equal ad_limit_usd 90 (scope cap 150). The plan is consistent here, but allo
- `case_637` **PASS** (judge 4/5, ref 1.00): all checks passed
