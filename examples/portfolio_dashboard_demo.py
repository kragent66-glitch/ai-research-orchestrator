"""Synthetic end-to-end demonstration of Milestone B Academic Portfolio & GitHub Dashboard Sync.

Uses an in-memory synthetic GitHub client; makes zero real network calls and never touches
any private academic dashboard or personal repository.
"""
from __future__ import annotations

from pathlib import Path
import tempfile
import uuid

from research_orchestrator.dashboard_sync import apply_dashboard_sync, plan_dashboard_sync
from research_orchestrator.editorial_state import set_lifecycle_phase
from research_orchestrator.portfolio import format_portfolio_report, portfolio_dashboard_report
from research_orchestrator.portfolio_state import add_portfolio_milestone, register_portfolio_project
from research_orchestrator.store import Store


class _DemoGitHubClient:
    def __init__(self) -> None:
        self._issues = [
            {"number": 101, "node_id": "I_teach_101", "title": "Prepare lecture notes", "body": "Teaching", "state": "open", "labels": [{"name": "teaching"}]},
            {"number": 102, "node_id": "I_grant_102", "title": "Submit grant report", "body": "Grants", "state": "open", "labels": [{"name": "grants"}]},
        ]
        self._next = 103

    def request(self, method: str, path: str, payload: dict | None = None) -> dict:
        if method == "GET" and path.startswith("/repos/"):
            return {"private": True}
        if method == "POST" and path.endswith("/issues"):
            num = self._next
            self._next += 1
            item = {
                "number": num,
                "node_id": f"I_demo_{num}",
                "title": payload["title"],
                "body": payload["body"],
                "state": "open",
                "labels": [{"name": lb} for lb in (payload.get("labels") or [])],
                "updated_at": "2026-12-07T18:00:00Z",
            }
            self._issues.append(item)
            return item
        raise RuntimeError(f"Unexpected call: {method} {path}")

    def issues(self, repo: str) -> list[dict]:
        return list(self._issues)


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="aro_portfolio_demo_") as tmp:
        base = Path(tmp)
        hub_dir = base / "hub"
        ws_dir = base / "paper_alpha"
        hub_dir.mkdir()
        ws_dir.mkdir()

        hub = Store(hub_dir)
        hub.init()
        ws = Store(ws_dir)
        ws.init()
        ws.create("T-1", "Verify Theorem 1", "researcher", "Check theorem", "Independent pass")
        ws.prompt("T-1", "Verify theorem 1 proof", "researcher")
        set_lifecycle_phase(ws, "scientific_verification", actor="pi", actor_kind="human", reason="Draft complete")

        register_portfolio_project(
            hub, "paper-alpha", ws_dir, display_name="Synthetic Paper Alpha",
            repository="example-org/paper-alpha", target_journal="Synthetic Journal",
            submission_status="preparing", priority=85, due="2027-02-01T00:00:00Z",
        )
        add_portfolio_milestone(hub, "paper-alpha", "Complete editorial pass", due="2027-01-20T00:00:00Z")

        report = portfolio_dashboard_report(hub)
        print(format_portfolio_report(report))

        cfg = {
            "repository": "example-org/academic-work-dashboard",
            "allowed_repositories": ["example-org/academic-work-dashboard"],
            "allow_public": False,
            "export_level": "aggregate_metrics",
            "task_bindings": [{"project_id": "paper-alpha", "task_id": "T-1", "alias": uuid.uuid4().hex}],
        }
        client = _DemoGitHubClient()
        plan = plan_dashboard_sync(hub, cfg, client=client)
        res = apply_dashboard_sync(hub, cfg, approve_digest=plan["approval_digest"], client=client)
        print(
            f"\nSynthetic dashboard sync completed: created={len(res['created_issues'])}, "
            f"ignored_non_research={res['ignored_non_research_count']}"
        )


if __name__ == "__main__":
    main()
