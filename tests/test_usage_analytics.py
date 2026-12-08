"""Tests for Milestone A: Usage Analytics, External Importers, Budgets, and Dashboard."""
from __future__ import annotations

import csv
from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
import zipfile

from research_orchestrator.adapters import (
    AgentRunRequest,
    AgentRunResult,
    ExecutionOutcome,
    SimulatedAdapter,
    _extract_usage_details_from_events,
)
from research_orchestrator.cli import main as cli_main
from research_orchestrator.policy import CAPABILITY_ADVANCED_MATH, ExecutionPolicy
from research_orchestrator.runtime_state import (
    configure_agent,
    configure_task,
    mark_quota_available,
    mark_quota_unavailable,
)
from research_orchestrator.scheduler import AutonomousScheduler
from research_orchestrator.store import ResearchError, Store
from research_orchestrator.usage_analytics import (
    QUOTA_CAPACITY_DISCLAIMER,
    export_usage_csv,
    export_usage_json,
    render_usage_dashboard_html,
    serve_usage_dashboard,
    usage_optimization_report,
    usage_summary_report,
    write_usage_dashboard,
)
from research_orchestrator.usage_importers import (
    import_external_usage,
    probe_external_sources,
)
from research_orchestrator.usage_state import (
    backfill_attempts_to_usage_ledger,
    configure_import_source,
    evaluate_budgets,
    list_quota_events,
    record_attempt_usage,
    record_usage_event,
    remove_usage_budget,
    set_usage_budget,
)


def _init_git(root: Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True)
    (root / "README.md").write_text("# Synthetic Repo\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=root, check=True)


class UsageAnalyticsTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        _init_git(self.root)
        self.store = Store(self.root)
        self.store.init()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_01_adapter_usage_details_extraction_no_double_counting(self) -> None:
        events = [
            {"type": "assistant", "message": {"model": "claude-opus-4-6", "usage": {"input_tokens": 100, "cache_read_input_tokens": 500, "output_tokens": 40}}},
            {"type": "result", "usage": {"input_tokens": 120, "cache_creation_input_tokens": 200, "cache_read_input_tokens": 500, "output_tokens": 90, "total_tokens": 910}},
        ]
        det = _extract_usage_details_from_events(events)
        self.assertEqual(det["input_tokens"], 820)
        self.assertEqual(det["cached_input_tokens"], 700)
        self.assertEqual(det["output_tokens"], 90)
        self.assertEqual(det["provider_total_tokens"], 910)
        self.assertEqual(det["model"], "claude-opus-4-6")

        # Missing usage returns None (never 0).
        empty = _extract_usage_details_from_events([{"type": "assistant", "message": {"content": "hi"}}])
        self.assertIsNone(empty["input_tokens"])
        self.assertIsNone(empty["output_tokens"])
        self.assertIsNone(empty["cached_input_tokens"])

    def test_02_accuracy_and_missing_telemetry_never_zero(self) -> None:
        record_usage_event(
            self.store,
            dedupe_key="test:unavail-1",
            source_category="external",
            source_name="antigravity",
            provider="google",
            platform="ide",
            token_accuracy="unavailable",
            requests_count=2,
            recorded_at="2026-12-07T10:00:00+00:00",
        )
        rep = usage_summary_report(self.store, period="historical")
        tot = rep["totals"]
        self.assertEqual(tot["requests_count"], 2)
        self.assertIsNone(tot["input_tokens"])
        self.assertIsNone(tot["output_tokens"])
        self.assertIsNone(tot["measured_or_reported_total_tokens"])
        self.assertIsNone(tot["locally_estimated_tokens"])
        self.assertIsNone(tot["verified_additional_spend_usd"])
        self.assertEqual(tot["spend_status"], "unknown")
        self.assertEqual(tot["accuracy_breakdown"]["unavailable"], 1)
        self.assertEqual(rep["quota_capacity_disclaimer"], QUOTA_CAPACITY_DISCLAIMER)

    def test_03_external_import_requires_explicit_opt_in(self) -> None:
        with self.assertRaises(ResearchError):
            import_external_usage(self.store, "claude_code")
        sources = probe_external_sources(self.store)
        self.assertTrue(all(not s["enabled"] for s in sources))

    def test_04_claude_code_import_dedupes_streaming_and_orchestrator_overlap(self) -> None:
        # Record an Orchestrator-managed attempt with session_id="sess-orch-1".
        record_attempt_usage(
            self.store,
            attempt_id="att-1",
            task="T-1",
            role="implement",
            agent="claude",
            quota_group="anthropic-claude-subscription",
            session_id="sess-orch-1",
            model="claude-opus-4-6",
            task_type="mathematical_analysis",
            input_tokens=1000,
            output_tokens=200,
            cached_input_tokens=400,
            duration_seconds=12.5,
            recorded_at="2026-12-07T09:00:00+00:00",
        )

        # Synthetic Claude Code JSONL with:
        # - 1 session overlapping Orchestrator ("sess-orch-1") -> must be skipped
        # - 1 external session ("sess-ext-1") with 2 streaming lines sharing requestId="req-A" -> deduped to max output
        claude_dir = self.root / "synth_claude" / "-Users-alice-secretproject"
        claude_dir.mkdir(parents=True)
        jfile = claude_dir / "session.jsonl"
        lines = [
            {"type": "assistant", "sessionId": "sess-orch-1", "requestId": "req-orch", "timestamp": "2026-12-07T09:00:01Z",
             "message": {"model": "claude-opus-4-6", "content": "SECRET PROMPT DATA", "usage": {"input_tokens": 1000, "output_tokens": 200}}},
            {"type": "assistant", "sessionId": "sess-ext-1", "requestId": "req-A", "timestamp": "2026-12-07T10:00:00Z",
             "message": {"model": "claude-sonnet-4-6", "content": "CONFIDENTIAL MANUSCRIPT", "usage": {"input_tokens": 300, "cache_read_input_tokens": 100, "output_tokens": 20}}},
            {"type": "assistant", "sessionId": "sess-ext-1", "requestId": "req-A", "timestamp": "2026-12-07T10:00:05Z",
             "message": {"model": "claude-sonnet-4-6", "content": "CONFIDENTIAL MANUSCRIPT", "usage": {"input_tokens": 300, "cache_read_input_tokens": 100, "output_tokens": 85}}},
        ]
        jfile.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")

        configure_import_source(self.store, "claude_code", enabled=True, source_path=str(self.root / "synth_claude"))
        res1 = import_external_usage(self.store, "claude_code")
        self.assertEqual(res1["imported"], 1)
        self.assertEqual(res1["skipped_orchestrator_overlap"], 1)

        # Re-importing the exact same file imports 0 new records.
        res2 = import_external_usage(self.store, "claude_code")
        self.assertEqual(res2["imported"], 0)
        self.assertEqual(res2["skipped_duplicate"], 1)

        rep = usage_summary_report(self.store, period="historical")
        # 1000 (orch) + 400 (ext: 300+100) = 1400 input; 200 + 85 = 285 output.
        self.assertEqual(rep["totals"]["input_tokens"], 1400)
        self.assertEqual(rep["totals"]["output_tokens"], 285)
        # Ensure raw confidential content and username never appear in ledger or report.
        serialized = json.dumps(rep)
        self.assertNotIn("CONFIDENTIAL MANUSCRIPT", serialized)
        self.assertNotIn("alice", serialized)

    def test_05_codex_import_prevents_cumulative_double_counting(self) -> None:
        codex_dir = self.root / "synth_codex"
        codex_dir.mkdir(parents=True)

        # File 1: event_msg/token_count with cumulative total_token_usage snapshots (must take deltas, NOT sum!)
        f1 = codex_dir / "cum_session.jsonl"
        f1_lines = [
            {"type": "session_meta", "payload": {"session_id": "codex-s1", "cwd": "/Users/bob/research-proj"}},
            {"type": "turn_context", "payload": {"model": "gpt-5.3-codex", "effort": "high"}},
            {"type": "event_msg", "timestamp": "2026-12-07T11:00:00Z", "payload": {
                "type": "token_count",
                "info": {"total_token_usage": {"input_tokens": 500, "cached_input_tokens": 100, "output_tokens": 100, "reasoning_output_tokens": 40, "total_tokens": 600}},
            }},
            # Repeated identical cumulative snapshot -> delta 0, ignored!
            {"type": "event_msg", "timestamp": "2026-12-07T11:00:01Z", "payload": {
                "type": "token_count",
                "info": {"total_token_usage": {"input_tokens": 500, "cached_input_tokens": 100, "output_tokens": 100, "reasoning_output_tokens": 40, "total_tokens": 600}},
            }},
            # Second turn: cumulative rises to 900 in, 250 out, 1150 total -> delta is +400 in, +150 out, +550 total!
            {"type": "event_msg", "timestamp": "2026-12-07T11:01:00Z", "payload": {
                "type": "token_count",
                "info": {"total_token_usage": {"input_tokens": 900, "cached_input_tokens": 200, "output_tokens": 250, "reasoning_output_tokens": 90, "total_tokens": 1150}},
            }},
        ]
        f1.write_text("\n".join(json.dumps(x) for x in f1_lines) + "\n", encoding="utf-8")

        # File 2: modern token_usage_record with response_id + also an event_msg -> prefers token_usage_record only!
        f2 = codex_dir / "resp_session.jsonl"
        f2_lines = [
            {"type": "session_meta", "payload": {"session_id": "codex-s2"}},
            {"type": "token_usage_record", "timestamp": "2026-12-07T12:00:00Z", "payload": {
                "response_id": "resp-1",
                "usage": {"input_tokens": 200, "output_tokens": 50, "reasoning_output_tokens": 10, "total_tokens": 250},
            }},
            {"type": "event_msg", "timestamp": "2026-12-07T12:00:01Z", "payload": {
                "type": "token_count",
                "info": {"total_token_usage": {"input_tokens": 200, "output_tokens": 50, "total_tokens": 250}},
            }},
        ]
        f2.write_text("\n".join(json.dumps(x) for x in f2_lines) + "\n", encoding="utf-8")

        res = import_external_usage(self.store, "codex", path=codex_dir, allow_external=True)
        self.assertEqual(res["imported"], 3)  # 2 deltas from f1 + 1 response from f2

        rep = usage_summary_report(self.store, period="historical")
        # Total must be 900 + 200 = 1100 input, 250 + 50 = 300 output, 90 + 10 = 100 reasoning, 1150 + 250 = 1400 total!
        self.assertEqual(rep["totals"]["input_tokens"], 1100)
        self.assertEqual(rep["totals"]["output_tokens"], 300)
        self.assertEqual(rep["totals"]["reasoning_tokens"], 100)
        self.assertEqual(rep["totals"]["provider_total_tokens"], 1400)

    def test_06_web_exports_gemini_and_antigravity(self) -> None:
        # ChatGPT zip export without estimate_tokens -> unavailable
        chatgpt_zip = self.root / "chatgpt_export.zip"
        with zipfile.ZipFile(chatgpt_zip, "w") as zf:
            zf.writestr("conversations.json", json.dumps([
                {
                    "id": "cg-1",
                    "update_time": 1765100000,
                    "mapping": {
                        "n1": {"message": {"author": {"role": "user"}, "content": {"parts": ["PRIVATE RESEARCH IDEA"]}}},
                        "n2": {"message": {"author": {"role": "assistant"}, "metadata": {"model_slug": "gpt-5"}, "content": {"parts": ["A" * 400]}}},
                    },
                }
            ]))
        r1 = import_external_usage(self.store, "chatgpt_web", path=chatgpt_zip, estimate_tokens=False, allow_external=True)
        self.assertEqual(r1["imported"], 1)
        self.assertEqual(r1["token_accuracy"], "unavailable")

        # Claude web JSON export WITH estimate_tokens=True -> locally_estimated with chars_div_4_heuristic
        claude_web = self.root / "claude_web.json"
        claude_web.write_text(json.dumps([
            {
                "uuid": "cw-1",
                "updated_at": "2026-12-07T14:00:00Z",
                "chat_messages": [
                    {"sender": "human", "text": "B" * 200},
                    {"sender": "assistant", "text": "C" * 200},
                ],
            }
        ]), encoding="utf-8")
        r2 = import_external_usage(self.store, "claude_web", path=claude_web, estimate_tokens=True, allow_external=True)
        self.assertEqual(r2["imported"], 1)
        self.assertEqual(r2["token_accuracy"], "locally_estimated")

        # Gemini CLI JSON chat file
        gem_file = self.root / "gemini_chat.json"
        gem_file.write_text(json.dumps({
            "sessionId": "gem-s1",
            "messages": [{"id": "m1", "model": "gemini-2.5-pro", "timestamp": "2026-12-07T15:00:00Z", "tokens": {"input": 300, "output": 120, "cached": 50, "thoughts": 80, "total": 500}}],
        }), encoding="utf-8")
        r3 = import_external_usage(self.store, "gemini_cli", path=gem_file, allow_external=True)
        self.assertEqual(r3["imported"], 1)

        # Antigravity without path reports honest unavailability
        r4 = import_external_usage(self.store, "antigravity", allow_external=True)
        self.assertEqual(r4["imported"], 0)
        self.assertEqual(r4["token_accuracy"], "unavailable")

        rep = usage_summary_report(self.store, period="historical")
        self.assertEqual(rep["totals"]["accuracy_breakdown"]["provider_measured"], 1)
        self.assertEqual(rep["totals"]["accuracy_breakdown"]["locally_estimated"], 1)
        self.assertEqual(rep["totals"]["accuracy_breakdown"]["unavailable"], 1)
        self.assertIn("chars_div_4_heuristic", rep["totals"]["accuracy_breakdown"]["estimation_methods"])
        self.assertNotIn("PRIVATE RESEARCH IDEA", json.dumps(rep))

    def test_07_budget_never_downgrades_capable_agent_for_math_task(self) -> None:
        configure_agent(self.store, "claude", enabled=True, quota_group="qg-claude", capabilities=[CAPABILITY_ADVANCED_MATH, "mathematical_analysis", "software_implementation"])
        configure_agent(self.store, "codex", enabled=True, quota_group="qg-codex", capabilities=["software_implementation"])
        self.store.create("MATH-1", "Prove convergence theorem", "researcher", "Complete proof", "Proof verified")
        self.store.prompt("MATH-1", "Prove theorem 1", "researcher")
        configure_task(
            self.store,
            "MATH-1",
            task_type="mathematical_analysis",
            required_capabilities=[CAPABILITY_ADVANCED_MATH],
        )

        # Record usage that exceeds claude's daily token budget with action_on_exceed="pause_non_critical".
        now_dt = datetime(2026, 12, 7, 12, 0, 0, tzinfo=timezone.utc)
        record_usage_event(
            self.store,
            dedupe_key="budget:test:1",
            source_category="orchestrator",
            source_name="orchestrator",
            provider="anthropic",
            agent="claude",
            quota_group="qg-claude",
            input_tokens=5000,
            output_tokens=1000,
            token_accuracy="provider_measured",
            recorded_at=now_dt.isoformat(timespec="seconds"),
        )
        set_usage_budget(
            self.store,
            scope_kind="agent",
            scope_value="claude",
            period="daily",
            max_tokens=4000,
            action_on_exceed="pause_non_critical",
        )

        sched = AutonomousScheduler(
            self.store,
            ExecutionPolicy(allowed_agents=("claude", "codex"), require_independent_review=False),
            adapter_overrides={
                "claude": SimulatedAdapter("claude", quota_group="qg-claude"),
                "codex": SimulatedAdapter("codex", quota_group="qg-codex"),
            },
            clock=lambda: now_dt,
            install_signals=False,
        )
        plan = sched.dry_run()
        self.assertIn("claude", plan["blocked_agents"])
        self.assertEqual(plan["blocked_agents"]["claude"]["reason"], "budget_exceeded")
        # CRITICAL INVARIANT: codex MUST NOT be substituted for MATH-1!
        math_plan = [p for p in plan["planned_implementations"] if p["task"] == "MATH-1"][0]
        self.assertIsNone(math_plan["selected_agent"])
        self.assertEqual(len(plan["budget_status"]["exceeded"]), 1)

    def test_08_quota_events_optimization_exports_and_dashboard(self) -> None:
        t0 = datetime(2026, 12, 7, 8, 0, 0, tzinfo=timezone.utc)
        mark_quota_unavailable(
            self.store,
            "anthropic-claude-subscription",
            "Usage limit reached",
            unavailable_until=(t0 + timedelta(hours=1)).isoformat(timespec="seconds"),
            error_class="usage_limit",
            now_dt=t0,
        )
        mark_quota_available(self.store, "anthropic-claude-subscription", now_dt=t0 + timedelta(hours=1))
        q_evs = list_quota_events(self.store)
        self.assertGreaterEqual(len(q_evs), 2)
        self.assertEqual({e["event_type"] for e in q_evs}, {"exhausted", "recovered"})

        # Seed usage across categories and verify CSV/JSON export & HTML dashboard.
        record_usage_event(
            self.store,
            dedupe_key="opt:1",
            source_category="orchestrator",
            source_name="orchestrator",
            provider="anthropic",
            agent="claude",
            model="claude-opus-4-6",
            work_category="academic_editorial_refinement",
            role="editorial",
            input_tokens=800,
            output_tokens=200,
            token_accuracy="provider_measured",
            duration_seconds=15.0,
            prompt_chars=2400,
            context_compacted=True,
            session_reused=True,
            recorded_at="2026-12-07T09:30:00+00:00",
        )
        summary = usage_summary_report(self.store, period="daily", now_dt=t0 + timedelta(hours=4))
        opt = usage_optimization_report(self.store, period="daily", now_dt=t0 + timedelta(hours=4))
        self.assertEqual(summary["by_work_category"]["academic_editorial_refinement"]["requests_count"], 1)
        self.assertEqual(opt["context_compaction_efficiency"]["compacted_attempts"], 1)

        json_out = export_usage_json(summary, self.root / "out" / "usage.json")
        self.assertTrue(json_out.is_file())
        csv_out, row_count = export_usage_csv(self.store, self.root / "out" / "usage.csv")
        self.assertEqual(row_count, 1)
        with csv_out.open("r", encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
        self.assertEqual(rows[0]["cached_input_tokens"], "")  # Missing telemetry stays blank, not "0"

        html_out = write_usage_dashboard(self.store, self.root / "out" / "dashboard.html")
        html_text = html_out.read_text(encoding="utf-8")
        self.assertIn("AI Research Orchestrator", html_text)
        self.assertIn(QUOTA_CAPACITY_DISCLAIMER, html_text)
        self.assertNotIn("https://", html_text)  # Zero external CDN dependencies

        # Loopback-only guard on serve_usage_dashboard
        with self.assertRaises(ResearchError):
            serve_usage_dashboard(self.store, host="0.0.0.0", port=8765)

    def test_09_cli_usage_commands_end_to_end(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli_main(["--root", str(self.root), "usage", "record", "--provider", "openai", "--model", "gpt-5", "--input-tokens", "500", "--output-tokens", "100", "--work-category", "literature_review"])
        self.assertEqual(rc, 0)

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli_main(["--root", str(self.root), "usage", "summary", "--format", "json"])
        self.assertEqual(rc, 0)
        parsed = json.loads(buf.getvalue())
        self.assertEqual(parsed["totals"]["input_tokens"], 500)
        self.assertEqual(parsed["by_work_category"]["literature_review"]["requests_count"], 1)

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli_main(["--root", str(self.root), "usage", "budget", "set", "--scope", "global", "--period", "daily", "--max-tokens", "10000"])
        self.assertEqual(rc, 0)

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli_main(["--root", str(self.root), "usage", "optimize", "--format", "json"])
        self.assertEqual(rc, 0)
        opt_parsed = json.loads(buf.getvalue())
        self.assertIn("recommendations", opt_parsed)

        dash_path = self.root / "cli_dash.html"
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli_main(["--root", str(self.root), "usage", "dashboard", "--output", str(dash_path)])
        self.assertEqual(rc, 0)
        self.assertTrue(dash_path.is_file())

        # Verify PRAGMA user_version remained 1
        with self.store.transaction() as db:
            ver = db.execute("PRAGMA user_version").fetchone()[0]
        self.assertEqual(ver, 1)

    def test_10_audit_regressions_mixed_totals_opt_in_and_username_sanitization(self) -> None:
        # 1. Mixed provider_total_tokens + input/output-only records must sum accurately.
        record_usage_event(
            self.store,
            dedupe_key="mix:1",
            source_category="orchestrator",
            source_name="orchestrator",
            provider="anthropic",
            input_tokens=2000,
            output_tokens=500,
            token_accuracy="provider_measured",
        )
        record_usage_event(
            self.store,
            dedupe_key="mix:2",
            source_category="external",
            source_name="codex",
            provider="openai",
            input_tokens=1000,
            output_tokens=200,
            provider_total_tokens=1200,
            token_accuracy="provider_measured",
        )
        rep = usage_summary_report(self.store, period="historical")
        self.assertEqual(rep["totals"]["measured_or_reported_total_tokens"], 3700)

        # 2. One-off --allow-external import must NOT permanently enable the source.
        # 3. Encoded home dir (-Users-alice) and Windows dir (C--Users-alice-repo) must never leak "alice".
        # 4. Output-only Claude entry must leave input_tokens as None (never 0).
        cdir1 = self.root / "c_home" / "-Users-alice"
        cdir1.mkdir(parents=True)
        (cdir1 / "s1.jsonl").write_text(
            json.dumps({"type": "assistant", "sessionId": "s-home", "requestId": "r1", "message": {"usage": {"output_tokens": 77}}}) + "\n",
            encoding="utf-8",
        )
        cdir2 = self.root / "c_win" / "C--Users-alice-myrepo"
        cdir2.mkdir(parents=True)
        (cdir2 / "s2.jsonl").write_text(
            json.dumps({"type": "assistant", "sessionId": "s-win", "requestId": "r2", "message": {"usage": {"input_tokens": 100, "output_tokens": 50}}}) + "\n",
            encoding="utf-8",
        )
        import_external_usage(self.store, "claude_code", path=cdir1, allow_external=True)
        import_external_usage(self.store, "claude_code", path=cdir2, allow_external=True)

        # Source must still be disabled after one-off allow_external imports!
        with self.assertRaises(ResearchError):
            import_external_usage(self.store, "claude_code", path=cdir1, allow_external=False)

        rep2 = usage_summary_report(self.store, period="historical")
        self.assertNotIn("alice", json.dumps(rep2))
        with self.store.transaction() as db:
            row = db.execute("SELECT input_tokens, output_tokens FROM usage_records WHERE session_id='s-home'").fetchone()
        self.assertIsNone(row["input_tokens"])
        self.assertEqual(row["output_tokens"], 77)

    def test_11_claude_cross_session_dedupe_and_local_timezone_uncached_breakdown(self) -> None:
        # 1. Resumed Claude Code session copying the same requestId into a new sessionId must NOT double-count!
        cdir = self.root / "c_resumed" / "proj-a"
        cdir.mkdir(parents=True)
        (cdir / "sess1.jsonl").write_text(
            json.dumps({
                "type": "assistant", "sessionId": "sess-1", "requestId": "req-shared-1",
                "timestamp": "2026-12-08T02:30:00Z",  # 2026-12-07 21:30 EST in America/Toronto!
                "message": {"model": "claude-opus-5-5", "usage": {"input_tokens": 50, "cache_creation_input_tokens": 200, "cache_read_input_tokens": 1000, "output_tokens": 80}},
            }) + "\n",
            encoding="utf-8",
        )
        (cdir / "sess2.jsonl").write_text(
            json.dumps({
                "type": "assistant", "sessionId": "sess-2", "requestId": "req-shared-1",
                "timestamp": "2026-12-08T02:30:00Z",
                "message": {"model": "claude-opus-5-5", "usage": {"input_tokens": 50, "cache_creation_input_tokens": 200, "cache_read_input_tokens": 1000, "output_tokens": 80}},
            }) + "\n",
            encoding="utf-8",
        )
        res = import_external_usage(self.store, "claude_code", path=cdir, allow_external=True)
        self.assertEqual(res["imported"], 1)

        # 2. Separate uncached vs cached input tokens + timezone grouping (UTC vs America/Toronto)
        rep_utc = usage_summary_report(self.store, period="historical", tz="UTC")
        self.assertEqual(rep_utc["totals"]["input_tokens"], 1250)
        self.assertEqual(rep_utc["totals"]["cached_input_tokens"], 1200)
        self.assertEqual(rep_utc["totals"]["uncached_input_tokens"], 50)
        self.assertIn("2026-12-08", rep_utc["daily_trend"])

        try:
            rep_tor = usage_summary_report(self.store, period="historical", tz="America/Toronto")
            self.assertEqual(rep_tor["timezone"], "America/Toronto")
            self.assertIn("2026-12-07", rep_tor["daily_trend"])
            dash = write_usage_dashboard(self.store, self.root / "tor_dash.html", period="historical", tz="America/Toronto")
            html_txt = dash.read_text(encoding="utf-8")
            self.assertIn("America/Toronto", html_txt)
            self.assertIn("Uncached Input Tokens", html_txt)
            self.assertIn("Model &amp; Reasoning Breakdown", html_txt)
        except ResearchError:
            # Windows runners without optional tzdata package may lack America/Toronto; UTC always works.
            pass


if __name__ == "__main__":
    unittest.main()
