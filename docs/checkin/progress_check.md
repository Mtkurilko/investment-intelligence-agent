::: {custom-style="Header Line"}
Michael Kurilko\
CMPT 404L Artificial Intelligence, Prof. Zhang\
November 17, 2026
:::

::: {custom-style="Center Title"}
`\begin{center}`{=latex}Progress Check: Investment Intelligence Agent`\end{center}`{=latex}
:::

After the feedback on my proposal, I narrowed the project down to one task for now: explaining what
a company in the user's portfolio recently filed with the SEC. The weekly briefing is still the end
goal, and this task is basically the EDGAR part of it. Everything runs on a small local model, Qwen3
4B (`qwen3:4b-instruct`, Q4_K_M), through Ollama on my laptop.

# 1. Execution Trace

Below is one complete run from today (trace ID `20261117-174036-35c072`). I cut the longer outputs
down to the important parts, and the full log is attached as `execution_trace.jsonl`. The times in
parentheses are seconds since the request was sent.

**The request.** I asked the agent: *"What did Nvidia report in its last earnings 8-K?"*

**Before the model does anything (0.0 s).** First, the agent checked the request against its skills.
The word "8-K" matched my `filing_summary` skill, so it loaded that `SKILL.md` file into the system
prompt. The skill tells the model which steps to follow and how to lay out the answer. Then it
looked in memory. Since the question only mentions Nvidia, it pulled just the NVDA holding from the
(synthetic) portfolio instead of the whole thing.

**First tool call (6.7 s).** The model's first decision was to call `edgar_recent_filings` and ask
only for earnings releases:

```
{"ticker": "NVDA", "earnings_only": true}
```

Before the call ran, the permission check looked at the tool name and allowed it, since it only
reads data. The call then went to my EDGAR MCP server, which sent back Nvidia's earnings filings.
The newest one was filed today:

```
{"form": "8-K", "filed": "2026-11-17",
 "accession_number": "0001045810-26-000088",
 "items": ["2.02 Results of Operations and Financial Condition (earnings)", ...]}
```

**Second tool call, handed to the subagent (9.5 s).** Next, the model called `summarize_filing` with
that accession number. This tool doesn't do the reading itself. Instead, it hands the filing to my
filing reader subagent, which has its own prompt and is only allowed to use one tool. The subagent
went through its own permission check and then asked the MCP server for the filing's text:

```
{"ticker": "NVDA", "accession_number": "0001045810-26-000088", "max_chars": 24000}
```

The server returned the 8-K together with the press release and the CFO's commentary. That was
49,797 characters, so it got cut to the first 24,000. The subagent read it in four pieces (about 6 to
11 seconds each) and then sent a short summary back to the main agent with 8 key points, the
important numbers and the filing link. For example:

```
"Data Center revenue reached $107.6 billion, up 110% from the same period last year."
{"label": "Q3 revenue", "value": "$115.8 billion"}
```

**The final answer (47.8 s).** With that summary in hand, the model decided it had enough and wrote
its answer without calling any more tools. Before the answer came back to me, the number check went
through it and made sure every number in it actually appears in the tool results. It passed, and this
is what the agent returned:

::: {custom-style="Answer Box"}
```{=latex}
\begin{answerbox}
```

NVIDIA Corp., 8-K, filed 2026-11-17.\
What it is: An earnings report detailing financial results and business updates.\
Key points:

- NVIDIA reported $115.8 billion in revenue for the third quarter ended October 25, 2026, a 103%
  year-over-year increase.
- Data Center revenue reached $107.6 billion, up 110% from the same period last year.
- NVIDIA returned $28.1 billion to shareholders through share repurchases and cash dividends in
  the quarter.
- NVIDIA expanded the Vera Rubin cloud ecosystem by making Vera Rubin NVL72 systems and Vera CPUs
  generally available on Oracle Cloud Infrastructure, Google Cloud, and SpaceXSI infrastructure.
- NVIDIA announced a new rack-scale Vera CPU platform and a dedicated GPU, Vera Rubin HPC, designed
  to accelerate scientific simulation and data processing.

Why a shareholder might care: The company reported strong revenue growth and expanded its AI
infrastructure, which could indicate continued market leadership.\
Source: https://www.sec.gov/Archives/edgar/data/1045810/000104581026000088/nvda-20261117.htm

```{=latex}
\end{answerbox}
```
:::

Afterwards, I compared this with the actual filing. Every number is correct, but two of the bullets
are a little off. The filing says Vera Rubin is "coming online soon" at SpaceXSI, not that it's
generally available there, and the new GPU is called Rubin HPC, not Vera Rubin HPC. My number check
can't catch mistakes in wording like this, so that's something I still have to work on.

# 2. Architecture Diagram

Here's the general flow (Figure 1 below). When a request comes in, the agent loads a matching skill
and the relevant memory, and then the main loop keeps asking the model what to do next until it has
an answer. Every tool call, including the subagent's, goes through the permission check first.
Lookups are allowed, `update_watchlist` has to be approved by the user, and anything else (like a
trade) is blocked. The tracer records every step, and the dashed boxes are the parts I still have
to build.

![The agent's architecture. Solid boxes are implemented and dashed boxes are planned.](docs/architecture.png){width=85%}

# 3. Progress Summary

**What works so far.** Right now the agent can handle the filing task from start to finish on a local
model. The main loop, which I built on top of the starter's `agent.py`, keeps going back to the model
for the next tool until it gives an answer, or until it hits 10 steps. For data, I wrote my own MCP
server for SEC EDGAR, and the agent gets its list of tools straight from that server. Long filings go
to the subagent, which keeps all that text out of the main model's context (a 4B model runs out of
room fast). The `filing_summary` skill tells the model which filing to pick and how to format the
answer. Holdings, the watchlist and old answers are saved in SQLite, and only the holdings that
matter for the question get added to the prompt. Each run is logged with a trace ID, and there's a
basic Streamlit page for using it. I also started on my investigation early and added the number
check, because the model kept making up numbers. So far I have 19 offline tests, and the agent
passes all 6 questions in a small eval with the real model.

**Problems I ran into.** The small model needed a lot of guardrails. A few times it wrote a
"summary" straight from the list of filings without reading any of them, and just made up the
numbers. In one run it said Apple's revenue was $142.3 billion when the filing actually says
$114.5 billion. The number check now catches that and points the model to the exact filing it needs
to read. Memory caused a problem too: when I gave the model its own earlier answers, it repeated
them instead of looking anything up, so now memory only keeps the date of the last answer. It also
kept grabbing the newest 8-K when I asked about earnings, which I fixed by adding an `earnings_only`
option to the EDGAR tool. Speed-wise, one run takes about 15 to 50 seconds on my laptop.

**What I'm doing next.**

1. Add stock prices and news from Alpha Vantage (cached, since the free plan only allows 25 calls a
   day), along with the news subagent.
2. Build the weekly briefing skill, including a "what changed since last time" part that uses the
   saved answers.
3. Add FRED as a second MCP server for CPI and interest rates.
4. For the investigation, extend the check so it also catches wrong wording and labels, then compare
   the agent with and without it on the same saved data (made-up claims, errors caught, run time).
5. Grow the eval to about 20 questions, including cases where things should fail.
