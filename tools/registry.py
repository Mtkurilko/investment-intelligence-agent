"""
Tools the main agent can see, and where each one actually runs:

  get_holdings          local, SQLite memory
  update_watchlist      local, SQLite memory (needs approval)
  get_prices            local, Alpha Vantage (cached)
  find_news             delegates to the news_agent subagent (which calls GDELT)
  edgar_recent_filings  MCP -> EDGAR server
  edgar_lookup_company  MCP -> EDGAR server
  summarize_filing      delegates to the filing_reader subagent

The main agent does NOT get edgar_filing_text or get_news, only the subagents do.
"""
import json
import re
from pathlib import Path

from mcp_integration.client import call_mcp_tool, mcp_tools_as_schemas
from memory import store
from subagents.filing_reader import run_filing_reader
from subagents.news_agent import run_news_agent
from tools.market_data import MarketDataError, get_prices

TICKER_RE = re.compile(r"^[A-Z][A-Z.\-]{0,5}$")
ACCESSION_RE = re.compile(r"^\d{10}-\d{2}-\d{6}$")
SCHEMA_BACKUP = Path(__file__).resolve().parent.parent / "data" / "mcp_edgar_tools.json"

# which MCP tools the MAIN agent gets
MAIN_MCP_TOOLS = {"recent_filings", "lookup_company"}

LOCAL_SCHEMAS = [
    {"type": "function", "function": {
        "name": "get_holdings",
        "description": "Get the user's saved (synthetic) stock holdings and watchlist.",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "get_prices",
        "description": "Latest closing price for a ticker and how much it changed over the last few trading days.",
        "parameters": {"type": "object", "properties": {
            "ticker": {"type": "string", "description": "Stock ticker, e.g. AAPL"},
            "days": {"type": "integer", "description": "Trading days to look back (default 5 = one week)"}},
            "required": ["ticker"]}}},
    {"type": "function", "function": {
        "name": "find_news",
        "description": ("Find the recent news stories that matter for one or more tickers. "
                        "A news subagent filters out old and unrelated articles."),
        "parameters": {"type": "object", "properties": {
            "tickers": {"type": "array", "items": {"type": "string"}, "description": "e.g. [\"AAPL\", \"NVDA\"]"},
            "days": {"type": "integer", "description": "How many days back (default 7)"}},
            "required": ["tickers"]}}},
    {"type": "function", "function": {
        "name": "summarize_filing",
        "description": ("Read one SEC filing and return its key points, important numbers and risks. "
                        "Get the accession_number from edgar_recent_filings first."),
        "parameters": {"type": "object", "properties": {
            "ticker": {"type": "string", "description": "Stock ticker, e.g. AAPL"},
            "accession_number": {"type": "string", "description": "Like 0000320193-26-000024"}},
            "required": ["ticker", "accession_number"]}}},
    {"type": "function", "function": {
        "name": "update_watchlist",
        "description": "Add or remove a ticker on the user's watchlist. The user must approve this.",
        "parameters": {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["add", "remove"]},
            "ticker": {"type": "string"},
            "reason": {"type": "string"}},
            "required": ["action", "ticker"]}}},
]

_schemas = None


def get_tool_schemas():
    """MCP tool definitions come from the server itself (list_tools), not hardcoded.
    If the server can't be reached I fall back to the last list I got from it, so the
    agent still starts and the failure shows up when a tool is actually called."""
    global _schemas
    if _schemas is None:
        try:
            mcp = mcp_tools_as_schemas("edgar", only=MAIN_MCP_TOOLS)
            SCHEMA_BACKUP.parent.mkdir(parents=True, exist_ok=True)
            SCHEMA_BACKUP.write_text(json.dumps(mcp, indent=1), encoding="utf-8")
        except Exception:
            mcp = json.loads(SCHEMA_BACKUP.read_text(encoding="utf-8")) if SCHEMA_BACKUP.exists() else []
        _schemas = mcp + LOCAL_SCHEMAS
    return _schemas


def clean_ticker(value):
    t = str(value or "").upper().strip().lstrip("$")
    if not TICKER_RE.match(t):
        raise ValueError(f"'{value}' doesn't look like a stock ticker")
    return t


def execute_tool(name, args, tracer=None, model=None):
    if name == "get_holdings":
        conn = store.connect()
        return {"holdings": store.get_holdings(conn),
                "watchlist": [w["ticker"] for w in store.get_watchlist(conn)],
                "note": "synthetic test portfolio"}

    if name == "get_prices":
        try:
            return get_prices(clean_ticker(args.get("ticker")), days=args.get("days") or 5)
        except MarketDataError as exc:
            return {"error": str(exc)}

    if name == "find_news":
        tickers = args.get("tickers") or ([args["ticker"]] if args.get("ticker") else [])
        if isinstance(tickers, str):
            tickers = [t for t in re.split(r"[,\s]+", tickers) if t]
        if not tickers:
            raise ValueError("tickers is required, e.g. [\"AAPL\"]")
        days = max(1, min(int(args.get("days") or 7), 30))
        return run_news_agent([clean_ticker(t) for t in tickers], days=days, tracer=tracer, model=model)

    if name == "edgar_recent_filings":
        clean = {"ticker": clean_ticker(args.get("ticker"))}
        if args.get("form_type"):
            form = str(args["form_type"]).upper().replace(" ", "")
            if form in ("8K", "10Q", "10K"):
                form = form[:-1] + "-" + form[-1]
            if form not in ("8-K", "10-Q", "10-K"):
                raise ValueError("form_type must be 8-K, 10-Q or 10-K")
            clean["form_type"] = form
        clean["limit"] = max(1, min(int(args.get("limit") or 5), 10))
        if str(args.get("earnings_only", "")).lower() in ("true", "1"):
            clean["earnings_only"] = True
        result = call_mcp_tool("edgar", "recent_filings", clean, tracer=tracer)
        if result.get("filings"):
            # without this the 4B model often wrote the summary straight from the list
            # (and made up the numbers), see docs/failure_traces/made_up_numbers_skipped_subagent.jsonl
            result["next_step"] = ("This is only a list. To say what a filing contains, call "
                                   "summarize_filing with this ticker and the filing's accession_number.")
        return result

    if name == "edgar_lookup_company":
        return call_mcp_tool("edgar", "lookup_company", {"ticker": clean_ticker(args.get("ticker"))}, tracer=tracer)

    if name == "summarize_filing":
        acc = str(args.get("accession_number", "")).strip()
        if not ACCESSION_RE.match(acc):
            raise ValueError("accession_number should look like 0000320193-26-000024 (get it from edgar_recent_filings)")
        return run_filing_reader(clean_ticker(args.get("ticker")), acc, tracer=tracer, model=model)

    if name == "update_watchlist":
        action = args.get("action")
        if action not in ("add", "remove"):
            raise ValueError("action must be 'add' or 'remove'")
        ticker = clean_ticker(args.get("ticker"))
        result = store.update_watchlist(store.connect(), action, ticker, str(args.get("reason", ""))[:200])
        if tracer:
            tracer.log("memory_write", table="watchlist", action=action, ticker=ticker, ok=result.get("ok"))
        return result

    raise ValueError(f"Unknown tool: {name}")
