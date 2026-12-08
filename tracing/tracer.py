"""
Tracing. Every agent run gets a run/trace id, and every step is written as one
JSON line to logs/traces/<trace_id>.jsonl.

Event kinds I log:
  user_request, skill_invoked, memory_retrieved, memory_write,
  llm_response, tool_call, permission, approval, tool_result,
  mcp_call, mcp_result, subagent_start, subagent_llm, subagent_end,
  verification, verification_retry, error, final_answer, run_end

Everything goes through redact() before it's written, so API keys, emails and
my home folder path never end up in a log I might hand in.
"""
import json
import os
import re
import time
import uuid
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TRACE_DIR = ROOT / "logs" / "traces"

EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
APIKEY_RE = re.compile(r"(apikey|api_key|key)=([^&\s\"']+)", re.I)
HOME = str(Path.home())


def _secrets():
    # actual secret values from the environment, in case one shows up in a result
    vals = []
    for name in ("ALPHA_VANTAGE_KEY", "FRED_API_KEY", "OPENAI_API_KEY", "SEC_USER_AGENT"):
        v = os.getenv(name, "")
        if len(v) >= 6:
            vals.append(v)
    return vals


def redact(obj):
    if isinstance(obj, dict):
        return {k: redact(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [redact(v) for v in obj]
    if not isinstance(obj, str):
        return obj
    s = obj
    for secret in _secrets():
        s = s.replace(secret, "[REDACTED]")
    s = APIKEY_RE.sub(lambda m: f"{m.group(1)}=[REDACTED]", s)
    s = EMAIL_RE.sub("[email]", s)
    return s.replace(HOME, "~")


class Tracer:
    def __init__(self, echo=False, trace_dir=None):
        self.trace_id = datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
        self.dir = Path(trace_dir or TRACE_DIR)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / f"{self.trace_id}.jsonl"
        self.events = []
        self.start = time.perf_counter()
        self.echo = echo  # print events as they happen (CLI)

    def log(self, kind, agent="main", **data):
        event = {"trace_id": self.trace_id, "seq": len(self.events) + 1,
                 "t": round(time.perf_counter() - self.start, 2), "agent": agent, "kind": kind,
                 **redact(data)}
        self.events.append(event)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(event, default=str) + "\n")
        if self.echo:
            print(_one_line(event), flush=True)
        return event

    def elapsed(self):
        return round(time.perf_counter() - self.start, 2)


class NullTracer(Tracer):
    """For tests, doesn't write files."""
    def __init__(self):
        self.trace_id = "test"
        self.events = []
        self.start = time.perf_counter()
        self.echo = False

    def log(self, kind, agent="main", **data):
        event = {"trace_id": "test", "seq": len(self.events) + 1, "agent": agent, "kind": kind, **redact(data)}
        self.events.append(event)
        return event


def _one_line(e):
    who = f"[{e['t']:>6.2f}s] {e['agent']:<14} {e['kind']:<18}"
    if e["kind"] == "tool_call":
        return f"{who} {e['tool']}({json.dumps(e.get('arguments', {}))})"
    if e["kind"] == "tool_result":
        return f"{who} {e['tool']} ({e.get('ms', '?')} ms) -> {json.dumps(e.get('result'))[:130]}"
    if e["kind"] == "permission":
        return f"{who} {e['tool']}: {e['status']}"
    if e["kind"] == "llm_response":
        calls = [c["name"] for c in e.get("tool_calls", [])]
        return f"{who} {'calls ' + str(calls) if calls else 'answers'} ({e.get('seconds', '?')}s)"
    if e["kind"] in ("final_answer", "user_request"):
        return f"{who} {e.get('text', '')[:120]!r}"
    extra = {k: v for k, v in e.items() if k not in ("trace_id", "seq", "t", "agent", "kind")}
    return f"{who} {json.dumps(extra, default=str)[:160]}"
