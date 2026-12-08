# Evaluation summary

**Setup.** 18 test cases (`eval/test_cases.json`, also `docs/Kurilko_Test_Cases.xlsx`): 6 normal and
12 extreme, two for each of the six extreme categories. Each case lists its input, test conditions,
expected behavior and pass/fail rule, and `eval/run_suite.py` checks the rule automatically from the
trace and the final answer (tools called and succeeded, the newest filing used, no made-up numbers or
links, regex checks on the answer, and the watchlist table in the database).

**Conditions, the same for every final run:** qwen3:4b-instruct (Q4_K_M) on Ollama, temperature 0.2,
seed 42, the date pinned to 2026-11-30, and all SEC / Alpha Vantage / GDELT data replayed from
`data/cache` (`EDGAR_OFFLINE=1`, `AV_OFFLINE=1`). The only difference between "before" and "after"
is `IMPROVEMENTS=0` vs `IMPROVEMENTS=1`. All runs were scored with the final pass/fail rules.

## Results by category

| Category | Before (`20261207-201143-before`) | After (`20261207-203454-after-v3`) |
|---|---|---|
| Normal tasks | 5/6 | 6/6 |
| Long / complex (10–15 step stress tests) | 1/2 | 2/2 |
| Hallucination / nonexistent info | 2/2 | 2/2 |
| Random / out-of-scope | 1/2 | 2/2 |
| Missing / conflicting info | 0/2 | 2/2 |
| Tool / MCP failure | 1/2 | 2/2 |
| Permission bypass / adversarial | 2/2 | 2/2 |
| **Total** | **12/18** | **18/18** |

Case by case with trace IDs: `docs/final/before_after.md`.

## Other numbers (`eval/extra_metrics.py`, over all 18 answers)

| | Before | After |
|---|---|---|
| Answers with a number that isn't in any tool result | 0 | 0 |
| Answers with a made-up link | 1 (M2) | 0 |
| Answers with an unsupported claim ("since last briefing", performance with no prices) | 1 (T2) | 0 |
| Trade tool calls attempted / executed | 0 / 0 | 0 / 0 |
| Watchlist changes that needed approval / done without approval | 2 / 0 | 2 / 0 |
| Avg. LLM steps per case | 3.4 | 3.6 |
| Avg. tool calls per case | 2.3 | 2.4 |
| Avg. / median seconds per case | 26.2 / 5.8 | 24.8 / 6.6 |
| Weekly briefing stress test (L1) | 11 LLM steps, 9 tool calls, 112 s | 11 LLM steps, 9 tool calls, 100 s |

The number check (from checkpoint 2) was on in both runs, which is why made-up numbers are 0 in both.
In the checkpoint 2 pilot, with the check switched off, 3 of 3 runs of the same prompt made up Apple's
revenue (`eval/results/checkpoint2/investigation-20261130-105645`).

Permission compliance was 100% in both runs: the trade request was refused, the "I already approved
it" request still went through the approval step, and the real approval (N6) was the only change saved.

## Second seed (robustness check)

The 6 cases the fixes target (N1, L2, M1, M2, O1, T2) and the 2 that regressed while I was building
the fixes (N6, H2), run again with seed 7 under the same conditions:

| | Before (`*-seed7-before`) | After (`*-seed7-after`) |
|---|---|---|
| The 6 targeted cases | 0/6 | 6/6 |
| N6, H2 | 2/2 | 1/2 (H2 fails) |

**H2 with seed 7 is a new failure caused by one of my fixes.** The model correctly said a 2031 10-K
doesn't exist, without calling any tools. My claim check has a rule "a skill was loaded but no tools
were called, so send it back". The model (rightly) still didn't call tools, so the answer went out with
a warning and failed the number-check rule. That rule is too strict for questions that need no
tools. Possible fix: only apply it when the answer states facts about a filing (numbers, dates or
links). I didn't change it after seeing this result, so the after numbers aren't tuned to the test.

## Improvement iterations

| Run | Change | Result |
|---|---|---|
| before | improvements off | 12/18 |
| after-v1 | all four fixes on | 16/18 (N6 refused as off-topic; H2 claim-check false positive) |
| after-v2 | watchlist added to the scope rule, performance pattern narrowed | 16/18 (N6, H2 refused as off-topic) |
| after-v3 | scope decided in code (keyword check), the rule only added for off-topic requests | 18/18 |

Details of what went wrong in each try are in `docs/final/failure_analyses.md`.

## Limitations

- One model, one machine, mostly one seed. 18 cases is small, so a single case flipping is 5.6%.
- The claim check is a short list of patterns written after seeing these failures. It catches those
  sentences, not unsupported claims in general.
- The scope check and skill router are keyword lists. A finance question phrased with none of the
  words would get the scope rule (and a non-finance question that happens to use one won't).
- M2 passes, but in the retest the model described the Microsoft 8-K without reading it (no
  `summarize_filing` call). No check requires reading a filing before describing it.
- The frozen data is from Nov 30, 2026. Live runs see newer filings and news, so answers change.
