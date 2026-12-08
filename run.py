"""
Command line version, prints each trace event as it happens.

    python run.py "Summarize Apple's latest 8-K"
    python run.py            (asks for the request)
"""
import sys

from dotenv import load_dotenv

load_dotenv()

from agent import run_agent  # noqa: E402  (needs .env loaded first)
from tracing.tracer import Tracer  # noqa: E402


def ask_user(tool, args):
    print(f"\n*** The agent wants to run {tool} with {args}")
    return input("Approve? [y/N] ").strip().lower() in ("y", "yes")


def main():
    prompt = " ".join(sys.argv[1:]) or input("Ask the agent: ")
    tracer = Tracer(echo=True)
    print(f"trace id: {tracer.trace_id}\n")
    result = run_agent(prompt, tracer=tracer, approve=ask_user)
    print("\n" + "=" * 70)
    print(result["answer"])
    print("=" * 70)
    print(f"stopped: {result['stopped_reason']} | trace saved to {tracer.path}")


if __name__ == "__main__":
    main()
