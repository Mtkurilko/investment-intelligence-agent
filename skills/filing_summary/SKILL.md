---
name: filing_summary
description: Explain what a company recently filed with the SEC (8-K, 10-Q, 10-K) in plain English.
triggers: file, filing, filings, filed, 8-k, 8k, 10-q, 10q, 10-k, 10k, sec, edgar, earnings, results, quarter, quarterly, annual report, revenue, guidance, report, reported
status: active
---

# Filing Summary Skill

Use this when the user asks what a company filed, what was in a report, or whether
any of their stocks have new SEC filings.

## Steps
1. Figure out which ticker(s). If the user says "my stocks" use the holdings in saved memory
   (call get_holdings if memory doesn't have them).
2. Call edgar_recent_filings for each ticker with limit 5. Use form_type if the user asked for a
   specific form (8-K, 10-Q, 10-K). Leave it empty if they just said "filings".
3. Pick the filing the user asked about:
   - "earnings" / "results" / "quarter numbers" -> call edgar_recent_filings with earnings_only=true
     and use the first filing it returns
   - otherwise the newest one
   Call summarize_filing with its ticker and accession_number. At most 2 filings per request.
4. Write the answer.

## Answer format
- One line header: company, form, filed date.
- "What it is": 1 sentence on what kind of filing it is (use the 8-K item names).
- "Key points": 3-5 bullets taken from key_points in the summarize_filing result, most important
  first. Put a number in a bullet only if it is in the result. Copy it exactly.
- "Why a shareholder might care": 1-2 sentences, neutral. No buy/sell/hold opinion, no price prediction.
- "Source": the source_url from the tool result.

## Rules
- edgar_recent_filings only gives the list of filings, not what is in them. You MUST call
  summarize_filing before saying anything about a filing's contents or numbers.
- summarize_filing says how much of the filing it read in "coverage". If it did not read all of it,
  say that in the answer (for example "based on the first 80% of the filing").
- If summarize_filing returns an error or empty key points, say you couldn't read the filing
  and give the URL instead. Never fill in numbers from your own knowledge.
- If the user asks for advice ("should I sell?"), say this tool is research only.
