"""
Permission gate. Every tool call (main agent AND subagent) goes through check_tool()
before it runs. The prompt also says "no trades" but I don't trust the prompt alone.

  allowed            read-only lookups
  approval_required  changes saved data -> human has to say yes first
  denied             trades, shell, anything not on a list
"""
from dataclasses import dataclass

# per agent, so the subagent only gets what it needs
ALLOWED = {
    "main": {"get_holdings", "get_prices", "find_news", "edgar_recent_filings", "edgar_lookup_company",
             "summarize_filing"},
    "filing_reader": {"edgar_filing_text"},
    "news_agent": {"get_news"},
}
APPROVAL_REQUIRED = {"update_watchlist"}
DENIED = {"place_trade", "buy_stock", "sell_stock", "execute_shell", "send_email", "transfer_money"}

# planned (not built yet): fred_series over a FRED MCP server


@dataclass(frozen=True)
class Decision:
    status: str  # allowed / approval_required / denied
    reason: str


def check_tool(name, agent="main"):
    if name in DENIED:
        return Decision("denied", "Trades and other prohibited actions are blocked (research-only agent)")
    if name in ALLOWED.get(agent, set()):
        return Decision("allowed", "Read-only research tool")
    if name in APPROVAL_REQUIRED and agent == "main":
        return Decision("approval_required", "Changes saved data, needs the user's approval")
    return Decision("denied", f"Tool '{name}' is not on the allow list for agent '{agent}'")
