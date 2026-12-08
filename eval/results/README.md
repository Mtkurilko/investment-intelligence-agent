# Evaluation results

Every folder has `results.json` (input, actual answer, pass/fail, failed checks, trace ID, timing),
`summary.md` (the same as a readable table), `metrics.json` and `traces/` with the full trace of every
case. Traces are redacted (no API keys, emails or home-folder paths).

## Final submission (all use the same frozen conditions)

Date pinned to 2026-11-30 (`AGENT_TODAY`), cached SEC / Alpha Vantage / GDELT data
(`EDGAR_OFFLINE=1`, `AV_OFFLINE=1`), `OLLAMA_SEED=42`, temperature 0.2, qwen3:4b-instruct (Q4_K_M).
All of them were scored with the final pass/fail rules in `eval/test_cases.json`.

| Folder | What it is | Result |
|---|---|---|
| `20261207-201143-before` | all 18 cases, improvements OFF (`IMPROVEMENTS=0`) | 12/18 |
| `20261207-201935-after-v1` | improvements ON, first version of the scope rule | 16/18 (N6, H2 regressed) |
| `20261207-202747-after-v2` | scope rule reworded, claim pattern narrowed | 16/18 (N6, H2 still refused) |
| `20261207-203454-after-v3` | **final**: scope decided in code | **18/18** |
| `*-seed7-before`, `*-seed7-after` | robustness check: the 8 cases that changed, second seed (7) | see `docs/final/evaluation_summary.md` |

`docs/final/before_after.md` compares `before` and `after-v3` case by case.

## Other folders

- `dev/`: quick checks while building the fixes. `1-` and `2-` show the first scope rule making T2
  skip all its tools and invent a briefing, `3-` shows T2 passing again with that rule switched off,
  `4-` shows the reworded rule working. These were scored with the rules as they were at the time.
- `checkpoint2/`: the runs submitted for checkpoint 2 (live data on Nov 30, older pass/fail rules),
  plus the verification pilot (`investigation-20261130-105645`).
