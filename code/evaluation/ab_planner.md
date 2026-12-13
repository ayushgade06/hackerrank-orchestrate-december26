# Planner A/B: claude-haiku-5-5 vs claude-sonnet-5-5 (37 sample requests)

Same code, prompts, validator and evaluator; only `--planner-model` differs. Both runs used a cold LLM cache for the
planner (no cache hits). The parser, vision and judge models are unchanged. Cost is the planner role only, at the
estimated list prices in `code/campaign_agent/llm.py`. Measured 2026-12-12.

| Measure | Haiku 5.5 | Sonnet 5.5 |
| --- | --- | --- |
| Reference overall (layer 2, mean) | 1.000 | 1.000 |
| Allocation exact match | 37/37 | 37/37 |
| Judge overall (layer 3, mean 1-5) | 3.46 | 3.49 |
| Judge consistency / reasoning | 3.30 / 3.70 | 3.22 / 3.73 |
| Verdicts PASS / WARN / FAIL | 16 / 21 / 0 | 19 / 18 / 0 |
| Fallbacks / repairs / tool calls | 0 / 23 / 40 | 0 / 26 / 21 |
| Planner calls | 77 | 75 |
| Planner prompt / output tokens | 1,157,894 / 225,069 | 1,059,065 / 114,448 |
| Planner cost, total | $0.1710 | $2.1184 |
| Planner cost per request | $0.0046 | $0.0573 |
| Planner latency, median per request | 23.1 s | 18.7 s |
| Peak prompt tokens per request | 25,040 | 20,736 |
| Projected planner cost, 500 scored requests | about $2.31 | about $28.63 |

Noise: the same Haiku setup scored a judge mean of 3.51 in the previous run, so ±0.05 is run-to-run variation.

Recommendation: Haiku 5.5. Quality is the same on every measure we can check (reference 1.000 for both; judge
3.46 vs 3.49, inside the noise) at 12.4x lower cost. Sonnet is about 4 s faster per request; with 4 workers the full
run takes minutes either way.
