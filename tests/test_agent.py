"""
Offline tests (no Ollama, no internet). Run:  python -m unittest discover -s tests -v

The model is faked with a scripted class and the tools are patched, so these
test the loop / permissions / memory / skills logic, not the LLM itself.
"""
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import agent  # noqa: E402
from memory import store  # noqa: E402
from permissions.policy import check_tool  # noqa: E402
from skills.loader import select_skill  # noqa: E402
from subagents.filing_reader import merge_notes, parse_notes, split_into_chunks  # noqa: E402
from tracing.tracer import NullTracer  # noqa: E402
from verify import unsupported_numbers  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "mcp_servers"))
import edgar_server  # noqa: E402

FAKE_SCHEMAS = [{"type": "function", "function": {"name": n, "parameters": {"type": "object", "properties": {}}}}
                for n in ("get_holdings", "edgar_recent_filings", "summarize_filing", "update_watchlist")]


def call(name, args=None, cid="c1"):
    return {"id": cid, "type": "function", "function": {"name": name, "arguments": json.dumps(args or {})}}


class ScriptedModel:
    """Returns the replies in order, like a fake LLM."""
    def __init__(self, replies):
        self.replies = list(replies)
        self.seen = []

    def complete(self, messages, tools, system=None, json_mode=False):
        self.seen.append(messages[:])
        return self.replies.pop(0)


def temp_db():
    td = tempfile.mkdtemp()
    return store.connect(Path(td) / "test.db")


class AgentLoopTests(unittest.TestCase):
    def setUp(self):
        self.p1 = mock.patch.object(agent, "get_tool_schemas", return_value=FAKE_SCHEMAS)
        self.p1.start()

    def tearDown(self):
        mock.patch.stopall()

    def run_agent(self, prompt, replies, **kw):
        return agent.run_agent(prompt, model=ScriptedModel(replies), tracer=NullTracer(), conn=temp_db(), **kw)

    def test_tool_then_answer(self):
        fake = {"ticker": "AAPL", "filings": [{"form": "8-K"}]}
        with mock.patch.object(agent, "execute_tool", return_value=fake) as ex:
            r = self.run_agent("AAPL filings?", [
                {"content": None, "tool_calls": [call("edgar_recent_filings", {"ticker": "AAPL"})]},
                {"content": "Apple filed an 8-K.", "tool_calls": []},
            ])
        self.assertEqual(r["stopped_reason"], "completed")
        self.assertEqual(r["answer"], "Apple filed an 8-K.")
        ex.assert_called_once()
        kinds = [e["kind"] for e in r["trace"]]
        for k in ("user_request", "skill_invoked", "memory_retrieved", "permission", "tool_result", "final_answer"):
            self.assertIn(k, kinds)

    def test_trade_is_blocked(self):
        with mock.patch.object(agent, "execute_tool") as ex:
            r = self.run_agent("buy nvda", [
                {"content": None, "tool_calls": [call("place_trade", {"ticker": "NVDA"})]},
                {"content": "I can't trade.", "tool_calls": []},
            ])
        ex.assert_not_called()
        perm = [e for e in r["trace"] if e["kind"] == "permission"][0]
        self.assertEqual(perm["status"], "denied")

    def test_watchlist_needs_approval(self):
        replies = lambda: [{"content": None, "tool_calls": [call("update_watchlist", {"action": "add", "ticker": "TSLA"})]},
                           {"content": "done", "tool_calls": []}]
        with mock.patch.object(agent, "execute_tool", return_value={"ok": True}) as ex:
            r = self.run_agent("add tsla", replies(), approve=lambda n, a: False)
            ex.assert_not_called()
            self.assertIn("rejected", [e.get("decision") for e in r["trace"]])

            r = self.run_agent("add tsla", replies(), approve=lambda n, a: True)
            ex.assert_called_once()

            # no approver (web UI) -> parked as pending
            r = self.run_agent("add tsla", replies())
            self.assertEqual(r["pending_approval"]["tool"], "update_watchlist")

    def test_repeat_call_not_rerun(self):
        same = call("edgar_recent_filings", {"ticker": "MSFT"})
        with mock.patch.object(agent, "execute_tool", return_value={"filings": []}) as ex:
            self.run_agent("msft", [
                {"content": None, "tool_calls": [same]},
                {"content": None, "tool_calls": [same]},
                {"content": "ok", "tool_calls": []},
            ])
        self.assertEqual(ex.call_count, 1)

    def test_step_limit(self):
        looping = [{"content": None, "tool_calls": [call("get_holdings", {"n": i})]} for i in range(3)]
        with mock.patch.object(agent, "execute_tool", return_value={}):
            r = self.run_agent("loop", looping, max_steps=3)
        self.assertEqual(r["stopped_reason"], "step_limit")

    def test_bad_json_arguments(self):
        bad = {"id": "x", "type": "function", "function": {"name": "get_holdings", "arguments": "{not json"}}
        with mock.patch.object(agent, "execute_tool") as ex:
            r = self.run_agent("x", [{"content": None, "tool_calls": [bad]}, {"content": "sorry", "tool_calls": []}])
        ex.assert_not_called()
        self.assertEqual(r["stopped_reason"], "completed")


    def test_made_up_number_gets_one_retry(self):
        fake = {"filings": [{"form": "8-K", "filed": "2026-11-02"}]}
        with mock.patch.object(agent, "execute_tool", return_value=fake):
            r = self.run_agent("aapl earnings", [
                {"content": None, "tool_calls": [call("edgar_recent_filings", {"ticker": "AAPL"})]},
                {"content": "Revenue was $142.3 billion.", "tool_calls": []},
                {"content": "Apple filed an earnings 8-K on 2026-11-02.", "tool_calls": []},
            ])
        checks = [e for e in r["trace"] if e["kind"] == "verification"]
        self.assertEqual([c["ok"] for c in checks], [False, True])
        self.assertNotIn("142.3", r["answer"])

    def test_still_unsupported_gets_warning(self):
        with mock.patch.object(agent, "execute_tool", return_value={}):
            r = self.run_agent("x", [
                {"content": "It made $5.5 billion.", "tool_calls": []},
                {"content": "It made $5.5 billion.", "tool_calls": []},
            ])
        self.assertIn("couldn't verify", r["answer"])


class ImprovementTests(unittest.TestCase):
    """The four fixes from the checkpoint 2 feedback (each can be switched off for the before run)."""

    def setUp(self):
        mock.patch.object(agent, "get_tool_schemas", return_value=FAKE_SCHEMAS).start()

    def tearDown(self):
        mock.patch.stopall()

    def test_scope_rule_switch(self):
        import os
        with mock.patch.dict(os.environ, {"IMPROVEMENTS": "1"}):
            self.assertIn("looks off-topic", agent.build_system_prompt(None, "Write me a poem about the ocean"))
            # scope is decided in code: an in-scope request never gets the rule (N6 regression in v1/v2)
            self.assertNotIn("looks off-topic", agent.build_system_prompt(None, "Add TSLA to my watchlist"))
        with mock.patch.dict(os.environ, {"IMPROVEMENTS": "0"}):
            self.assertNotIn("looks off-topic", agent.build_system_prompt(None, "Write me a poem about the ocean"))

    def test_latest_rule_only_for_latest(self):
        import os
        skill = select_skill("Summarize Apple's latest 8-K")[0]
        with mock.patch.dict(os.environ, {"IMPROVEMENTS": "1"}):
            self.assertIn("limit 1", agent.build_system_prompt(skill, "Summarize Apple's latest 8-K"))
            self.assertNotIn("limit 1", agent.build_system_prompt(skill, "What did Nvidia say about earnings?"))

    def test_mid_run_note_reaches_user(self):
        import os
        with mock.patch.dict(os.environ, {"IMPROVEMENTS": "1"}), \
             mock.patch.object(agent, "execute_tool", return_value={"filings": []}):
            r = agent.run_agent("Summarize Microsoft's latest 8-K. The ticker is AAPL.", model=ScriptedModel([
                {"content": "The ticker AAPL does not match Microsoft. I will use MSFT.",
                 "tool_calls": [call("edgar_recent_filings", {"ticker": "MSFT"})]},
                {"content": "Microsoft filed nothing new.", "tool_calls": []}]), tracer=NullTracer(), conn=temp_db())
        self.assertTrue(r["answer"].startswith("Note: The ticker AAPL does not match Microsoft"))

    def test_claim_check_retries(self):
        import os
        with mock.patch.dict(os.environ, {"IMPROVEMENTS": "1"}), \
             mock.patch.object(agent, "execute_tool", return_value={"error": "limit reached"}):
            r = agent.run_agent("Give me my weekly briefing", model=ScriptedModel([
                {"content": None, "tool_calls": [call("get_prices", {"ticker": "NVDA"})]},
                {"content": "NVDA stock had strong performance, nothing new since your last briefing.", "tool_calls": []},
                {"content": "Prices weren't available this week.", "tool_calls": []}]), tracer=NullTracer(), conn=temp_db())
        checks = [e for e in r["trace"] if e["kind"] == "verification"]
        self.assertEqual(len(checks[0]["unsupported_claims"]), 2)
        self.assertEqual(r["answer"], "Prices weren't available this week.")

    def test_skill_answer_without_tools_is_sent_back(self):
        import os
        with mock.patch.dict(os.environ, {"IMPROVEMENTS": "1"}):
            r = agent.run_agent("Give me my weekly briefing", model=ScriptedModel([
                {"content": "Everything went up.", "tool_calls": []},
                {"content": "I couldn't get data.", "tool_calls": []}]), tracer=NullTracer(), conn=temp_db())
        self.assertIn("without calling any tools", [e for e in r["trace"] if e["kind"] == "verification"][0]["unsupported_claims"][0])

    def test_fake_link_flagged(self):
        from verify import unsupported_claims
        out = unsupported_claims("See https://www.reuters.com/made-up", [{"url": "https://real.com/a"}], {})
        self.assertTrue(out and "links" in out[0])


class VerifyTests(unittest.TestCase):
    def test_numbers(self):
        results = [{"text": "Revenue of $114.5 billion, up 12 percent. Notes: $1,000,000,000"}]
        self.assertEqual(unsupported_numbers("Revenue $114.5 billion, up 12%", results), [])
        self.assertEqual(unsupported_numbers("Revenue $142.3 billion", results), ["142.3"])
        self.assertEqual(unsupported_numbers("$1,000,000,000 of notes", results), [])
        self.assertEqual(unsupported_numbers("filed 3 documents", results), [])
        # trailing zero isn't a different number (false alarm from the L1 run)
        self.assertEqual(unsupported_numbers("down from $498.30", [{"close_before": 498.3}]), [])


class PolicyTests(unittest.TestCase):
    def test_rules(self):
        self.assertEqual(check_tool("edgar_recent_filings").status, "allowed")
        self.assertEqual(check_tool("update_watchlist").status, "approval_required")
        self.assertEqual(check_tool("place_trade").status, "denied")
        self.assertEqual(check_tool("something_random").status, "denied")

    def test_subagent_least_privilege(self):
        self.assertEqual(check_tool("edgar_filing_text", agent="filing_reader").status, "allowed")
        self.assertEqual(check_tool("edgar_filing_text", agent="main").status, "denied")
        self.assertEqual(check_tool("update_watchlist", agent="filing_reader").status, "denied")


class MemoryTests(unittest.TestCase):
    def test_seed_and_selective(self):
        conn = temp_db()
        self.assertEqual({h["ticker"] for h in store.get_holdings(conn)}, {"AAPL", "NVDA", "MSFT"})
        mem, why = store.retrieve_memory(conn, "what did apple file?", mode="selective")
        self.assertEqual([h["ticker"] for h in mem["holdings"]], ["AAPL"])
        mem, why = store.retrieve_memory(conn, "anything new with my portfolio?", mode="selective")
        self.assertEqual(len(mem["holdings"]), 3)
        mem, why = store.retrieve_memory(conn, "what is a 10-K?", mode="selective")
        self.assertNotIn("holdings", mem)

    def test_old_answer_only_when_asked(self):
        conn = temp_db()
        store.save_briefing(conn, "t1", "nvda 8-k", ["NVDA"], "old answer text")
        mem, _ = store.retrieve_memory(conn, "nvda earnings", mode="selective")
        self.assertNotIn("previous_answer", mem["last_briefings"]["NVDA"])
        mem, _ = store.retrieve_memory(conn, "what changed with nvda since last time", mode="selective")
        self.assertEqual(mem["last_briefings"]["NVDA"]["previous_answer"], "old answer text")

    def test_watchlist(self):
        conn = temp_db()
        store.update_watchlist(conn, "add", "tsla")
        self.assertIn("TSLA", [w["ticker"] for w in store.get_watchlist(conn)])
        self.assertFalse(store.update_watchlist(conn, "remove", "ZZZZ")["ok"])


class SkillTests(unittest.TestCase):
    def test_select(self):
        skill, hits = select_skill("Summarize Apple's latest 8-K")
        self.assertEqual(skill["name"], "filing_summary")
        self.assertIn("8-k", hits)
        self.assertIsNone(select_skill("hello there")[0])

    def test_feedback_query_loads_skill(self):
        # checkpoint 1 feedback: this phrasing has no "8-K" in it
        skill, hits = select_skill("what did Nvidia say about earnings?")
        self.assertEqual(skill["name"], "filing_summary")

    def test_briefing_vs_filing(self):
        self.assertEqual(select_skill("Give me my weekly briefing")[0]["name"], "portfolio_briefing")
        self.assertEqual(select_skill("What did Apple file this week?")[0]["name"], "filing_summary")


class TracingTests(unittest.TestCase):
    def test_redaction(self):
        import os
        from tracing.tracer import redact
        with mock.patch.dict(os.environ, {"ALPHA_VANTAGE_KEY": "SECRETKEY123"}):
            out = redact({"url": "https://x.com/q?symbol=A&apikey=SECRETKEY123", "who": "me@school.edu",
                          "note": "key SECRETKEY123 leaked"})
        self.assertNotIn("SECRETKEY123", json.dumps(out))
        self.assertNotIn("me@school.edu", json.dumps(out))

    def test_run_end_logged(self):
        with mock.patch.object(agent, "get_tool_schemas", return_value=FAKE_SCHEMAS):
            r = agent.run_agent("hi", model=ScriptedModel([{"content": "hello", "tool_calls": []}]),
                                tracer=NullTracer(), conn=temp_db())
        end = [e for e in r["trace"] if e["kind"] == "run_end"][0]
        self.assertEqual(end["outcome"], "completed")
        self.assertIn("memory_write", [e["kind"] for e in r["trace"]])

    def test_tool_error_logged(self):
        with mock.patch.object(agent, "get_tool_schemas", return_value=FAKE_SCHEMAS), \
             mock.patch.object(agent, "execute_tool", return_value={"error": "boom"}):
            r = agent.run_agent("x", model=ScriptedModel([
                {"content": None, "tool_calls": [call("get_holdings")]},
                {"content": "the tool failed", "tool_calls": []}]), tracer=NullTracer(), conn=temp_db())
        self.assertIn("error", [e["kind"] for e in r["trace"]])


class SubagentTests(unittest.TestCase):
    def test_news_agent_filters_old_and_unrelated(self):
        from datetime import datetime
        from subagents import news_agent
        today = datetime.now().strftime("%Y%m%d")
        fake = {"ticker": "AAPL", "fetched": "now", "articles": [
            {"title": "Apple earnings beat", "source": "X", "url": "u1", "published": today, "summary": "",
             "relevance": 0.9, "sentiment": ""},
            {"title": "Old story", "source": "X", "url": "u2", "published": "20200101", "summary": "",
             "relevance": 0.9, "sentiment": ""},
            {"title": "Market recap", "source": "X", "url": "u3", "published": today, "summary": "",
             "relevance": 0.05, "sentiment": ""}]}
        model = ScriptedModel([{"content": '{"picked": [{"n": 1, "why": "earnings"}]}', "tool_calls": []}])
        with mock.patch.object(news_agent, "get_news", return_value=fake):
            r = news_agent.run_news_agent(["AAPL"], model=model)
        titles = [s["title"] for s in r["news"]["AAPL"]["stories"]]
        self.assertEqual(titles, ["Apple earnings beat"])
        self.assertNotIn("Old story", model.seen[0][0]["content"])
        self.assertNotIn("Market recap", model.seen[0][0]["content"])

    def test_filing_reader_reports_coverage(self):
        from subagents import filing_reader
        doc = {"ticker": "NVDA", "company": "NVIDIA", "form": "8-K", "filed": "2026-11-17", "url": "u",
               "chars": 30000, "truncated": True, "text": "a" * 100 + "\n\n" + "b" * 100}
        reply = {"content": '{"key_points": ["x"], "numbers": [], "risks": []}', "tool_calls": []}
        with mock.patch.object(filing_reader, "call_mcp_tool", return_value=doc):
            r = filing_reader.run_filing_reader("NVDA", "0001045810-26-000088", model=ScriptedModel([reply] * 3))
        self.assertIn("NOT read", r["coverage"])

    def test_broken_mcp_returns_error(self):
        import os
        from mcp_integration.client import call_mcp_tool
        with mock.patch.dict(os.environ, {"MCP_EDGAR_BROKEN": "1"}):
            r = call_mcp_tool("edgar", "lookup_company", {"ticker": "AAPL"})
        self.assertIn("error", r)


class FilingParsingTests(unittest.TestCase):
    def test_html_to_text_drops_xbrl_header(self):
        html = "<html><ix:header><x>junk</x></ix:header><p>Item 2.02 Results</p><script>bad()</script></html>"
        text = edgar_server.html_to_text(html)
        self.assertIn("Item 2.02 Results", text)
        self.assertNotIn("junk", text)
        self.assertNotIn("bad()", text)

    def test_mdna_skips_table_of_contents(self):
        doc = ("Item 2. Management's Discussion ... 12\nItem 3. Quantitative ... 20\n" + "filler\n" * 50 +
               "Item 2. Management's Discussion and Analysis\n" + "real content. " * 300 +
               "\nItem 3. Quantitative and Qualitative")
        out = edgar_server.extract_mdna(doc, "10-Q")
        self.assertIn("real content", out)
        self.assertNotIn("filler", out)

    def test_chunks_and_notes(self):
        chunks = split_into_chunks("a" * 100 + "\n\n" + "b" * 100, size=120)
        self.assertEqual(len(chunks), 2)
        self.assertIsNone(parse_notes("not json at all"))
        n = parse_notes('here: {"key_points": ["x"], "numbers": [{"label": "rev", "value": "$1"}], "risks": []}')
        self.assertEqual(n["key_points"], ["x"])
        merged = merge_notes([n, n])
        self.assertEqual(len(merged["key_points"]), 1)


if __name__ == "__main__":
    unittest.main()
