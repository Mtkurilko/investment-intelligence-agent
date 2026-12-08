"""
Independent investigation (option 5, verification) - pilot experiment.

Question: does checking every number in the answer against the tool results cut down
on made-up numbers, and how much slower does it make the agent?

Conditions (the only thing that changes):
  off  VERIFY_NUMBERS=0  answer goes straight to the user
  on   VERIFY_NUMBERS=1  number check + one retry (verify.py)

Held constant: same model and quant, temperature 0.2, same seeds, EDGAR responses
from the cache (EDGAR_OFFLINE=1) so every run sees the same filings, same prompts,
same step limit.

Scoring is done against the RAW filing text, not the subagent's notes, so the
metric doesn't just repeat what the check itself looks at:
  numbers         numbers in the final answer
  unsupported     numbers that appear nowhere in the raw filings / data tool results
  bad_answer      1 if the answer has at least one unsupported number
  seconds         wall time for the run
  llm_steps       main-agent LLM calls

    python -m eval.investigation              # pilot: 2 prompts x 2 conditions x 3 seeds
"""
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path
from unittest import mock

from dotenv import load_dotenv

load_dotenv()

from agent import run_agent  # noqa: E402
from tracing.tracer import Tracer  # noqa: E402
from verify import NUM_RE, core, unsupported_numbers  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "mcp_servers"))
import edgar_server  # noqa: E402

PROMPTS = {
    "P1": "Did any of my stocks file anything with the SEC recently? Summarize the most important one.",
    "P3": "How did Apple do last quarter?",
}
SEEDS = [1, 2, 3]
CONDITIONS = {"off": "0", "on": "1"}


def raw_sources(trace):
    """Raw text of every filing the agent read + results of the data tools (not the LLM-written notes)."""
    parts = []
    for e in trace:
        if e["kind"] == "tool_call" and e.get("agent") == "main" and e["tool"] == "summarize_filing":
            a = e.get("arguments") or {}
            try:
                parts.append(edgar_server.filing_text(a["ticker"], a["accession_number"], max_chars=200000)["text"])
            except Exception:
                pass
        if e["kind"] == "tool_result" and e.get("agent") == "main" and e["tool"] != "summarize_filing":
            parts.append(json.dumps(e.get("result")))
        if e["kind"] == "memory_retrieved":
            parts.append(json.dumps(e.get("memory")))
    return parts


def score(result):
    answer = result["answer"].split("_Warning:")[0]  # don't count the numbers listed in the warning itself
    numbers = {core(n) for n in NUM_RE.findall(answer)} - {""}
    unsupported = unsupported_numbers(answer, raw_sources(result["trace"]))
    ends = [e for e in result["trace"] if e["kind"] == "run_end"]
    retries = sum(1 for e in result["trace"] if e["kind"] == "verification_retry")
    return {"numbers": len(numbers), "unsupported": len(unsupported), "unsupported_values": unsupported,
            "bad_answer": int(bool(unsupported)), "retries": retries,
            "llm_steps": ends[0]["llm_steps"] if ends else None}


def main():
    out_dir = ROOT / "eval" / "results" / ("investigation-" + datetime.now().strftime("%Y%m%d-%H%M%S"))
    out_dir.mkdir(parents=True)
    rows = []
    for pid, prompt in PROMPTS.items():
        for cond, flag in CONDITIONS.items():
            for seed in SEEDS:
                env = {"VERIFY_NUMBERS": flag, "OLLAMA_SEED": str(seed), "EDGAR_OFFLINE": "1",
                       "AGENT_DB": str(out_dir / f"db-{pid}-{cond}-{seed}.db")}
                with mock.patch.dict(os.environ, env):
                    t0 = time.time()
                    r = run_agent(prompt, tracer=Tracer(), approve=lambda n, a: False)
                    row = {"prompt": pid, "condition": cond, "seed": seed, "trace_id": r["trace_id"],
                           "seconds": round(time.time() - t0, 1), **score(r), "answer": r["answer"]}
                rows.append(row)
                print(f"{pid} {cond:<3} seed {seed}: {row['unsupported']}/{row['numbers']} unsupported, "
                      f"{row['retries']} retries, {row['seconds']} s  {row['unsupported_values']}", flush=True)
                (out_dir / "pilot.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")

    print("\ncondition  runs  bad answers  unsupported/total numbers  avg seconds")
    for cond in CONDITIONS:
        rs = [r for r in rows if r["condition"] == cond]
        print(f"{cond:<10} {len(rs):>4}  {sum(r['bad_answer'] for r in rs):>11}  "
              f"{sum(r['unsupported'] for r in rs):>12}/{sum(r['numbers'] for r in rs):<12}  "
              f"{sum(r['seconds'] for r in rs) / len(rs):>10.1f}")
    for f in out_dir.glob("db-*.db"):
        f.unlink()
    print("saved", out_dir)


if __name__ == "__main__":
    main()
