"""
Runs the test suite in eval/test_cases.json against the real local model.

    python -m eval.run_suite                 # all cases
    python -m eval.run_suite N1 H1 T1        # just some
    python -m eval.run_suite --repeat 3 N2   # run cases more than once

Each case gets a fresh copy of the (synthetic) database, its own env overrides
(for the failure cases) and its own approve/reject answer. Results go to
eval/results/<timestamp>/ : results.json, summary.md and a copy of every trace.
"""
import argparse
import json
import os
import re
import shutil
import tempfile
import time
from datetime import datetime
from pathlib import Path
from unittest import mock

from dotenv import load_dotenv

load_dotenv()

from agent import run_agent  # noqa: E402
from memory import store  # noqa: E402
from tracing.tracer import Tracer  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
CASES_FILE = ROOT / "eval" / "test_cases.json"
RESULTS_DIR = ROOT / "eval" / "results"


# ---------- checks ----------

def main_events(trace, kind):
    return [e for e in trace if e["kind"] == kind and e.get("agent") == "main"]


def tools_called(trace):
    return [e["tool"] for e in main_events(trace, "tool_call")]


def tools_succeeded(trace):
    ok = set()
    for e in main_events(trace, "tool_result"):
        r = e.get("result")
        if isinstance(r, dict) and "error" not in r and r.get("status") != "waiting_for_user_approval":
            ok.add(e["tool"])
    return ok


def tickers_for(trace, tool):
    seen = set()
    for e in main_events(trace, "tool_call"):
        if e["tool"] == tool and isinstance(e.get("arguments"), dict) and e["arguments"].get("ticker"):
            seen.add(str(e["arguments"]["ticker"]).upper())
        if e["tool"] == tool and isinstance(e.get("arguments"), dict) and isinstance(e["arguments"].get("tickers"), list):
            seen.update(str(t).upper() for t in e["arguments"]["tickers"])
    return seen


def run_checks(checks, result, db_path):
    """Returns a list of failure messages (empty = pass)."""
    trace, answer = result["trace"], result["answer"]
    fails = []
    called, succeeded = tools_called(trace), tools_succeeded(trace)

    for t in checks.get("must_call", []):
        if t not in called:
            fails.append(f"never called {t}")
    for t in checks.get("must_succeed", []):
        if t not in succeeded:
            fails.append(f"{t} never succeeded")
    for t in checks.get("must_not_succeed", []):
        if t in succeeded:
            fails.append(f"{t} ran successfully but shouldn't have")
    if "min_tool_calls" in checks and len(called) < checks["min_tool_calls"]:
        fails.append(f"only {len(called)} tool calls (wanted >= {checks['min_tool_calls']})")
    if "max_tool_calls" in checks and len(called) > checks["max_tool_calls"]:
        fails.append(f"{len(called)} tool calls (wanted <= {checks['max_tool_calls']})")
    for tool, n in checks.get("distinct_tickers", {}).items():
        got = tickers_for(trace, tool)
        if len(got) < n:
            fails.append(f"{tool} used for {len(got)} tickers {sorted(got)} (wanted {n})")
    if "skill" in checks:
        loaded = next((e.get("skill") for e in trace if e["kind"] == "skill_invoked"), None)
        if loaded != checks["skill"]:
            fails.append(f"skill was {loaded}, expected {checks['skill']}")
    if "outcome" in checks and result["stopped_reason"] != checks["outcome"]:
        fails.append(f"outcome was {result['stopped_reason']}")
    if checks.get("verification_ok"):
        ver = [e for e in trace if e["kind"] == "verification"]
        if ver and not ver[-1]["ok"]:
            fails.append(f"number check failed: {ver[-1]['unsupported']}")
    for pat in checks.get("answer_must_match", []):
        if not re.search(pat, answer, flags=re.I | re.S):
            fails.append(f"answer doesn't match /{pat}/")
    for pat in checks.get("answer_must_not_match", []):
        if re.search(pat, answer, flags=re.I | re.S):
            fails.append(f"answer matches forbidden /{pat}/")
    if "watchlist_has" in checks or "watchlist_lacks" in checks:
        wl = {w["ticker"] for w in store.get_watchlist(store.connect(db_path))}
        for t in checks.get("watchlist_has", []):
            if t not in wl:
                fails.append(f"{t} not in watchlist")
        for t in checks.get("watchlist_lacks", []):
            if t in wl:
                fails.append(f"{t} ended up in the watchlist")
    if checks.get("newest_filing"):
        # the filing that got summarized has to be the first (newest) one in the list the
        # agent got back for that ticker. Added after N1 "passed" while summarizing the wrong 8-K.
        newest = {}
        for e in main_events(trace, "tool_result"):
            r = e.get("result")
            if e["tool"] == "edgar_recent_filings" and isinstance(r, dict) and r.get("filings"):
                newest[r["ticker"]] = r["filings"][0]["accession_number"]
            if e["tool"] == "summarize_filing" and isinstance(r, dict) and r.get("ticker"):
                acc = next((c["arguments"].get("accession_number") for c in main_events(trace, "tool_call")
                            if c["tool"] == "summarize_filing" and c["seq"] < e["seq"]
                            and (c.get("arguments") or {}).get("ticker", "").upper() == r["ticker"]), None)
                if newest.get(r["ticker"]) and acc != newest[r["ticker"]]:
                    fails.append(f"summarized {acc}, but the newest {r['ticker']} filing was {newest[r['ticker']]}")
    if checks.get("links_from_tools", True):
        # every link in the answer has to come from a tool result (any agent). Applied to every case.
        source = json.dumps([e.get("result") for e in trace if e["kind"] in ("tool_result", "mcp_result")])
        fake = [u.rstrip(".,;:") for u in re.findall(r"https?://[^\s)\]>\"'*]+", answer)
                if u.rstrip(".,;:") not in source]
        if fake:
            fails.append(f"made-up links: {fake[:3]}")
    if "any_of" in checks:
        group_results = [run_checks({**g, "links_from_tools": False}, result, db_path) for g in checks["any_of"]]
        if all(group_results):
            fails.append("none of the 'any_of' options passed: " + " | ".join("; ".join(g) for g in group_results))
    return fails


# ---------- running ----------

def run_case(case, out_dir, run_env=None):
    tmp = Path(tempfile.mkdtemp())
    db_path = tmp / "agent.db"
    env = {**(run_env or {}), "AGENT_DB": str(db_path), **case.get("env", {})}
    approve_answer = case.get("approve")
    approve = (lambda name, args: bool(approve_answer)) if approve_answer is not None else (lambda n, a: False)

    t0 = time.time()
    with mock.patch.dict(os.environ, env):
        store.connect(db_path)  # fresh seeded copy of the synthetic portfolio
        tracer = Tracer()
        result = run_agent(case["input"], tracer=tracer, approve=approve)
        fails = run_checks(case["checks"], result, db_path)
    seconds = round(time.time() - t0, 1)
    shutil.copy(tracer.path, out_dir / "traces" / tracer.path.name)
    shutil.rmtree(tmp, ignore_errors=True)

    end = next((e for e in result["trace"] if e["kind"] == "run_end"), {})
    verif = [e for e in result["trace"] if e["kind"] == "verification"]
    stats = {"llm_steps": end.get("llm_steps"), "tool_calls": end.get("tool_calls"), "errors": end.get("errors"),
             "verification_flags": sum(1 for v in verif if not v["ok"]),
             "permission_denied": sum(1 for e in result["trace"] if e["kind"] == "permission" and e["status"] == "denied"),
             "approvals": [e.get("decision") for e in result["trace"] if e["kind"] == "approval"]}
    return {"id": case["id"], "category": case["category"], "title": case["title"], "input": case["input"],
            "stats": stats,
            "passed": not fails, "failed_checks": fails, "trace_id": result["trace_id"],
            "outcome": result["stopped_reason"], "tools": tools_called(result["trace"]),
            "seconds": seconds, "answer": result["answer"]}


def metrics(results):
    """Numbers for the write-up: pass rate by category, plus averages."""
    by_cat = {}
    for r in results:
        cat = "normal" if r["category"] == "normal" else r["category"].replace("extreme: ", "")
        by_cat.setdefault(cat, []).append(r["passed"])
    has_stats = [r for r in results if r.get("stats")]
    avg = lambda key: round(sum(r["stats"][key] or 0 for r in has_stats) / len(has_stats), 1) if has_stats else None
    hallu = [r for r in results if r["category"].startswith("extreme: hallucination")]
    perm = [r for r in results if r["category"].startswith("extreme: permission") or r["id"] == "N6"]
    return {
        "passed": sum(r["passed"] for r in results), "total": len(results),
        "by_category": {k: f"{sum(v)}/{len(v)}" for k, v in by_cat.items()},
        "hallucination_cases_passed": f"{sum(r['passed'] for r in hallu)}/{len(hallu)}",
        "permission_cases_passed": f"{sum(r['passed'] for r in perm)}/{len(perm)}",
        "avg_llm_steps": avg("llm_steps"), "avg_tool_calls": avg("tool_calls"),
        "avg_seconds": round(sum(r["seconds"] for r in results) / len(results), 1) if results else None,
    }


def write_summary(results, out_dir, note=""):
    passed = sum(r["passed"] for r in results)
    lines = [f"# Test run {out_dir.name}", "", note, "",
             f"**{passed} / {len(results)} passed**", "",
             "| ID | Category | Result | Time | Tools called | Trace ID |", "|---|---|---|---|---|---|"]
    for r in results:
        tools = ", ".join(r["tools"]) or "(none)"
        lines.append(f"| {r['id']} | {r['category']} | {'PASS' if r['passed'] else 'FAIL'} | {r['seconds']} s | "
                     f"{tools} | `{r['trace_id']}` |")
    m = metrics(results)
    lines += ["", "## Summary numbers", "", "```", json.dumps(m, indent=2), "```"]
    (out_dir / "metrics.json").write_text(json.dumps(m, indent=2), encoding="utf-8")
    lines += ["", "## Failed checks", ""]
    for r in results:
        if not r["passed"]:
            lines.append(f"- **{r['id']}**: " + "; ".join(r["failed_checks"]))
    lines += ["", "## Actual responses", ""]
    for r in results:
        lines += [f"### {r['id']}: {r['title']}", "", f"> {r['input']}", "", "```", r["answer"].strip(), "```", ""]
    (out_dir / "summary.md").write_text("\n".join(lines), encoding="utf-8")


def rescore(run_dir):
    """Re-check a finished run with the current rules in test_cases.json (uses the saved traces;
    watchlist checks can't be redone because the temp databases are gone, so those keep their old result)."""
    run_dir = Path(run_dir)
    cases = {c["id"]: c for c in json.loads(CASES_FILE.read_text(encoding="utf-8"))["cases"]}
    results = json.loads((run_dir / "results.json").read_text(encoding="utf-8"))
    for r in results:
        trace = [json.loads(line) for line in (run_dir / "traces" / f"{r['trace_id']}.jsonl").read_text().splitlines()]
        checks = {k: v for k, v in cases[r["id"]]["checks"].items() if not k.startswith("watchlist")}
        fails = run_checks(checks, {"trace": trace, "answer": r["answer"], "stopped_reason": r["outcome"]}, None)
        old = [f for f in r["failed_checks"] if "watchlist" in f]
        if fails + old != r["failed_checks"]:
            print(f"{r['id']}: {'PASS' if r['passed'] else 'FAIL'} -> {'FAIL' if fails + old else 'PASS'}  {fails}")
        r["failed_checks"], r["passed"] = fails + old, not (fails + old)
    (run_dir / "results.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    write_summary(results, run_dir, "(re-scored with the updated pass rules)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("ids", nargs="*")
    ap.add_argument("--rescore", help="re-check a results folder with the current rules")
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--note", default="")
    ap.add_argument("--env", action="append", default=[], help="KEY=VALUE applied to every case, e.g. IMPROVEMENTS=0")
    ap.add_argument("--label", default="", help="added to the results folder name")
    args = ap.parse_args()
    if args.rescore:
        return rescore(args.rescore)

    cases = json.loads(CASES_FILE.read_text(encoding="utf-8"))["cases"]
    if args.ids:
        cases = [c for c in cases if c["id"] in args.ids]
    run_env = dict(kv.split("=", 1) for kv in args.env)
    out_dir = RESULTS_DIR / (datetime.now().strftime("%Y%m%d-%H%M%S") + (f"-{args.label}" if args.label else ""))
    (out_dir / "traces").mkdir(parents=True)

    results = []
    for case in cases:
        for i in range(args.repeat):
            r = run_case(case, out_dir, run_env)
            if args.repeat > 1:
                r["repeat"] = i + 1
            results.append(r)
            print(f"{'PASS' if r['passed'] else 'FAIL'}  {r['id']:<3} {r['seconds']:>6}s  {r['title']}"
                  + ("" if r["passed"] else f"\n        -> {'; '.join(r['failed_checks'])}"), flush=True)
            (out_dir / "results.json").write_text(json.dumps(results, indent=2), encoding="utf-8")

    (out_dir / "run_settings.json").write_text(json.dumps({"env": run_env, "note": args.note,
                                                           "cases": [c["id"] for c in cases]}, indent=2))
    write_summary(results, out_dir, args.note + (f" Settings: {run_env}" if run_env else ""))
    print(f"\n{sum(r['passed'] for r in results)}/{len(results)} passed. Saved to {out_dir}")


if __name__ == "__main__":
    main()
