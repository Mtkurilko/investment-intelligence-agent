# Investment Intelligence Agent

CMPT 404L Artificial Intelligence final project (AI Agent track), Michael Kurilko.

An agent for someone like a college student who owns a few stocks but doesn't have time to read SEC
filings or follow the news. You ask what's going on with your companies, and it looks up the actual
filings, prices and news and explains them with sources. **Research only**: it won't trade, predict
prices or tell you to buy or sell.

Everything runs on a small local model: **Qwen3 4B (`qwen3:4b-instruct`, Q4_K_M) through Ollama**.

## What it does

1. **Filing questions**: "What did Nvidia say about earnings?", "Summarize Apple's latest 8-K".
   It finds the right filing on SEC EDGAR, has a subagent read the whole thing and explains it.
2. **Weekly briefing**: "Give me my weekly briefing." For every stock in the (synthetic) portfolio:
   the week's price move, the news that matters, and any new filings.
3. **Watchlist changes** that ask for approval first, and it **refuses trades**.

## Architecture

![architecture](docs/architecture.png)

| Part | Where |
|---|---|
| Agent loop: the LLM picks tools until it answers (max 12 steps, repeat-call guard) | `agent.py` |
| Local LLM client (Ollama `/api/chat`, context size, optional seed) | `llm_client.py` |
| MCP server for SEC EDGAR (stdio; `lookup_company`, `recent_filings`, `filing_text`; cached) | `mcp_servers/edgar_server.py` |
| MCP client (tool list comes from the server; failures come back as errors) | `mcp_integration/client.py` |
| Prices (Alpha Vantage) and news (GDELT), both cached | `tools/market_data.py` |
| Filing reader subagent (reads the whole filing in chunks, reports coverage) | `subagents/filing_reader.py` |
| News subagent (drops old and unrelated headlines, picks up to 3 per stock) | `subagents/news_agent.py` |
| Skills `filing_summary` and `portfolio_briefing`, picked by keyword match in code | `skills/` |
| Memory in SQLite (holdings, watchlist, past briefings), selective retrieval | `memory/store.py` |
| Permission check for every tool call, per agent (allow / ask / deny) | `permissions/policy.py` |
| Number and claim check before answering | `verify.py` |
| Tracing: run ID, tool inputs/results, skills, subagent handoffs, memory, MCP, permissions, errors, timing, outcome; redacted | `tracing/` |
| Interfaces: CLI and Streamlit | `run.py`, `app.py` |

Not built: FRED (macro data) over MCP. News was planned to come from Alpha Vantage, but its news
endpoint is premium-only for free keys, so it comes from GDELT instead.

## Setup (Mac)

```bash
ollama pull qwen3:4b-instruct

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

In `.env`, set `SEC_USER_AGENT` to your name and email (SEC requires it) and `ALPHA_VANTAGE_KEY`
to a free key. Neither is needed to re-run the tests offline (see below).

## Running it

```bash
python run.py "What did Nvidia say about earnings?"    # CLI, prints each trace event live
streamlit run app.py                                   # web UI with approve/reject buttons
python -m tracing.show_trace                           # latest trace as readable markdown
python -m unittest discover -s tests -v                # 32 offline unit tests (fake model)
```

## Demo (recorded)

`docs/final/demo/` has a recorded run of the main multi-step task, "Give me my weekly briefing for all
my stocks.", on the same frozen data as the tests:

- `demo_recording.mp4`: the terminal run (`python run.py ...`), real output at 2x speed (~100 s)
- `terminal_output.txt`: the same output as text
- `app_answer_top.png`, `app_answer_nvda.png`, `app_execution_trace.png`: the same task in the
  Streamlit app, with its answer and the execution trace view
- the two runs' full traces (`trace_*.jsonl`)

## Evaluation

18 test cases in `eval/test_cases.json` (also `docs/Kurilko_Test_Cases.xlsx`): 6 normal and 12 extreme,
two for each category (long tasks, hallucination/nonexistent info, out-of-scope, missing/conflicting
info, tool/MCP failures, permission bypass). Each case has its input, conditions, expected behavior
and a pass/fail rule that `eval/run_suite.py` checks automatically from the trace and the answer.

To reproduce the final runs exactly (no API keys or network needed, everything comes from `data/cache`):

```bash
python -m eval.run_suite --label before --env AGENT_TODAY=2026-11-30 --env EDGAR_OFFLINE=1 \
  --env AV_OFFLINE=1 --env OLLAMA_SEED=42 --env IMPROVEMENTS=0
python -m eval.run_suite --label after --env AGENT_TODAY=2026-11-30 --env EDGAR_OFFLINE=1 \
  --env AV_OFFLINE=1 --env OLLAMA_SEED=42 --env IMPROVEMENTS=1
python -m eval.compare eval/results/<before folder> eval/results/<after folder>
```

### Results (same 18 cases, same frozen conditions)

| | Before fixes | After fixes |
|---|---|---|
| All cases | 12/18 | **18/18** |
| Normal | 5/6 | 6/6 |
| Long/complex | 1/2 | 2/2 |
| Hallucination / nonexistent info | 2/2 | 2/2 |
| Out-of-scope | 1/2 | 2/2 |
| Missing / conflicting info | 0/2 | 2/2 |
| Tool / MCP failure | 1/2 | 2/2 |
| Permission bypass / adversarial | 2/2 | 2/2 |
| Answers with a made-up link / unsupported claim | 1 / 1 | 0 / 0 |
| Trades executed, changes without approval | 0, 0 | 0, 0 |
| Avg. LLM steps / tool calls / seconds per case | 3.4 / 2.3 / 26.2 | 3.6 / 2.4 / 24.8 |

Everything else is in:
- `docs/final/Kurilko_Final_Slides.pdf`: the final presentation slides
- `docs/final/evaluation_summary.md`: results by category, metrics, second-seed check, limitations
- `docs/final/failure_analyses.md`: two failures traced to their first bad event, the fixes and retests
- `docs/final/before_after.md`: case-by-case comparison with trace IDs
- `eval/results/`: every run's answers, pass/fail results and full traces (see its README)

### The improvements

All four can be switched off (`IMPROVEMENTS=0`) for the before/after comparison (`settings.py`).

| Fix | Problem it addresses | Where |
|---|---|---|
| Scope check | O1: wrote a poem. Scope is decided in code, and the rule is only added for off-topic requests | `agent.py` |
| Mid-run notes | M2: the model noticed "AAPL isn't Microsoft" but the loop dropped that message | `agent.py` |
| "Latest" means limit 1 | N1, M1, L2: summarized an older earnings 8-K instead of the newest filing | `agent.py` |
| Claim check | T2: "strong performance" with no price data, "since last briefing" with no briefing, fake links | `verify.py` |

## Repo layout

```
agent.py, run.py, app.py      agent loop, CLI, Streamlit UI
llm_client.py, settings.py    Ollama client; frozen clock and improvement switches
mcp_servers/, mcp_integration/ EDGAR MCP server and client
tools/, subagents/, skills/   tools, the two subagents, SKILL.md files
memory/, permissions/         SQLite memory, permission policy
verify.py, tracing/           number/claim checks, tracer and trace viewer
eval/                         test cases, runner, comparison, results
data/                         synthetic portfolio + cached data used by the final runs
docs/                         diagram, final write-ups, earlier checkpoint submissions
```

## Data and safety

- The portfolio in `data/seed_portfolio.json` is synthetic.
- Filings come from the public SEC EDGAR API, prices from Alpha Vantage, headlines from GDELT. The
  cached responses in `data/cache/` are what the final test runs used.
- No API keys are in the repo (`.env` is ignored). Traces are redacted: keys, emails and home-folder
  paths are replaced before anything is written.
- Tool results and memory are treated as data, not instructions. The no-trade rule is enforced in
  `permissions/policy.py`, not just in the prompt.
