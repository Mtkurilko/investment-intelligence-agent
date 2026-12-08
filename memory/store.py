"""
SQLite memory: holdings, watchlist and past answers ("briefings").

All portfolio data here is SYNTHETIC (data/seed_portfolio.json), not a real account.

Two retrieval modes so I can compare them later for the memory experiment:
  full      - dump everything into the prompt (the starter's baseline)
  selective - only the holdings the request is actually about + the last
              briefing for those tickers
"""
import json
import os
import re
import sqlite3
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB = ROOT / "data" / "agent.db"
SEED_FILE = ROOT / "data" / "seed_portfolio.json"

SCHEMA = """
create table if not exists holdings (
    ticker text primary key,
    company text,
    shares real,
    note text
);
create table if not exists watchlist (
    ticker text primary key,
    added_at text,
    reason text
);
create table if not exists briefings (
    id integer primary key autoincrement,
    trace_id text,
    created_at text,
    request text,
    tickers text,
    answer text
);
"""

# words that mean "look at everything I own"
PORTFOLIO_WORDS = ("my portfolio", "my holdings", "my stocks", "i own", "my positions", "everything i")
CHANGE_WORDS = ("since last", "changed", "what's new", "whats new", "anything new", "since my last")


def connect(path=None):
    path = Path(path or os.getenv("AGENT_DB", DEFAULT_DB))
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    seed_if_empty(conn)
    return conn


def seed_if_empty(conn):
    if conn.execute("select count(*) from holdings").fetchone()[0] > 0:
        return
    if not SEED_FILE.exists():
        return
    seed = json.loads(SEED_FILE.read_text(encoding="utf-8"))
    for h in seed["holdings"]:
        conn.execute("insert into holdings values (?,?,?,?)",
                     (h["ticker"], h["company"], h["shares"], h.get("note", "")))
    for w in seed.get("watchlist", []):
        conn.execute("insert into watchlist values (?,?,?)",
                     (w["ticker"], datetime.now().isoformat(timespec="seconds"), w.get("reason", "")))
    conn.commit()


def get_holdings(conn):
    return [dict(r) for r in conn.execute("select * from holdings order by ticker")]


def get_watchlist(conn):
    return [dict(r) for r in conn.execute("select * from watchlist order by ticker")]


def update_watchlist(conn, action, ticker, reason=""):
    ticker = ticker.upper()
    if action == "add":
        conn.execute("insert or replace into watchlist values (?,?,?)",
                     (ticker, datetime.now().isoformat(timespec="seconds"), reason))
    elif action == "remove":
        cur = conn.execute("delete from watchlist where ticker = ?", (ticker,))
        if cur.rowcount == 0:
            conn.commit()
            return {"ok": False, "message": f"{ticker} was not on the watchlist"}
    else:
        raise ValueError("action must be 'add' or 'remove'")
    conn.commit()
    return {"ok": True, "watchlist": [w["ticker"] for w in get_watchlist(conn)]}


def save_briefing(conn, trace_id, request, tickers, answer):
    conn.execute("insert into briefings (trace_id, created_at, request, tickers, answer) values (?,?,?,?,?)",
                 (trace_id, datetime.now().isoformat(timespec="seconds"), request, ",".join(tickers), answer))
    conn.commit()


def last_briefing(conn, ticker):
    row = conn.execute("select created_at, request, answer from briefings where ',' || tickers || ',' like ? "
                       "order by id desc limit 1", (f"%,{ticker},%",)).fetchone()
    return dict(row) if row else None


def tickers_mentioned(conn, text):
    """Which known tickers/companies does the request talk about?"""
    lowered = text.lower()
    found = []
    known = get_holdings(conn) + [{"ticker": w["ticker"], "company": ""} for w in get_watchlist(conn)]
    for h in known:
        words = re.findall(r"[a-z]+", h["company"].lower())
        first_word = words[0] if words else None  # "apple", "nvidia", "microsoft"
        if re.search(rf"\b{h['ticker'].lower()}\b", lowered) or (first_word and first_word in lowered):
            if h["ticker"] not in found:
                found.append(h["ticker"])
    return found


def retrieve_memory(conn, request, mode=None):
    """Returns (memory_dict, reason). The reason goes in the trace so I can see
    why something was or wasn't pulled in."""
    mode = (mode or os.getenv("MEMORY_MODE", "selective")).lower()
    holdings = get_holdings(conn)
    watch = [w["ticker"] for w in get_watchlist(conn)]

    if mode == "full":
        last = conn.execute("select created_at, request from briefings order by id desc limit 5").fetchall()
        return ({"holdings": holdings, "watchlist": watch, "recent_requests": [dict(r) for r in last],
                 "note": "synthetic portfolio"}, "full mode: everything included")

    mentioned = tickers_mentioned(conn, request)
    wants_all = any(p in request.lower() for p in PORTFOLIO_WORDS)
    if wants_all:
        chosen = holdings
        reason = "request is about the whole portfolio"
    elif mentioned:
        chosen = [h for h in holdings if h["ticker"] in mentioned]
        reason = f"request mentions {', '.join(mentioned)}"
    else:
        chosen = []
        reason = "no saved holdings are relevant to this request"

    memory = {"note": "synthetic portfolio"}
    if chosen:
        memory["holdings"] = [{"ticker": h["ticker"], "company": h["company"], "shares": h["shares"]} for h in chosen]
    # Only the DATE of the last briefing by default. When I passed the old answer text
    # the 4B model just repeated it without calling any tools (see
    # docs/failure_traces/stale_memory_no_tool_call.jsonl). The old text only goes in
    # if the user is actually asking what changed.
    wants_diff = any(w in request.lower() for w in CHANGE_WORDS)
    prev = {}
    for t in [h["ticker"] for h in chosen] or mentioned:
        b = last_briefing(conn, t)
        if b:
            prev[t] = {"date": b["created_at"]}
            if wants_diff:
                prev[t]["previous_answer"] = b["answer"][:400]
    if prev:
        memory["last_briefings"] = prev
        memory["last_briefings_note"] = "old answers, may be out of date, always use tools for current facts"
        reason += " + last briefing " + ("text (user asked what changed)" if wants_diff else "dates only")
    return memory, reason
