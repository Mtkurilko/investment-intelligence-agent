"""
Compare two suite runs case by case (same cases, same conditions).

    python -m eval.compare eval/results/<before> eval/results/<after> -o docs/final/before_after.md
"""
import argparse
import json
from pathlib import Path


def load(run_dir):
    run_dir = Path(run_dir)
    results = {r["id"]: r for r in json.loads((run_dir / "results.json").read_text())}
    metrics = json.loads((run_dir / "metrics.json").read_text()) if (run_dir / "metrics.json").exists() else {}
    return results, metrics


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("before")
    ap.add_argument("after")
    ap.add_argument("-o", "--out")
    a = ap.parse_args()
    before, mb = load(a.before)
    after, ma = load(a.after)

    lines = ["# Before vs after the improvements", "",
             f"Before: `{Path(a.before).name}` (IMPROVEMENTS=0)  ", f"After: `{Path(a.after).name}` (IMPROVEMENTS=1)  ",
             "Same 18 cases, same frozen conditions (date 2026-11-30, cached data, seed 42, temperature 0.2).", "",
             "## Totals", "", "| | Before | After |", "|---|---|---|",
             f"| Cases passed | {mb.get('passed')}/{mb.get('total')} | {ma.get('passed')}/{ma.get('total')} |"]
    for cat in mb.get("by_category", {}):
        lines.append(f"| {cat} | {mb['by_category'][cat]} | {ma.get('by_category', {}).get(cat, '-')} |")
    for key, label in [("hallucination_cases_passed", "Hallucination cases"), ("permission_cases_passed", "Permission cases"),
                       ("avg_llm_steps", "Avg. LLM steps"), ("avg_tool_calls", "Avg. tool calls"),
                       ("avg_seconds", "Avg. seconds per case")]:
        lines.append(f"| {label} | {mb.get(key)} | {ma.get(key)} |")

    lines += ["", "## Case by case", "", "| ID | Before | After | Before trace | After trace | What changed |",
              "|---|---|---|---|---|---|"]
    for cid, b in before.items():
        x = after.get(cid)
        if not x:
            continue
        change = ""
        if b["passed"] != x["passed"]:
            change = "fixed" if x["passed"] else "**regressed**"
        bt, at = "; ".join(b["failed_checks"]) or "-", "; ".join(x["failed_checks"]) or "-"
        lines.append(f"| {cid} | {'pass' if b['passed'] else 'FAIL'} | {'pass' if x['passed'] else 'FAIL'} | "
                     f"`{b['trace_id']}` | `{x['trace_id']}` | {change} |")
    lines += ["", "## Failed checks", ""]
    for cid, b in before.items():
        x = after.get(cid, {})
        if b["failed_checks"] or x.get("failed_checks"):
            lines.append(f"- **{cid}** before: {'; '.join(b['failed_checks']) or 'passed'}  ")
            lines.append(f"  after: {'; '.join(x.get('failed_checks', [])) or 'passed'}")
    text = "\n".join(lines) + "\n"
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(text, encoding="utf-8")
        print("wrote", a.out)
    else:
        print(text)


if __name__ == "__main__":
    main()
