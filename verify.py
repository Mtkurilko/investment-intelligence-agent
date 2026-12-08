"""
Number check: every money amount / percent / decimal in the final answer has to
show up somewhere in this run's tool results. If not, the agent gets one chance
to fix it, otherwise the answer gets a warning.

This is the first version of the verification step for my investigation (option 5).
Turn it off with VERIFY_NUMBERS=0 to compare.

Known limits: it only checks that the number exists in some tool result, not that
it's attached to the right label. "$500,000,000" vs "$500 million" won't match.
"""
import json
import re
from decimal import Decimal, InvalidOperation

# $1.5, 12%, 3.25, 96.2 billion, 1,000,000 ... (plain small integers like "3 items" are skipped)
NUM_RE = re.compile(r"\$\s?\d[\d,]*(?:\.\d+)?|\d[\d,]*\.\d+|\d[\d,]*\s?(?:%|percent)|\d{1,3}(?:,\d{3})+")


def core(num):
    """'$1,000.50' -> '1000.50', '12 %' -> '12'"""
    return re.sub(r"[^\d.]", "", num).strip(".")


def norm(num):
    """'498.30' -> '498.3', '1,000' -> '1000'. Compares numbers by value, not by how they're written."""
    try:
        return format(Decimal(num.replace(",", "")).normalize(), "f")
    except InvalidOperation:
        return num


def unsupported_numbers(answer, tool_results):
    source = json.dumps(tool_results, ensure_ascii=False)
    source_plain = source.replace(",", "")
    # every number in the sources, by value. Added after the L1 run where the tool said 498.3,
    # the answer said $498.30 and the check flagged a correct number (false alarm).
    source_values = {norm(n) for n in re.findall(r"\d+(?:\.\d+)?", source_plain)}
    missing = []
    for m in NUM_RE.findall(answer):
        c = core(m)
        if not c or c in missing:
            continue
        if c not in source_plain and norm(c) not in source_values:
            missing.append(c)
    return missing


def cited_filing(answer, tool_results):
    """Which filing from edgar_recent_filings is the answer talking about?
    Matched by the filing URL or accession number showing up in the answer."""
    for r in tool_results:
        if not isinstance(r, dict):
            continue
        for f in r.get("filings", []):
            if f.get("url", "#") in answer or f.get("accession_number", "#") in answer:
                return {"ticker": r.get("ticker"), "accession_number": f["accession_number"]}
    return None


# ---------- claim check (added after checkpoint 2, see T2) ----------
# The number check can't see wording problems. These are the two kinds of unsupported
# claims that showed up in the T2 / L1 briefings. It's a small rule list on purpose: each
# rule says what has to be in the tool results for the sentence to be allowed.

SINCE_LAST_RE = re.compile(r"since (your |the |my )?(last|previous) briefing", re.I)
# Only stock/price performance counts. "Strong performance" in a 10-K summary is about the
# company's results and is fine (that false positive failed H2 in the first after-run).
PERFORMANCE_RE = re.compile(
    r"(portfolio|stock|shares?|price)[^.]{0,40}\b(strong|weak|solid|poor|great|impressive)\s+performance\b"
    r"|\b(strong|weak|solid|poor|great|impressive)\s+(stock|price)\s+performance\b"
    r"|\bperformed (well|poorly|strongly)\b"
    r"|\b(stock|shares?)\s+(rose|fell|gained|dropped|surged|rallied|climbed|declined|jumped|slid)\b", re.I)


URL_RE = re.compile(r"https?://[^\s)\]>\"'*]+")


def unsupported_claims(answer, tool_results, memory=None):
    """Returns a list of short explanations, empty if nothing is wrong."""
    problems = []
    # links have to come from a tool. In one T2 re-run the model skipped every tool and
    # made up news stories with fake Reuters/Bloomberg links.
    source = json.dumps(tool_results, ensure_ascii=False)
    fake = [u.rstrip(".,;:") for u in URL_RE.findall(answer) if u.rstrip(".,;:") not in source]
    if fake:
        problems.append(f"These links are not in any tool result: {fake[:3]}.")
    has_last_briefing = bool((memory or {}).get("last_briefings"))
    if SINCE_LAST_RE.search(answer) and not has_last_briefing:
        problems.append('The answer says "since the last briefing", but there is no earlier briefing in memory.')
    got_prices = any(isinstance(r, dict) and "last_close" in r for r in tool_results)
    m = PERFORMANCE_RE.search(answer)
    if m and not got_prices:
        problems.append(f'The answer describes stock performance ("{m.group(0)}") but no price data was retrieved.')
    return problems
