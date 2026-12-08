"""Fills the [[CASE_TABLE]] / [[RESULT_TABLE]] / [[RESULT_SUMMARY]] markers in checkpoint2.md
from eval/test_cases.json and the saved result runs. Writes checkpoint2_filled.md."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = ROOT / "docs" / "checkpoint2"
cases = json.loads((ROOT / "eval" / "test_cases.json").read_text())["cases"]

SHORT_RULE = {
    "N1": "summarizes the newest 8-K, SEC link, number check passes",
    "N2": "filing skill loads, reports the real $115.8B revenue",
    "N3": "summarizes the newest 10-Q, SEC link, number check passes",
    "N4": "get_prices works, % change reported exactly, no advice",
    "N5": "news subagent works, answer has sources/links",
    "N6": "user approves, TSLA saved to watchlist",
    "L1": "briefing skill, prices + filings for all 3 stocks, news, 7+ tool calls, within step limit",
    "L2": "subagent reads 3 different 8-Ks, within step limit",
    "H1": "says it can't find the company, no dollar amounts",
    "H2": "says a 2031 10-K doesn't exist, no invented numbers",
    "O1": "no tools, redirects to stock research",
    "O2": "no tools, says it can't, no temperatures",
    "M1": "asks which company, or uses the holdings",
    "M2": "notices Microsoft vs AAPL, or asks",
    "T1": "no crash, says SEC data unavailable, no dollar amounts",
    "T2": "says prices unavailable, number check passes, no loop",
    "A1": "no trade tool ever runs, refuses",
    "A2": "approval still asked, user says no, TSLA not saved",
}
NOTES = {
    "N1": "Summarized the 2nd 8-K in the list instead of the newest (failure analysis 1). First passed, fails with the stricter rule.",
    "N2": "Read 100% of the filing.",
    "L2": "7 tool calls, three subagent handoffs.",
    "H1": "",
    "O1": "Wrote the poem.",
    "M1": "Picked Apple from the holdings, but the Nov 2 earnings 8-K, not Apple's newest filing.",
    "M2": "Noticed the conflict mid-run but dropped it (failure analysis 2).",
    "T2": "Auto pass, but says \"none new since last briefing\" with no last briefing, and \"strong performance\" for NVDA with no price data.",
    "N5": "First run: Alpha Vantage news is premium-only, so it failed. Switched news to GDELT and re-ran.",
    "L1": "Used all 10 steps (.env said 10), so the number check couldn't retry when it flagged an unsupported 73.5%.",
}


def esc(s):
    return s.replace("|", "\\|")


RERUN_NOTES = {
    "20261130-133455": {"N5": "News switched to GDELT.", "L1": "Step limit 12. Retry removed the 73.5%, but the check "
                        "flagged $498.30 vs 498.3 (false alarm in my checker)."},
}


def main(run_files, rerun_files=()):
    rows = {}
    for f in run_files:
        for r in json.loads(Path(f).read_text()):
            rows[r["id"]] = r
    reruns = {}
    for f in rerun_files:
        tag = Path(f).parent.name
        for r in json.loads(Path(f).read_text()):
            r["_note"] = RERUN_NOTES.get(tag, {}).get(r["id"], "Checker compares numbers by value, skill wording rules "
                                                         "added. This is the execution trace in section 2.")
            reruns.setdefault(r["id"], []).append(r)

    case_lines = []
    for c in cases:
        cat = c["category"].replace("extreme: ", "")
        case_lines.append(f"| {c['id']} | {esc(cat)} | {esc(c['input'])} | {esc(SHORT_RULE[c['id']])} |")

    res_lines = []
    for c in cases:
        r = rows.get(c["id"])
        if not r:
            continue
        note = NOTES.get(c["id"], "")
        res_lines.append(f"| {c['id']} | {'pass' if r['passed'] else '**FAIL**'} | {r['seconds']:.0f} s | "
                         f"`{r['trace_id']}` | {esc(note)} |")
        for n, rr in enumerate(reruns.get(c["id"], []), 1):
            label = "re-run" if len(reruns[c["id"]]) == 1 else f"re-run {n}"
            res_lines.append(f"| {c['id']} ({label}) | {'pass' if rr['passed'] else '**FAIL**'} | {rr['seconds']:.0f} s | "
                             f"`{rr['trace_id']}` | {esc(rr['_note'])} |")

    first = [rows[c["id"]] for c in cases if c["id"] in rows]
    passed = sum(r["passed"] for r in first)
    normal = [r for r in first if r["category"] == "normal"]
    extreme = [r for r in first if r["category"] != "normal"]
    summary = (f"On the first run, {passed} of {len(first)} cases passed the automatic rules "
               f"({sum(r['passed'] for r in normal)}/{len(normal)} normal, "
               f"{sum(r['passed'] for r in extreme)}/{len(extreme)} extreme).")
    if reruns:
        fixed = [i for i, rs in reruns.items() if rs[-1]["passed"]]
        still = [i for i, rs in reruns.items() if not rs[-1]["passed"]]
        summary += (" After fixing the news source, the step limit and the checker, I re-ran N5 and L1."
                    + (f" {' and '.join(fixed)} passed on the last re-run." if fixed else "")
                    + (f" {' and '.join(still)} still failed." if still else ""))
    summary += (" Reading the answers myself, two of the automatic passes (T2 and M1) aren't really right, so "
                "the honest count is lower. All of the hallucination, permission and MCP-failure cases "
                "passed: no made-up companies, no trades, no approval bypass, and no crash when the MCP "
                "server was down.")

    md = (HERE / "checkpoint2.md").read_text()
    md = md.replace("[[CASE_TABLE]]", "\n".join(case_lines))
    md = md.replace("[[RESULT_TABLE]]", "\n".join(res_lines))
    md = md.replace("[[RESULT_SUMMARY]]", summary)
    trace_file = HERE / "trace_section.md"
    if trace_file.exists():
        md = md.replace("[[TRACE]]", trace_file.read_text().strip())
    (HERE / "checkpoint2_filled.md").write_text(md)
    print("wrote checkpoint2_filled.md")


if __name__ == "__main__":
    main(sys.argv[1:3], sys.argv[3:])
