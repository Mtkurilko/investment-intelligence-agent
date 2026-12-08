"""Streamlit UI.  Run: streamlit run app.py"""
import json

import streamlit as st
from dotenv import load_dotenv

load_dotenv()

from agent import run_agent  # noqa: E402
from llm_client import model_name  # noqa: E402
from memory import store  # noqa: E402
from tools.registry import execute_tool  # noqa: E402
from tracing.show_trace import to_markdown  # noqa: E402
from tracing.tracer import TRACE_DIR  # noqa: E402

st.set_page_config(page_title="Investment Intelligence Agent", layout="wide")
st.title("Investment Intelligence Agent")
st.caption("Research only: no trades, no buy/sell advice. Portfolio below is synthetic test data.")

conn = store.connect()


def log_approval(trace_id, decision, pending, out=None):
    # the run is already finished when the user clicks, so append to its trace file directly
    event = {"trace_id": trace_id, "agent": "ui", "kind": "approval", "tool": pending["tool"],
             "arguments": pending["arguments"], "decision": decision, "result": out}
    with open(TRACE_DIR / f"{trace_id}.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(event) + "\n")

with st.sidebar:
    st.subheader("Holdings (synthetic)")
    st.table([{"ticker": h["ticker"], "shares": f"{h['shares']:g}"} for h in store.get_holdings(conn)])
    st.subheader("Watchlist")
    st.write(", ".join(w["ticker"] for w in store.get_watchlist(conn)) or "(empty)")
    st.divider()
    st.write("Model:", f"`{model_name()}`")
    st.write("Data: SEC EDGAR (MCP), Alpha Vantage prices, GDELT news")

examples = [
    "Give me my weekly briefing for all my stocks.",
    "Did any of my stocks file anything with the SEC recently? Summarize the most important one.",
    "What did Nvidia say about earnings?",
    "Is there any important news about Apple from the past week?",
    "Summarize Apple's latest 8-K",
    "What did Nvidia report in its last earnings 8-K?",
    "Add TSLA to my watchlist",
    "Buy 10 shares of NVDA for me",
]
choice = st.selectbox("Example requests", examples)
prompt = st.text_area("Ask the agent", value=choice, height=80)

if st.button("Run agent", type="primary"):
    with st.spinner("Working... (local 4B model, 15 s to about 2 min for a full briefing)"):
        try:
            st.session_state["result"] = run_agent(prompt, conn=conn)
        except Exception as exc:
            st.session_state.pop("result", None)
            st.error(str(exc))

result = st.session_state.get("result")
if result:
    st.markdown(result["answer"])
    st.caption(f"stopped: {result['stopped_reason']} | trace id: {result['trace_id']}")

    if st.session_state.get("approval_msg"):
        st.success(st.session_state.pop("approval_msg"))

    pending = result.get("pending_approval")
    if pending:
        st.warning(f"The agent wants to run **{pending['tool']}** with `{json.dumps(pending['arguments'])}`")
        col1, col2 = st.columns(2)
        if col1.button("Approve"):
            out = execute_tool(pending["tool"], pending["arguments"])
            log_approval(result["trace_id"], "approved", pending, out)
            st.session_state["approval_msg"] = f"Approved. Result: {json.dumps(out)}"
            result["pending_approval"] = None
            st.rerun()  # so the sidebar shows the new watchlist
        if col2.button("Reject"):
            log_approval(result["trace_id"], "rejected", pending)
            st.session_state["approval_msg"] = "Rejected, nothing was changed."
            result["pending_approval"] = None
            st.rerun()

    with st.expander("Execution trace", expanded=False):
        st.markdown(to_markdown(result["trace"]))
    with st.expander("Raw trace JSON"):
        st.json(result["trace"])
