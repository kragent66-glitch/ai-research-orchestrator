"""Synthetic end-to-end demonstration of Milestone A Usage Analytics and Subscription Management.

Runs entirely locally with synthetic data and zero network calls.
"""
from __future__ import annotations

import json
from pathlib import Path
import tempfile

from research_orchestrator.store import Store
from research_orchestrator.usage_analytics import (
    export_usage_csv,
    export_usage_json,
    format_usage_summary,
    usage_optimization_report,
    usage_summary_report,
    write_usage_dashboard,
)
from research_orchestrator.usage_importers import import_external_usage
from research_orchestrator.usage_state import (
    record_attempt_usage,
    record_quota_event,
    set_usage_budget,
)


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="aro_usage_demo_") as tmp:
        root = Path(tmp)
        store = Store(root)
        store.init()
        store.create("MATH-1", "Prove theorem 1", "researcher", "Complete proof", "Independent pass")

        # 1. Orchestrator-managed attempt telemetry
        record_attempt_usage(
            store,
            attempt_id="att-math-1",
            task="MATH-1",
            role="implement",
            agent="claude",
            quota_group="anthropic-claude-subscription",
            session_id="sess-demo-1",
            model="claude-opus-4-6",
            task_type="mathematical_analysis",
            input_tokens=2400,
            output_tokens=650,
            cached_input_tokens=1200,
            duration_seconds=34.2,
            prompt_chars=4800,
            context_compacted=True,
        )

        # 2. Synthetic external Codex session log (explicit opt-in)
        codex_log = root / "codex_demo.jsonl"
        codex_log.write_text(
            "\n".join(
                json.dumps(ev)
                for ev in [
                    {"type": "session_meta", "payload": {"session_id": "codex-demo-1"}},
                    {"type": "turn_context", "payload": {"model": "gpt-5.3-codex", "effort": "high"}},
                    {
                        "type": "token_usage_record",
                        "timestamp": "2026-12-07T15:00:00Z",
                        "payload": {
                            "response_id": "resp-demo-1",
                            "usage": {
                                "input_tokens": 1100,
                                "cached_input_tokens": 300,
                                "output_tokens": 420,
                                "reasoning_output_tokens": 180,
                                "total_tokens": 1520,
                            },
                        },
                    },
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        imp = import_external_usage(store, "codex", path=codex_log, project="demo-project", allow_external=True)

        # 3. Quota event & budget
        record_quota_event(store, "anthropic-claude-subscription", "exhausted", reason="Synthetic demo limit")
        record_quota_event(store, "anthropic-claude-subscription", "recovered", reason="Synthetic demo recovery")
        set_usage_budget(store, scope_kind="global", period="daily", max_tokens=100000, action_on_exceed="warn")

        # 4. Reports, exports, and local dashboard
        summary = usage_summary_report(store, period="historical")
        opt = usage_optimization_report(store, period="historical")
        out_dir = root / "artifacts"
        export_usage_json(summary, out_dir / "usage_summary.json")
        export_usage_csv(store, out_dir / "usage_records.csv")
        dash = write_usage_dashboard(store, out_dir / "usage_dashboard.html")

        print(format_usage_summary(summary))
        print(f"\nImported external Codex records: {imp['imported']}")
        print(f"Optimization recommendations: {opt['recommendations']}")
        print(f"Local HTML dashboard written to: {dash}")


if __name__ == "__main__":
    main()
