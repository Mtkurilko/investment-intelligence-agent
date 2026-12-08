"""
Small shared settings.

today(): the date the agent thinks it is. AGENT_TODAY=2026-11-30 freezes it, so a
re-run of the test suite a week later still sees "this week" the same way (the
news filter and the prompt both use it).

fix_on(name): switches for the improvements I made after checkpoint 2, so I can run
the exact same tests with them off (before) and on (after):

  FIX_SCOPE   explicit scope rule in the system prompt (O1: it wrote a poem)
  FIX_NOTES   show the user important notes the model wrote mid-run (M2: conflict got lost)
  FIX_LATEST  "latest / most recent" -> ask for limit 1 (N1/M1: summarized an older filing)
  FIX_CLAIMS  claim check before answering (T2: "strong performance" with no prices,
              "since last briefing" with no last briefing)

IMPROVEMENTS=0 turns all of them off, IMPROVEMENTS=1 (default) turns them all on.
A single one can be overridden, e.g. IMPROVEMENTS=1 FIX_CLAIMS=0.
"""
import os
from datetime import date, datetime


def today():
    fixed = os.getenv("AGENT_TODAY")
    return date.fromisoformat(fixed) if fixed else date.today()


def now():
    fixed = os.getenv("AGENT_TODAY")
    if fixed:
        return datetime.combine(date.fromisoformat(fixed), datetime.now().time())
    return datetime.now()


def fix_on(name):
    default = os.getenv("IMPROVEMENTS", "1")
    return os.getenv(name, default) == "1"
