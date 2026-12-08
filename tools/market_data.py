"""
Prices from Alpha Vantage (free key, 25 requests a day, max 1 per second) and
news from the GDELT DOC API (free, no key).

News was supposed to come from Alpha Vantage too (that's what my proposal says),
but NEWS_SENTIMENT turned out to be a premium-only endpoint for a free key, so
I switched news to GDELT. GDELT only gives headlines + source + date, no summary.

Every response is cached under data/cache/ with the time it was fetched. A cached
answer is reused for 12 hours, and with AV_OFFLINE=1 the cache is used no matter
how old (for repeatable eval runs).

Errors (no key, rate limit, network) are raised as MarketDataError and turned into
{"error": ...} for the agent, so it can say what it couldn't get instead of making
something up.
"""
import hashlib
import json
import os
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

import certifi

from settings import now

ROOT = Path(__file__).resolve().parent.parent
CACHE_DIR = ROOT / "data" / "cache" / "alphavantage"
NEWS_CACHE_DIR = ROOT / "data" / "cache" / "gdelt"
BASE_URL = "https://www.alphavantage.co/query"
GDELT_URL = "https://api.gdeltproject.org/api/v2/doc/doc"
TTL = 12 * 3600

# GDELT searches text, so it needs the company name, not the ticker
COMPANY_NAMES = {"AAPL": "Apple", "NVDA": "Nvidia", "MSFT": "Microsoft", "AMD": "AMD", "TSLA": "Tesla",
                 "GOOGL": "Alphabet", "AMZN": "Amazon", "META": "Meta Platforms"}

_last_call = {}


def _throttle(api, gap):
    # Alpha Vantage allows 1 request/second. GDELT says 1 every 5 seconds but in practice
    # it still returned 429s at 6-8 s gaps, so I use 10
    wait = _last_call.get(api, 0) + gap - time.time()
    if wait > 0:
        time.sleep(wait)
    _last_call[api] = time.time()
SSL_CTX = ssl.create_default_context(cafile=certifi.where())


class MarketDataError(Exception):
    pass


def _cache_file(params):
    key = json.dumps(params, sort_keys=True)  # no api key in here
    return CACHE_DIR / (hashlib.sha1(key.encode()).hexdigest()[:16] + ".json")


def av_request(params):
    """One Alpha Vantage call, with the cache in front of it."""
    if os.getenv("AV_SIMULATE_LIMIT") == "1":
        # fault injection for the tool-failure test case: acts like the 25/day limit was hit
        raise MarketDataError("Alpha Vantage: daily request limit reached (simulated for testing)")
    path = _cache_file(params)
    offline = os.getenv("AV_OFFLINE") == "1"
    if path.exists():
        cached = json.loads(path.read_text(encoding="utf-8"))
        if offline or time.time() - cached["fetched_at"] < TTL:
            return cached["body"], cached["fetched"]
    if offline:
        raise MarketDataError("AV_OFFLINE=1 and nothing cached for this request")

    key = os.getenv("ALPHA_VANTAGE_KEY", "").strip()
    if not key:
        raise MarketDataError("ALPHA_VANTAGE_KEY is not set, so prices and news are unavailable")

    url = BASE_URL + "?" + urllib.parse.urlencode({**params, "apikey": key})
    _throttle("av", 1.2)
    try:
        with urllib.request.urlopen(url, timeout=20, context=SSL_CTX) as resp:
            body = json.loads(resp.read())
    except Exception as exc:
        raise MarketDataError(f"Alpha Vantage request failed: {type(exc).__name__}") from exc

    # rate limit / bad key responses come back as 200 with a message instead of data
    for k in ("Note", "Information", "Error Message"):
        if k in body and len(body) <= 2:
            raise MarketDataError(f"Alpha Vantage: {body[k][:200]}")

    fetched = datetime.now().strftime("%Y-%m-%d %H:%M")
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"params": params, "fetched_at": time.time(), "fetched": fetched, "body": body}),
                    encoding="utf-8")
    return body, fetched


def get_prices(ticker, days=5):
    """Latest close and the change over the last `days` trading days."""
    body, fetched = av_request({"function": "TIME_SERIES_DAILY", "symbol": ticker, "outputsize": "compact"})
    series = body.get("Time Series (Daily)")
    if not series:
        raise MarketDataError(f"no price data for {ticker}")
    dates = sorted(series, reverse=True)
    days = max(1, min(int(days), 30))
    if len(dates) <= days:
        raise MarketDataError(f"not enough price history for {ticker}")
    last, before = dates[0], dates[days]
    close = float(series[last]["4. close"])
    prev = float(series[before]["4. close"])
    window = [series[d] for d in dates[:days + 1]]
    return {
        "ticker": ticker,
        "last_close": round(close, 2),
        "last_date": last,
        "close_before": round(prev, 2),
        "date_before": before,
        "change_pct": round((close - prev) / prev * 100, 2),
        "high": round(max(float(d["2. high"]) for d in window), 2),
        "low": round(min(float(d["3. low"]) for d in window), 2),
        "source": "Alpha Vantage TIME_SERIES_DAILY",
        "fetched": fetched,
    }


def get_news(ticker, days=7, limit=50):
    """Recent headlines that mention the company (GDELT). Cached like the price data."""
    if os.getenv("AV_SIMULATE_LIMIT") == "1":
        # the tool-failure case knocks out all market data, news included
        raise MarketDataError("news source unavailable (simulated for testing)")
    name = COMPANY_NAMES.get(ticker, ticker)
    # ticker or "<name> stock/shares/earnings/CEO" kept far more on-topic headlines than just the name
    query = (f'({ticker} OR "{name} stock" OR "{name} shares" OR "{name} earnings" OR "{name} CEO") '
             'sourcelang:english')
    params = {"query": query, "mode": "artlist", "format": "json", "timespan": f"{int(days)}d",
              "maxrecords": str(limit), "sort": "datedesc"}
    path = NEWS_CACHE_DIR / (hashlib.sha1(json.dumps(params, sort_keys=True).encode()).hexdigest()[:16] + ".json")
    offline = os.getenv("AV_OFFLINE") == "1"
    body = None
    if path.exists():
        cached = json.loads(path.read_text(encoding="utf-8"))
        if offline or time.time() - cached["fetched_at"] < TTL:
            body, fetched = cached["body"], cached["fetched"]
    if body is None:
        if offline:
            raise MarketDataError("AV_OFFLINE=1 and no cached news for this request")
        url = GDELT_URL + "?" + urllib.parse.urlencode(params)
        for attempt in range(2):
            _throttle("gdelt", 10)
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "InvestmentIntelAgent/0.1 (student project)"})
                with urllib.request.urlopen(req, timeout=25, context=SSL_CTX) as resp:
                    raw = resp.read().decode("utf-8", errors="replace")
            except urllib.error.HTTPError as exc:
                # 429 = GDELT rate limit, comes with the same "Please limit requests" text
                raw = exc.read().decode("utf-8", errors="replace") if exc.code == 429 else ""
                if not raw:
                    raise MarketDataError(f"news request failed: HTTP {exc.code}") from exc
            except Exception as exc:
                raise MarketDataError(f"news request failed: {type(exc).__name__}") from exc
            if raw.strip().startswith("{"):
                body = json.loads(raw)
                break
            # GDELT answers with plain text when it's rate limiting ("Please limit requests...")
            if "limit requests" in raw and attempt == 0:
                time.sleep(20)
                continue
            if "limit requests" in raw:
                raise MarketDataError("news source (GDELT) is rate limiting requests right now")
            raise MarketDataError(f"news source error: {raw.strip()[:120]}")
        fetched = datetime.now().strftime("%Y-%m-%d %H:%M")
        NEWS_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"params": params, "fetched_at": time.time(), "fetched": fetched, "body": body}),
                        encoding="utf-8")

    articles = []
    for item in body.get("articles", []):
        title = item.get("title", "").replace(" ,", ",").replace(" :", ":").replace(" - ", "-").strip()
        # rough relevance: is the company actually in the headline?
        in_title = name.lower() in title.lower() or ticker.lower() in title.lower().split()
        articles.append({"title": title, "source": item.get("domain", ""), "url": item.get("url", ""),
                         "published": item.get("seendate", "")[:8], "summary": "",
                         "relevance": 1.0 if in_title else 0.1, "sentiment": ""})
    since = (now() - timedelta(days=days)).strftime("%Y%m%d")
    return {"ticker": ticker, "since": since, "articles": articles, "fetched": fetched,
            "source": "GDELT DOC 2.0 API"}
