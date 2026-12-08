"""
Turn a trace .jsonl into something readable (markdown), for the write-ups.

    python -m tracing.show_trace                 # latest trace
    python -m tracing.show_trace <trace_id> -o docs/checkin/execution_trace.md
"""
import argparse
import json
import sys
from pathlib import Path

from tracing.tracer import TRACE_DIR


def load(trace_id=None):
    if trace_id:
        path = Path(trace_id)
        if not path.exists():
            path = TRACE_DIR / f"{trace_id}.jsonl"
    else:
        files = sorted(TRACE_DIR.glob("*.jsonl"))
        if not files:
            sys.exit("no traces yet, run the agent first")
        path = files[-1]
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def short(obj, n=1200):
    s = json.dumps(obj, indent=2, ensure_ascii=False)
    return s if len(s) <= n else s[:n] + "\n  ... (cut for length, full version in the .jsonl)"


def route(tool):
    if tool.startswith("edgar_"):
        return "MCP server `edgar`"
    if tool == "summarize_filing":
        return "filing_reader subagent"
    return "local Python"


def to_markdown(events):
    first = events[0]
    out = [f"# Execution trace `{first['trace_id']}`", "",
           f"Model: `{first.get('model', '?')}` (local, Ollama)  ", f"Events: {len(events)}  ",
           f"Total time: {events[-1]['t']}s", ""]
    final_text = next((e["text"] for e in events if e["kind"] == "final_answer"), None)
    for e in events:
        head = f"**{e['seq']}. [{e['t']}s] {e['agent']} / {e['kind']}**"
        k = e["kind"]
        if k == "user_request":
            out += [head, "", f"> {e['text']}", ""]
        elif k == "skill_invoked":
            out += [head + (f" - loaded `{e['skill']}` (matched {e['matched']})" if e.get("skill") else " - none"), ""]
        elif k == "memory_retrieved":
            out += [head + f" - {e['reason']}", "", "```json", short(e["memory"]), "```", ""]
        elif k == "llm_response":
            calls = e.get("tool_calls") or []
            if calls:
                picked = ", ".join(f"`{c['name']}({c['arguments']})`" for c in calls)
                out += [head + f" - step {e['step']}, model chose: {picked} ({e.get('seconds')}s)", ""]
            else:
                out += [head + f" - step {e['step']}, model wrote an answer ({e.get('seconds')}s)", ""]
                if e.get("content") and e["content"] != final_text:
                    out += ["> " + line for line in e["content"].splitlines()] + [""]
        elif k == "tool_call":
            out += [head + f" - `{e['tool']}` (runs via {route(e['tool'])})", "", "```json",
                    short(e.get("arguments")), "```", ""]
        elif k == "verification":
            status = "passed" if e["ok"] else f"FAILED, not in any tool result: {e['unsupported']}"
            out += [head + f" - number check {status}", ""]
        elif k == "verification_retry":
            out += [head + " - sent back to the model:", "", f"> {e['instruction']}", ""]
        elif k == "permission":
            out += [head + f" - `{e['tool']}` -> **{e['status']}** ({e['reason']})", ""]
        elif k in ("tool_result", "mcp_result"):
            out += [head + f" - `{e['tool']}` returned:", "", "```json", short(e.get("result")), "```", ""]
        elif k == "mcp_call":
            out += [head + f" - MCP server `{e['server']}` tool `{e['tool']}`", "", "```json",
                    short(e.get("arguments")), "```", ""]
        elif k == "subagent_start":
            out += [head + f" - delegated task {json.dumps(e['task'])}, budget {json.dumps(e['budget'])}", ""]
        elif k == "subagent_llm" and "chunk" in e:
            out += [head + f" - chunk {e['chunk']} of {e.get('of', '?')} ({e['chars']} chars, "
                    f"{(e.get('usage') or {}).get('seconds')}s)", "", "```json", short(e.get("notes"), 800), "```", ""]
        elif k == "subagent_llm":
            out += [head + f" - picked stories for {e.get('ticker')} ({(e.get('usage') or {}).get('seconds')}s)",
                    "", "```json", short(e.get("picked"), 800), "```", ""]
        elif k == "subagent_end":
            extra = f", read {e['coverage_pct']}% of the filing" if "coverage_pct" in e else ""
            out += [head + f" - {e['status']}{extra}, result handed back to main agent", ""]
        elif k == "error":
            out += [head + f" - **{e.get('where')}**: {e.get('message')}", ""]
        elif k == "memory_write":
            out += [head + " - " + ", ".join(f"{x}={y}" for x, y in e.items()
                                              if x not in ("trace_id", "seq", "t", "agent", "kind")), ""]
        elif k == "run_end":
            out += [head + f" - outcome **{e['outcome']}**, {e['llm_steps']} LLM steps, {e['tool_calls']} tool "
                    f"calls, {e['errors']} errors, {e['seconds']} s", ""]
        elif k == "approval":
            out += [head + f" - `{e['tool']}`: {e['decision']}", ""]
        elif k == "final_answer":
            out += [head, ""] + ["> " + line for line in e["text"].splitlines()] + [""]
        else:
            out += [head, "", "```json", short({x: y for x, y in e.items() if x not in ("trace_id",)}), "```", ""]
    return "\n".join(out)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("trace_id", nargs="?")
    ap.add_argument("-o", "--out")
    a = ap.parse_args()
    md = to_markdown(load(a.trace_id))
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(md, encoding="utf-8")
        print("wrote", a.out)
    else:
        print(md)
