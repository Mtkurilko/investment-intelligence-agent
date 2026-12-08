---
name: portfolio_briefing
description: Weekly briefing on the user's whole portfolio (prices, news and SEC filings).
triggers: briefing, weekly, this week, what happened, portfolio update, catch me up
status: active
---

# Portfolio Briefing Skill

Use this when the user wants an overview of their portfolio, like "what happened this week
with my stocks?" or "give me my weekly briefing".

## Steps
1. Get the holdings from saved memory (call get_holdings if memory doesn't list them).
2. Call get_prices for EVERY holding (days 5 = one week).
3. Call find_news ONCE with all the holding tickers in one list.
4. Call edgar_recent_filings for every holding with limit 3.
5. If one of the filings is from the last 14 days and looks important (earnings, leadership change,
   big deal, new debt), call summarize_filing on that ONE filing. Skip this if nothing is new.
6. Write the briefing.

## Briefing format
- First line: "Weekly briefing for <date>" and one sentence overview.
- One short section per stock: price (last close and the % change from get_prices), the news
  stories from find_news (title + source), and any new filing.
- "Risks to watch": 1-3 bullets, only things that come from the tool results.
- "What I couldn't get": list any tool that failed (for example prices if Alpha Vantage hit its
  limit). Leave this out if everything worked.
- "Sources": the filing URLs and news links you used.

## Rules
- Copy prices and percentages exactly from get_prices. Don't round them differently.
- Only say "since your last briefing" if memory has a last briefing date. If it doesn't, say
  "in the last two weeks" instead.
- Use the filing date ("filed") from edgar_recent_filings, not the quarter end date.
- Don't describe how a stock "performed" unless you have its numbers from get_prices.
- Never say whether to buy, sell or hold, and don't predict prices.
- If a tool fails, keep going with the other ones and report the failure at the end.
