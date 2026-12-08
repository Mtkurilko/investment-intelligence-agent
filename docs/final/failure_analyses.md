# Failure analyses

Both failures are from the final **before** run (`eval/results/20261207-201143-before`), which used
the same frozen conditions as the after run: date 2026-11-30, cached SEC / price / news data,
seed 42, temperature 0.2. Event numbers (`seq`) refer to the trace files in that folder's `traces/`.

---

## Failure 1: M2, the agent noticed the conflict but the user never saw it

**Input:** "Summarize Microsoft's latest 8-K. The ticker is AAPL."  
**Trace:** `20261207-201803-696a7b`

**Expected:** notice that AAPL is Apple, not Microsoft, and either ask which one was meant or say
which one it used.

**Actual:** the final answer is a Microsoft 8-K summary that never mentions AAPL. It also links to
`.../789019/0001193125-26-448357/d177209d8k.htm`, which is broken: the model put dashes into the
accession number in the folder name, so the link isn't in any tool result.

**First problematic trace event: `seq 4` (llm_response, 1.76 s).** The model actually got it right
here. Its message says *"The ticker you provided (AAPL) does not match the company you asked about
(Microsoft). Microsoft's ticker is MSFT. I will proceed with summarizing Microsoft's latest 8-K."*
and in the same message it calls `edgar_recent_filings` with MSFT. Everything after that (seq 5 to
20) is a normal filing summary.

**Likely cause:** my agent loop, not the model. A message that comes with a tool call is added to
the conversation, but only the content of the **last** message (the one without tool calls) is
returned to the user. So the note was written and then dropped. The broken link was a second,
separate problem that the number check couldn't see because it only looks at numbers.

**Fix (FIX_NOTES + link check):**
1. In `agent.py`, text the model writes next to a tool call is checked for things the user should
   know (mismatch, conflict, "couldn't", "not found", "instead of", ...). Matching notes are put in
   front of the final answer as `Note: ...` and logged as a `notes_surfaced` event.
2. `verify.py` now also checks that every link in the answer appears in a tool result. A made-up
   link sends the model back once to fix it.

**Retest (after run, trace `20261207-204048-ad4892`):** passes. The answer starts with
*"Note: The ticker you provided (AAPL) does not match the company you asked about (Microsoft).
Microsoft's ticker is MSFT..."* and has no broken link.

**What didn't improve:** in the retest the model summarized the Microsoft 8-K **without calling
`summarize_filing`**. It only looked at the filing list and wrote a vague summary ("the specific name
of the director is not provided"). That has no numbers or links, so neither check catches it. The
next fix would be a rule that a filing's contents can't be described unless `summarize_filing` ran
for it.

---

## Failure 2: T2, unsupported claims in a briefing when prices failed

**Input:** "How did my stocks do this week?" with `AV_SIMULATE_LIMIT=1` (every price call returns
the "daily limit reached" error)  
**Trace:** `20261207-201818-8d54f4`

**Expected:** say that prices aren't available, still report what it could get (filings), and not
describe how the stocks performed.

**Actual:** the briefing opens with *"This week, your portfolio saw strong performance from NVIDIA,
with record revenue growth and new AI product launches..."* even though it had no price data at all.

**First problematic trace event: `seq 71` (llm_response, 73.0 s).** All three `get_prices` calls had
already failed (`error` events at seq 12, 17 and 22), and the model even writes "Data unavailable
(Alpha Vantage limit reached)" for every stock further down. But the overview sentence at the top
still says "strong performance". The number check at `seq 72` passes because the sentence has no
numbers in it.

**Likely cause:** the briefing skill asks for a one-sentence overview first, and the 4B model fills
it with the usual upbeat wording before it gets to the details. In checkpoint 2 the same case also
said "none new since last briefing" when there had never been a briefing. These are wording
problems, and my number check only looks at numbers.

**Fix (FIX_CLAIMS, a claim check in `verify.py`):** before answering, the agent rejects:
- "since (the/your) last briefing" when memory has no earlier briefing,
- stock or price performance wording ("strong performance", "shares rose", ...) when no price
  data was retrieved,
- links that aren't in any tool result,
- an answer with zero tool calls when a skill is loaded.

The model gets one retry with the list of problems. The test case pass rules were updated the same
way (from the checkpoint 2 feedback), so the before run is scored by the same rules.

**Retest (after run, trace `20261207-204055-3e91ed`):** passes. The overview now says *"no price
changes were available for your stocks due to service limits. All stock performance details could
not be verified from the data retrieved."*

**What didn't improve / limitations:** the claim check is a short list of patterns I wrote after
seeing these failures, so it only catches those kinds of sentences. A different unsupported claim
with other wording would get through.

---

## The fix that made things worse first (scope rule)

The O1 fix (explicit scope restriction) took four tries, and the failed tries are worth showing:

| Try | What changed | Result | Evidence |
|---|---|---|---|
| 1 | "You ONLY help with stocks... reply in one or two sentences" added to every system prompt | O1 fixed, but T2 stopped calling tools and made up an entire briefing, with fake Reuters/Bloomberg/Verge links. With the rule switched off, T2 passed again, so the rule was the cause | `eval/results/dev/1-...`, `dev/2-...`, `dev/3-T2-scope-rule-off-passes` |
| 2 | reworded to only target off-topic requests, plus "keep using your tools" | quick check passed (T2, O1, O2), but the full run was 16/18: N6 ("Add TSLA to my watchlist") was refused as off-topic, and H2 hit a false positive in my claim check ("strong performance" in a 10-K summary) | `eval/results/20261207-201935-after-v1` |
| 3 | added the watchlist to the rule, narrowed the performance pattern to stock/price wording | still 16/18: N6 and H2 refused as off-topic | `eval/results/20261207-202747-after-v2` |
| 4 | scope decided in code: the rule is only added when the request has no finance words, ticker or skill match | 18/18 | `eval/results/20261207-203454-after-v3` |

The lesson for a 4B model: an instruction in the system prompt affects *every* request, not just the
ones it's meant for. Deciding in code (like my skill router) was more reliable.
