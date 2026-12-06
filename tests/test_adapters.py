"""Unit tests for agent adapters, billing preflight, redaction, and classifiers."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from research_orchestrator.adapters import (
    AgentRunRequest,
    AntigravityAdapter,
    ClaudeCodeAdapter,
    CodexAdapter,
    ExecutionOutcome,
    GeminiCLIAdapter,
    classify_output,
    parse_reset_time,
)
from research_orchestrator.checkpoint import parse_and_validate_ai_checkpoint, parse_review_verdict
from research_orchestrator.policy import ExecutionPolicy, detect_conflicting_env, redact_sensitive
from research_orchestrator.store import ResearchError


class PolicyAndRedactionTests(unittest.TestCase):
    def test_subscription_only_enforces_zero_spend(self):
        pol = ExecutionPolicy()
        self.assertTrue(pol.subscription_only)
        self.assertEqual(pol.max_additional_spend_usd, 0.0)
        self.assertFalse(pol.allow_paid_fallback)

        with self.assertRaises(ResearchError):
            ExecutionPolicy(subscription_only=True, max_additional_spend_usd=5.0)
        with self.assertRaises(ResearchError):
            ExecutionPolicy(subscription_only=True, allow_paid_fallback=True)

    def test_redact_sensitive_strips_credentials_emails_orgs_and_paths(self):
        fake_email = "author" + "@" + "example.invalid"
        fake_path = "/" + "Users" + "/sampleperson/research"
        fake_tok = "sk-ant-" + "abcdefghijklmnop12345"
        sample = json.dumps({
            "email": fake_email,
            "orgId": "org-uuid-12345",
            "path": fake_path,
            "api_key": fake_tok,
        })
        red = redact_sensitive(sample)
        self.assertNotIn(fake_email, red)
        self.assertNotIn("org-uuid-12345", red)
        self.assertNotIn("sampleperson", red)
        self.assertNotIn(fake_tok, red)
        self.assertIn("[REDACTED-EMAIL]", red)
        self.assertIn("[REDACTED-ORG]", red)
        self.assertIn("[REDACTED-TOKEN]", red)

    def test_detect_conflicting_env(self):
        env = {"ANTHROPIC_API_KEY": "sk-test-value", "OPENAI_API_KEY": ""}
        self.assertEqual(detect_conflicting_env("claude", env), ("ANTHROPIC_API_KEY",))
        self.assertEqual(detect_conflicting_env("codex", env), ())


class ClassificationAndResetTests(unittest.TestCase):
    def test_parse_reset_time_formats(self):
        now_dt = datetime(2026, 12, 6, 15, 0, 0, tzinfo=timezone.utc)
        self.assertEqual(
            parse_reset_time("You hit your limit · resets 2026-12-06T20:00:00Z", now_dt),
            "2026-12-06T20:00:00+00:00",
        )
        self.assertEqual(
            parse_reset_time("Retry-After: 180", now_dt),
            "2026-12-06T15:03:00+00:00",
        )
        self.assertEqual(
            parse_reset_time("Available again resets in 2 hours 30 minutes", now_dt),
            "2026-12-06T17:30:00+00:00",
        )
        self.assertEqual(
            parse_reset_time("You've hit your session limit · resets 5pm (UTC)", now_dt),
            "2026-12-06T17:00:00+00:00",
        )
        self.assertIsNone(parse_reset_time("Please try again later", now_dt))

    def test_conservative_classification_not_every_error_is_usage_limit(self):
        self.assertEqual(
            classify_output(provider="claude", exit_code=1, stdout="", stderr="fatal: syntax error in test.py"),
            ExecutionOutcome.UNKNOWN_FAILURE,
        )
        self.assertEqual(
            classify_output(provider="codex", exit_code=1, stdout="", stderr="Connection reset by peer ECONNRESET"),
            ExecutionOutcome.NETWORK_UNAVAILABLE,
        )
        self.assertEqual(
            classify_output(provider="claude", exit_code=1, stdout="", stderr="Please run claude auth login (401 unauthorized)"),
            ExecutionOutcome.AUTH_REQUIRED,
        )
        self.assertEqual(
            classify_output(provider="claude", exit_code=1, stdout="", stderr="529 overloaded_error upstream"),
            ExecutionOutcome.TEMP_SERVICE_ERROR,
        )
        self.assertEqual(
            classify_output(provider="codex", exit_code=1, stdout="", stderr="insufficient_quota / credit_balance_exhausted"),
            ExecutionOutcome.SPEND_AUTH_REQUIRED,
        )
        # Gemini documented exit codes
        self.assertEqual(classify_output(provider="gemini", exit_code=42, stdout="", stderr=""), ExecutionOutcome.INVALID_TASK)
        self.assertEqual(classify_output(provider="gemini", exit_code=53, stdout="", stderr=""), ExecutionOutcome.USAGE_LIMIT)

    def test_exit_zero_with_error_event_never_treated_as_success(self):
        events = [{"type": "result", "status": "error", "is_error": True, "error": {"type": "rate_limit_error", "message": "Session limit reached"}}]
        outcome = classify_output(provider="claude", exit_code=0, stdout="", stderr="", events=events)
        self.assertEqual(outcome, ExecutionOutcome.USAGE_LIMIT)

    def test_codex_transient_reconnecting_error_event_ignored_on_exit_zero(self):
        events = [{"type": "error", "message": "Reconnecting... 1/5"}, {"type": "turn.completed"}]
        self.assertEqual(classify_output(provider="codex", exit_code=0, stdout="", stderr="", events=events), ExecutionOutcome.SUCCESS)


class AdapterPreflightAndCommandTests(unittest.TestCase):
    def test_claude_preflight_rejects_conflicting_api_env_and_redacts_identity(self):
        adapter = ClaudeCodeAdapter()
        fake_payload = json.dumps({
            "loggedIn": True,
            "authMethod": "claude.ai",
            "apiProvider": "firstParty",
            "subscriptionType": "pro",
            "email": "private" + "@" + "example.invalid",
            "orgId": "secret-org-123",
        })
        with patch.object(ClaudeCodeAdapter, "_binary", return_value="/usr/bin/claude"):
            with patch("research_orchestrator.adapters._run_probe", side_effect=[(0, "2.1.326", ""), (0, fake_payload, ""), (0, "2.1.326", "")]):
                with patch.dict(os.environ, {"ANTHROPIC_API_KEY": ""}, clear=False):
                    ok = adapter.preflight_billing(ExecutionPolicy(subscription_only=True))
                    self.assertTrue(ok.eligible)
                    self.assertEqual(ok.billing_mode, "subscription")
                    self.assertNotIn("secret-org-123", json.dumps(ok.to_dict()))
                    self.assertNotIn("example.invalid", json.dumps(ok.to_dict()))

                with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "sk-ant-override"}, clear=False):
                    blocked = adapter.preflight_billing(ExecutionPolicy(subscription_only=True))
                    self.assertFalse(blocked.eligible)
                    self.assertIn("ANTHROPIC_API_KEY", blocked.reason)

    def test_claude_and_codex_commands_never_include_unsafe_bypass_or_bare_flags(self):
        claude = ClaudeCodeAdapter()
        req = AgentRunRequest(attempt_id="a1", task_id="T1", prompt="Analyze convergence", cwd=Path("."), role="review", session_id="sess-1")
        cmd_c = claude.build_command("/usr/bin/claude", req)
        self.assertNotIn("--bare", cmd_c)
        self.assertNotIn("--dangerously-skip-permissions", cmd_c)
        self.assertIn("plan", cmd_c)
        self.assertIn("--resume", cmd_c)

        codex = CodexAdapter()
        cmd_x_impl = codex.build_command("/usr/bin/codex", AgentRunRequest(attempt_id="a2", task_id="T1", prompt="Implement", cwd=Path("."), role="implement"))
        self.assertNotIn("--dangerously-bypass-approvals-and-sandbox", cmd_x_impl)
        self.assertIn("workspace-write", cmd_x_impl)
        cmd_x_rev = codex.build_command("/usr/bin/codex", req)
        self.assertEqual(cmd_x_rev[:4], ["/usr/bin/codex", "exec", "resume", "sess-1"])

    def test_antigravity_and_gemini_default_disabled_and_refuse_uncertain_billing(self):
        agy = AntigravityAdapter()
        gem = GeminiCLIAdapter()
        self.assertFalse(agy.enabled_by_default)
        self.assertFalse(gem.enabled_by_default)
        with patch.object(GeminiCLIAdapter, "_binary", return_value="/usr/bin/gemini"):
            with patch("research_orchestrator.adapters._run_probe", return_value=(0, "1.0.0", "")):
                pre = gem.preflight_billing(ExecutionPolicy(subscription_only=True))
                self.assertFalse(pre.eligible)
                self.assertTrue(pre.requires_interactive_auth)


class CheckpointAndReviewParsingTests(unittest.TestCase):
    def test_invalid_checkpoint_rejected(self):
        ok, payload, err = parse_and_validate_ai_checkpoint("<<<ARO_CHECKPOINT_JSON>>>\n{bad json\n<<<END_ARO_CHECKPOINT_JSON>>>")
        self.assertFalse(ok)
        self.assertIn("Invalid checkpoint JSON", err)

        ok2, payload2, err2 = parse_and_validate_ai_checkpoint(
            '<<<ARO_CHECKPOINT_JSON>>>\n{"completed_actions": "should-be-list"}\n<<<END_ARO_CHECKPOINT_JSON>>>'
        )
        self.assertFalse(ok2)
        self.assertIn("list of strings", err2)

    def test_ambiguous_review_returns_inconclusive(self):
        dec, _ = parse_review_verdict("Everything looks interesting maybe?")
        self.assertEqual(dec, "inconclusive")


if __name__ == "__main__":
    unittest.main()
