"""
EDGAR MCP server (stdio).

The agent never calls SEC EDGAR directly. It goes through this server so the
filing lookups are a real MCP connection (tools are listed + called over MCP).

Run by itself to check it starts:   python mcp_servers/edgar_server.py
Normally mcp_integration/client.py launches it as a subprocess.

SEC wants a User-Agent with your name + email, set SEC_USER_AGENT in .env.
Responses are cached in data/cache/edgar so I don't hammer the API while testing.
Set EDGAR_OFFLINE=1 to only use the cache (for repeatable test runs).
"""
import hashlib
import json
import os
import re
import ssl
import sys
import time
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

import certifi
from mcp.server.fastmcp import FastMCP

ROOT = Path(__file__).resolve().parent.parent
CACHE_DIR = ROOT / "data" / "cache" / "edgar"
USER_AGENT = os.getenv("SEC_USER_AGENT") or "InvestmentIntelAgent student-project contact@example.com"
OFFLINE = os.getenv("EDGAR_OFFLINE", "0") == "1"
# python.org builds on mac don't ship CA certs, so use certifi's bundle
SSL_CTX = ssl.create_default_context(cafile=certifi.where())

# what the common 8-K item numbers mean, so the model doesn't have to guess
EIGHT_K_ITEMS = {
    "1.01": "Entry into a Material Definitive Agreement",
    "1.02": "Termination of a Material Definitive Agreement",
    "2.01": "Completion of Acquisition or Disposition of Assets",
    "2.02": "Results of Operations and Financial Condition (earnings)",
    "2.03": "Creation of a Direct Financial Obligation (new debt)",
    "2.05": "Costs Associated with Exit or Disposal Activities (layoffs/restructuring)",
    "2.06": "Material Impairments",
    "3.01": "Notice of Delisting",
    "5.02": "Departure/Election of Directors or Officers",
    "5.03": "Amendments to Articles or Bylaws",
    "5.07": "Submission of Matters to a Vote of Security Holders",
    "7.01": "Regulation FD Disclosure",
    "8.01": "Other Events",
    "9.01": "Financial Statements and Exhibits",
}

# how long a cached response is good for (seconds)
TTL_TICKERS = 7 * 24 * 3600
TTL_SUBMISSIONS = 6 * 3600
TTL_DOCUMENT = 365 * 24 * 3600  # filed documents don't change

mcp = FastMCP("edgar", log_level="WARNING")


# ---------- http + cache ----------

def _cache_path(url):
    key = hashlib.sha1(url.encode()).hexdigest()[:16]
    return CACHE_DIR / f"{key}.json"


def fetch(url, ttl, as_json=True):
    path = _cache_path(url)
    if path.exists():
        cached = json.loads(path.read_text(encoding="utf-8"))
        if OFFLINE or time.time() - cached["fetched_at"] < ttl:
            return cached["body"]
    if OFFLINE:
        raise RuntimeError(f"EDGAR_OFFLINE=1 and nothing cached for {url}")

    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept-Encoding": "identity"})
    with urllib.request.urlopen(req, timeout=20, context=SSL_CTX) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    body = json.loads(raw) if as_json else raw

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"url": url, "fetched_at": time.time(),
                                "fetched": time.strftime("%Y-%m-%d %H:%M"), "body": body}),
                    encoding="utf-8")
    return body


def lookup_cik(ticker):
    ticker = ticker.upper().strip()
    data = fetch("https://www.sec.gov/files/company_tickers.json", TTL_TICKERS)
    for row in data.values():
        if row["ticker"].upper() == ticker:
            return row["cik_str"], row["title"]
    return None, None


def get_submissions(cik):
    return fetch(f"https://data.sec.gov/submissions/CIK{int(cik):010d}.json", TTL_SUBMISSIONS)


def filing_folder(cik, accession):
    return f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accession.replace('-', '')}"


# ---------- html -> text ----------

class _TextGrabber(HTMLParser):
    BLOCKS = {"p", "div", "br", "tr", "li", "h1", "h2", "h3", "h4", "table", "section"}

    def __init__(self):
        super().__init__()
        self.parts = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "ix:header"):
            self.skip += 1
        elif tag in self.BLOCKS:
            self.parts.append("\n")
        elif tag == "td":
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "ix:header"):
            self.skip = max(0, self.skip - 1)
        elif tag in self.BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def html_to_text(html):
    # the inline XBRL header is a big hidden blob of tags, drop it first
    html = re.sub(r"<ix:header>.*?</ix:header>", " ", html, flags=re.S | re.I)
    grabber = _TextGrabber()
    grabber.feed(html)
    text = "".join(grabber.parts).replace("\xa0", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text)
    return text.strip()


SECTION_PATTERNS = {
    # 10-Q: MD&A is Item 2, ends at Item 3
    "10-Q": (r"item\s*2\.?\s*[-:]?\s*management.s\s+discussion", r"item\s*3\.?\s*[-:]?\s*quantitative"),
    # 10-K: MD&A is Item 7, ends at Item 7A
    "10-K": (r"item\s*7\.?\s*[-:]?\s*management.s\s+discussion", r"item\s*7a\.?"),
}


def extract_mdna(text, form):
    """Cut a 10-Q/10-K down to the MD&A section. The first match is usually the
    table of contents, so take the start that gives the longest section."""
    if form not in SECTION_PATTERNS:
        return text
    start_pat, end_pat = SECTION_PATTERNS[form]
    best = None
    for m in re.finditer(start_pat, text, flags=re.I):
        end = re.search(end_pat, text[m.end():], flags=re.I)
        stop = m.end() + end.start() if end else len(text)
        if best is None or (stop - m.start()) > (best[1] - best[0]):
            best = (m.start(), stop)
    if best and best[1] - best[0] > 2000:
        return text[best[0]:best[1]]
    return text


def trim_8k_cover(text):
    # 8-K cover pages are all checkboxes and addresses, the real content starts at "Item x.xx"
    m = re.search(r"item\s*\d\.\d\d", text, flags=re.I)
    return text[m.start():] if m else text


def press_release_exhibits(folder, accession):
    """Find EX-99.x documents (press releases etc.) in an 8-K. File names are all over
    the place (q2fy27pr.htm, ex99-1.htm, ...) so read the type column from the index page."""
    index_html = fetch(f"{folder}/{accession}-index.htm", TTL_DOCUMENT, as_json=False)
    found = []
    for row in index_html.split("<tr")[1:]:
        if re.search(r">\s*EX-99", row):
            href = re.search(r'href="[^"]*/([^/"]+\.html?)"', row)
            if href and href.group(1) not in found:
                found.append(href.group(1))
    return found


# ---------- MCP tools ----------

@mcp.tool()
def lookup_company(ticker: str) -> dict:
    """Find a company's SEC CIK number and official name from its stock ticker."""
    cik, name = lookup_cik(ticker)
    if not cik:
        return {"error": f"No SEC company found for ticker {ticker}"}
    return {"ticker": ticker.upper(), "cik": cik, "name": name}


@mcp.tool()
def recent_filings(ticker: str, form_type: str = "", limit: int = 5, earnings_only: bool = False) -> dict:
    """List a company's most recent SEC filings (newest first).
    form_type can be "8-K", "10-Q", "10-K" or empty for those three combined.
    Set earnings_only=true to only get earnings releases (8-K item 2.02)."""
    cik, name = lookup_cik(ticker)
    if not cik:
        return {"error": f"No SEC company found for ticker {ticker}"}
    limit = max(1, min(int(limit), 10))
    wanted = {form_type.upper().strip()} if form_type else {"8-K", "10-Q", "10-K"}
    if earnings_only:
        wanted = {"8-K"}

    recent = get_submissions(cik)["filings"]["recent"]
    rows = []
    for i, form in enumerate(recent["form"]):
        if form not in wanted:
            continue
        acc = recent["accessionNumber"][i]
        row = {
            "form": form,
            "filed": recent["filingDate"][i],
            "report_date": recent["reportDate"][i],
            "accession_number": acc,
            "url": f"{filing_folder(cik, acc)}/{recent['primaryDocument'][i]}",
        }
        items = [x for x in recent.get("items", [""] * len(recent["form"]))[i].split(",") if x]
        if earnings_only and "2.02" not in items:
            continue
        if items:
            row["items"] = [f"{x} {EIGHT_K_ITEMS.get(x, '')}".strip() for x in items]
            # the 4B model kept missing "2.02" in the items list, a plain flag works better
            row["earnings_release"] = "2.02" in items
        rows.append(row)
        if len(rows) >= limit:
            break
    return {"ticker": ticker.upper(), "company": name, "cik": cik, "filings": rows,
            "source": "SEC EDGAR submissions API"}


@mcp.tool()
def filing_text(ticker: str, accession_number: str, max_chars: int = 24000) -> dict:
    """Get the readable text of one filing. For 8-Ks the press release exhibit (EX-99)
    is included. For 10-Q/10-K only the MD&A section is returned."""
    cik, name = lookup_cik(ticker)
    if not cik:
        return {"error": f"No SEC company found for ticker {ticker}"}
    recent = get_submissions(cik)["filings"]["recent"]
    if accession_number not in recent["accessionNumber"]:
        return {"error": f"Accession {accession_number} not in {ticker}'s recent filings"}
    i = recent["accessionNumber"].index(accession_number)
    form = recent["form"][i]
    folder = filing_folder(cik, accession_number)
    primary = recent["primaryDocument"][i]

    docs = [primary]
    if form == "8-K":
        docs += press_release_exhibits(folder, accession_number)

    pieces = []
    for doc in docs[:3]:
        text = html_to_text(fetch(f"{folder}/{doc}", TTL_DOCUMENT, as_json=False))
        if doc == primary:
            text = trim_8k_cover(text) if form == "8-K" else extract_mdna(text, form)
        pieces.append(f"=== {doc} ===\n{text}")
    full = "\n\n".join(pieces)

    return {
        "ticker": ticker.upper(), "company": name, "form": form,
        "filed": recent["filingDate"][i], "url": f"{folder}/{primary}",
        "documents": docs[:3], "chars": len(full), "truncated": len(full) > max_chars,
        "text": full[:max_chars],
    }


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--selftest":
        print(json.dumps(recent_filings("AAPL", "8-K", 2), indent=2))
    else:
        mcp.run()  # stdio
