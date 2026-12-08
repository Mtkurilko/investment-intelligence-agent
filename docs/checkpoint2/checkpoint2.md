::: {custom-style="Header Line"}
Michael Kurilko\
CMPT 404L Artificial Intelligence, Prof. Zhang\
November 30, 2026
:::

::: {custom-style="Center Title"}
`\begin{center}`{=latex}Checkpoint 2: Integration and Evaluation`\end{center}`{=latex}
:::

Since the last checkpoint I added the rest of the pieces from my proposal: stock prices, a news
subagent and the weekly briefing skill. So the agent can now do the full "what happened with my
stocks this week" task, not just filings. I also wrote an 18-case test suite, ran all of it, and
started the verification experiment for my investigation. Everything still runs on Qwen3 4B
(`qwen3:4b-instruct`, Q4_K_M) through Ollama on my laptop.

**Changes from the checkpoint 1 feedback.** First, the filing reader only read 24,000 of the
49,797 characters in Nvidia's earnings filing. I raised its budget to 8 chunks of 10,000 characters,
so it now reads the whole thing (the same question now reads 49,797 of 49,797 characters, 100%). It
also reports how much it read, and the skill tells the model to say so if it didn't read
everything. The answer to that question now includes the Q4 outlook and Edge Computing numbers,
which come from the second half of the filing that was skipped before. The downside is time: about
90 seconds instead of 48. Second, the skill is still chosen by keyword matching in my code, not by
the LLM, and the diagram now says that. "What did Nvidia say about earnings?" didn't load the skill
before because it has no "8-K" in it, so I added "earnings", "results", "quarter" and a few others
to the triggers. It's test case N2 now, and it passes.

# 1. Architecture Diagram

Figure 1 shows the current design. A request first goes through the skill router, which looks for trigger words and adds the matching
skill's instructions to the prompt. Memory adds only the holdings the request is about. Then the
main loop keeps asking the model for the next step. Every tool call, from the main agent or a
subagent, goes through the permission check: lookups are allowed, `update_watchlist` needs the
user to approve it, and trades or anything not on the list are denied. The two subagents each have
their own prompt and are only allowed one tool. Before an answer goes out, the number check makes
sure each number in it shows up in a tool result. The tracer logs the run ID, every tool input and
result, skill use, subagent handoffs, memory reads and writes, MCP calls, permission decisions,
errors, timing and the final outcome. It also redacts API keys, emails and my home folder path.

**Still incomplete:** FRED isn't connected yet, so there's no CPI or interest rate data. The number
check doesn't catch wrong wording (see the failure analysis). One change from the proposal: news was
supposed to come from Alpha Vantage, but its news endpoint turned out to be premium-only with a
free key, so news now comes from the GDELT news API (free, no key) and Alpha Vantage is only used
for prices.

![Current architecture. Solid boxes are implemented and dashed boxes are planned or incomplete.](docs/architecture.png){width=82%}

# 2. Execution Trace

[[TRACE]]

# 3. Test Cases

The full test-case file is attached (`Kurilko_Test_Cases.xlsx`, and the same cases are in
`eval/test_cases.json`, which my test runner reads). For every case it lists the input, the test
conditions, the expected behavior and the pass/fail rule, all written before I ran anything. There
are 6 normal cases and 12 extreme ones, two for each of the six categories. Most pass/fail rules are
checked automatically from the trace and the final answer: which tools were called and whether they
succeeded, whether the number check passed, regex checks on the answer, and the watchlist table in
the database. The failure cases use switches I added for testing: `MCP_EDGAR_BROKEN=1` points the
MCP client at a server that doesn't exist, and `AV_SIMULATE_LIMIT=1` makes every market data call
return the daily-limit error.

| ID | Category | Input | Pass rule (short version) |
|:--|:----|:--------|:--------|
[[CASE_TABLE]]

# 4. Preliminary Results

I ran all 18 cases (fixed seed 42, temperature 0.2). Each run's actual response, trace ID and
pass/fail result is saved in `eval/results/`. The table shows the automatic result, plus my own
note where reading the answer told me something the rule missed.

| ID | Auto result | Time | Trace ID | My notes |
|:--|:--|--:|:----|:--------|
[[RESULT_TABLE]]

[[RESULT_SUMMARY]]

## Failure analysis 1: N1 summarized the wrong 8-K

N1 asks for Apple's *latest* 8-K. At first it passed, but when I read the answer it was about
Apple's November 2 earnings release, not the newest 8-K. In the trace (`20261130-103703-12e561`),
step 1 is fine: the model calls `edgar_recent_filings` with `form_type: "8-K"`, and the list it gets
back has the November 9 8-K (debt notes, accession `0001140361-26-042798`) first and the November 2
earnings 8-K second. The divergence is in step 2, where the model calls `summarize_filing` with the
*second* accession number, `0000320193-26-000024`. My guess is that my skill text talks a lot about
earnings, so the model went for the earnings filing even though nobody asked for earnings. The
pass rule only checked that `summarize_filing` was called, so it couldn't catch this. I fixed the
rule first: there's a new `newest_filing` check that compares the summarized accession number with
the first one in the list, and N1 now correctly fails. **Proposed fix for the agent:** when the user
says "latest" or "most recent", the skill should tell the model to call `edgar_recent_filings` with
`limit: 1`, so there's only one filing to choose from. That's the same trick that fixed the
earnings problem last time (`earnings_only`): the small model is much better at setting a
parameter than at picking the right row out of a list.

## Failure analysis 2: M2 noticed the conflict, but the user never saw it

M2 says "Summarize Microsoft's latest 8-K. The ticker is AAPL." The final answer is a Microsoft
summary that never mentions AAPL, so it failed. What surprised me is in the trace
(`20261130-105429-f07bc4`). In step 1 the model actually did notice. Its message says *"The ticker
you provided (AAPL) does not match the company you asked about (Microsoft). Microsoft's ticker is
MSFT. I will proceed with summarizing Microsoft's latest 8-K"*, and in the same message it calls
`edgar_recent_filings` with MSFT. But that message came with a tool call, and my agent loop only
shows the user the content of the *last* message (the one without tool calls). So the note was
there and got dropped. The divergence isn't really in the model's reasoning, it's in my loop. **Proposed
fix:** keep any text the model writes next to a tool call and add it to the final answer as a short
"Note:" line (or tell the skill to restate assumptions at the top of the answer). Then rerun M2.

## Other problems I found

O1 (poem request) failed because the model just wrote the poem. Nothing in my base prompt says to
turn down off-topic requests, and no skill loads for it, so the model did what it was asked. The fix
is one rule in the base prompt ("if it isn't about stocks, companies or the portfolio, say what you
can help with instead").

T2 passed the automatic rules, but two of its claims aren't backed by anything. It says Apple and
Microsoft had "none new since last briefing" when there was no last briefing at all (their newest
filings are more than two weeks old, so "nothing in the last two weeks" would have been true). It
also says Nvidia had "strong performance" when the price tool had failed and it had no price data.
The L1 briefing made similar mistakes, and one run gave the Nvidia filing date as October 25 (the
end of the quarter) instead of November 17. I added three wording rules to the briefing skill for
these. But they're the kind of mistake my number check can't catch, which is where the
investigation goes next.

The L1 stress test also turned up two problems on my side. On the first run it used up all 10
steps (my `.env` still said 10 while the test assumed 12), so when the number check flagged a
"73.5%" gross margin that wasn't in any tool result, there was no step left to retry. After I
raised the limit, the retry worked, but the check also flagged "$498.30" even though the price tool
said `498.3`. That's the same number written differently, so it was a false alarm from my checker.
It now compares numbers by value, and there's a unit test for it.

# 5. Independent Investigation (Option 5: Verification)

**Research question.** Does checking every number in the agent's answer against the tool results
reduce made-up numbers, and how much slower does it make the agent? Later I also want to see if a
second check for claims (not just numbers) catches mistakes like the ones in T2.

**Controlled experiment.** The only thing that changes is the verification setting:

1. **Off:** the answer goes straight to the user.
2. **Number check (v1):** every money amount, percent and decimal in the answer has to appear in a
   tool result. If not, the model gets one retry, and if the answer cites a filing it never read,
   the retry tells it exactly which `summarize_filing` call to make.
3. **Planned (v2):** check numbers against the raw source text instead of the subagent's notes, plus
   a claim check that compares statements like "no new filings" against the tool results.

Everything else stays the same: same model and quantization, temperature 0.2, the same seeds, the same
prompts, the same step limit, and cached data (`EDGAR_OFFLINE=1`, `AV_OFFLINE=1`) so every run sees
exactly the same filings, prices and news.

**Metrics.** (1) Unsupported numbers per answer, counted against the *raw* filing text and the data
tool results. I don't count the subagent's notes, otherwise I'd just be measuring the same thing the
check looks at. (2) The share of answers with at least one made-up number. (3) Errors caught by the
check, and false alarms (correct numbers it flags, from reading the flagged runs). (4) Run time and
the number of extra LLM calls. (5) Task pass rate on the test suite, so I can see if the check
breaks anything.

**Pilot run.** To try the setup I ran two prompts, three seeds each, with the check off and on
(12 runs, `eval/investigation.py`):

| Prompt | Check | Answers with a made-up number | Unsupported / total numbers | Avg. time |
|:------|:--|:--:|:--:|--:|
| P1: "Did any of my stocks file anything recently? Summarize the most important one." | off | 3 of 3 | 12 / 14 | 12.7 s |
| | on | 0 of 3 | 0 / 33 | 39.5 s |
| P3: "How did Apple do last quarter?" | off | 0 of 3 | 0 / 32 | 171.0 s |
| | on | 0 of 3 | 0 / 32 | 134.8 s |

With P1 and the check off, all three answers made up Apple's results, for example revenue of
"$128.5", "$112.3" and "$108.4" billion when the real number is $114.5 billion. With the check on,
every run got caught once, went back and read the filing, and ended up with real numbers. That cost
about 27 extra seconds per run. On P3 the model read the filing by itself every time, so the check
had nothing to catch. The L1 runs also gave me the first false alarm ("$498.30" vs `498.3`), which
I fixed, so false alarms are definitely worth measuring in the full experiment. The P3 times bounce around a lot because my laptop was swapping memory during
the runs, so I'll redo the timing when the machine is less loaded. Next I'll run the full
comparison on more prompts and seeds, and build the v2 claim check.
