"""Mock-only synchronization tests. No tokens or network required."""
import io
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from research_orchestrator.store import Store, ResearchError
from research_orchestrator.github_sync import (
    GitHub, STATES, apply, body, config, marker, plan, title,
)

ALIAS = "0123456789abcdef0123456789abcdef"
REPO = "example/synthetic"


class FakeGitHub:
    def __init__(self):
        self.rows = []
        self.members = []
        self.writes = []
        self.public = False
        self.project_public = False
        self.fail_option = False

    def request(self, method, path, payload=None):
        if method == "GET" and path == "/repos/" + REPO:
            return {"full_name": REPO, "private": not self.public,
                    "visibility": "public" if self.public else "private", "id": 42}
        if method == "GET":
            return dict(self.rows[0])
        self.writes.append((method, path, payload))
        if method == "POST":
            row = {"number": 1, "node_id": "I_1", "state": "open", "updated_at": "now", **payload}
            self.rows.append(row)
            return dict(row)
        self.rows[0].update(payload)
        return dict(self.rows[0])

    def issues(self, repo):
        return [dict(r) for r in self.rows]

    def project(self, p, allow_public):
        if self.project_public and not allow_public:
            raise ResearchError("Public project")
        return {"id": p["id"], "field": "F_1", "options": {s: s for s in STATES}, "public": self.project_public}

    def items(self, p):
        return [dict(r) for r in self.members]

    def add_item(self, project, issue):
        self.writes.append(("add", project, issue))
        self.members.append({"id": "PI_1", "issue": issue, "archived": False, "option": None})
        return "PI_1"

    def set_option(self, project, item, field, option):
        self.writes.append(("set", project, item, field, option))
        if self.fail_option:
            raise ResearchError("Simulated partial failure")
        self.members[0]["option"] = option


class SyncTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(self.tmp.name)
        self.store.init()
        self.store.create("T1", "SECRET TITLE", "SECRET PROJECT", "SECRET OBJECTIVE", "SECRET ACCEPTANCE")
        self.store.prompt("T1", "SECRET PROMPT", "SECRET AUTHOR")
        self.c = {"repository": REPO, "allowed_repositories": [REPO], "allow_public": False,
                  "tasks": {"T1": ALIAS}}
        self.gh = FakeGitHub()

    def project_config(self):
        self.c["project"] = {"id": "PVT_1", "field": "Research status", "options": {s: s for s in STATES}}

    def run_apply(self):
        return apply(self.store, self.c, self.gh, plan(self.store, self.c, self.gh)["approval"])

    def test_dry_run_redacts_and_never_writes(self):
        p = plan(self.store, self.c, self.gh)
        self.assertEqual(p["entries"][0]["issue_action"], "create")
        self.assertNotIn("SECRET", json.dumps(p))
        self.assertNotIn('"T1"', json.dumps(p))
        self.assertFalse(self.gh.writes)

    def test_create_then_idempotent(self):
        self.run_apply()
        self.assertEqual(len(self.gh.writes), 1)
        self.assertNotIn("SECRET", json.dumps(self.gh.writes))
        self.run_apply()
        self.assertEqual(len(self.gh.writes), 1)

    def test_update_status_without_closing(self):
        self.run_apply()
        self.store.start("T1", "SECRET AGENT")
        self.run_apply()
        self.assertEqual(self.gh.rows[0]["body"], body(ALIAS, "running"))
        self.assertEqual(self.gh.rows[0]["state"], "open")

    def test_stale_approval(self):
        p = plan(self.store, self.c, self.gh)
        self.store.start("T1", "agent")
        with self.assertRaisesRegex(ResearchError, "Plan changed"):
            apply(self.store, self.c, self.gh, p["approval"])
        self.assertFalse(self.gh.writes)

    def test_bad_approval(self):
        with self.assertRaises(ResearchError):
            apply(self.store, self.c, self.gh, "yes")
        self.assertFalse(self.gh.writes)

    def test_manual_edit_conflict(self):
        self.run_apply()
        self.gh.rows[0]["body"] += "\nUser note"
        with self.assertRaisesRegex(ResearchError, "edited"):
            plan(self.store, self.c, self.gh)

    def test_removed_marker_detected_by_title(self):
        self.run_apply()
        self.gh.rows[0]["body"] = "Human edit"
        with self.assertRaisesRegex(ResearchError, "edited"):
            plan(self.store, self.c, self.gh)

    def test_local_state_changes_between_plan_and_write(self):
        approved = plan(self.store, self.c, self.gh)["approval"]
        original = self.gh.issues
        def changed(repo):
            result = original(repo)
            self.store.start("T1", "agent")
            return result
        with patch.object(self.gh, "issues", side_effect=changed):
            with self.assertRaisesRegex(ResearchError, "Local status changed"):
                apply(self.store, self.c, self.gh, approved)
        self.assertFalse(self.gh.writes)

    def test_project_automation_unmapped_status(self):
        self.project_config()
        original = self.gh.add_item
        def changed(project, issue):
            result = original(project, issue)
            self.gh.members[0]["option"] = "external-option"
            return result
        with patch.object(self.gh, "add_item", side_effect=changed):
            with self.assertRaisesRegex(ResearchError, "Unmapped"):
                self.run_apply()
        self.assertEqual([w[0] for w in self.gh.writes], ["POST", "add"])

    def test_new_default_requires_separate_approval(self):
        self.project_config()
        initial = plan(self.store, self.c, self.gh)
        self.assertEqual(initial["entries"][0]["project_action"], "add_and_set")
        add = self.gh.add_item
        def with_default(project, issue):
            result = add(project, issue)
            self.gh.members[0]["option"] = "waiting"
            return result
        with patch.object(self.gh, "add_item", side_effect=with_default):
            with self.assertRaisesRegex(ResearchError, "different status"):
                apply(self.store, self.c, self.gh, initial["approval"])
        self.assertEqual([w[0] for w in self.gh.writes], ["POST", "add"])
        fresh = plan(self.store, self.c, self.gh)
        self.assertEqual(fresh["entries"][0]["item"]["option"], "waiting")
        apply(self.store, self.c, self.gh, fresh["approval"])
        self.assertEqual(self.gh.members[0]["option"], "ready")

    def test_duplicate_appearing_after_replan_stops_patch(self):
        self.run_apply()
        self.store.start("T1", "operator")
        approved = plan(self.store, self.c, self.gh)["approval"]
        current = self.gh.issues(REPO)
        duplicate = dict(current[0], number=2, node_id="I_2")
        with patch.object(self.gh, "issues", side_effect=[current, [*current, duplicate]]):
            with self.assertRaisesRegex(ResearchError, "Duplicate"):
                apply(self.store, self.c, self.gh, approved)
        self.assertEqual(len(self.gh.writes), 1)

    def test_lost_create_response_recovers_without_repeating_create(self):
        request = self.gh.request
        def lost(method, path, payload=None):
            result = request(method, path, payload)
            if method == "POST":
                raise ResearchError("Synthetic lost response")
            return result
        with patch.object(self.gh, "request", side_effect=lost):
            with self.assertRaisesRegex(ResearchError, "lost"):
                self.run_apply()
        self.run_apply()
        self.assertEqual([w[0] for w in self.gh.writes], ["POST"])

    def test_changed_configuration_stops_apply(self):
        path = Path(self.tmp.name) / "config.json"
        path.write_text(json.dumps({**self.c, "allow_public": True}))
        approved = plan(self.store, self.c, self.gh)["approval"]
        with self.assertRaisesRegex(ResearchError, "Configuration changed"):
            apply(self.store, self.c, self.gh, approved, path)
        self.assertFalse(self.gh.writes)

    def test_visibility_change_during_apply(self):
        approved = plan(self.store, self.c, self.gh)["approval"]
        get = self.gh.request
        calls = 0
        def changed(method, path, payload=None):
            nonlocal calls
            calls += 1
            if calls == 2:
                self.gh.public = True
            return get(method, path, payload)
        with patch.object(self.gh, "request", side_effect=changed):
            with self.assertRaisesRegex(ResearchError, "Public repository"):
                apply(self.store, self.c, self.gh, approved)
        self.assertFalse(self.gh.writes)

    def test_both_identifiers_removed_requires_manual_inventory(self):
        self.run_apply()
        self.gh.rows[0].update(title="Human title", body="Human note")
        fresh = plan(self.store, self.c, self.gh)
        self.assertEqual(fresh["entries"][0]["issue_action"], "create")

    def test_export_does_not_read_full_task_status(self):
        with patch.object(self.store, "status", side_effect=AssertionError("Private task data read")):
            self.run_apply()

    def test_duplicate_marker(self):
        self.run_apply()
        self.gh.rows.append(dict(self.gh.rows[0], number=2))
        with self.assertRaisesRegex(ResearchError, "Duplicate"):
            plan(self.store, self.c, self.gh)

    def test_closed_issue(self):
        self.run_apply()
        self.gh.rows[0]["state"] = "closed"
        with self.assertRaisesRegex(ResearchError, "closed"):
            plan(self.store, self.c, self.gh)

    def test_public_repository_requires_opt_in(self):
        self.gh.public = True
        with self.assertRaisesRegex(ResearchError, "Public repository"):
            plan(self.store, self.c, self.gh)
        self.c["allow_public"] = True
        self.assertTrue(plan(self.store, self.c, self.gh)["public"])

    def test_internal_repository_is_not_private_opt_in(self):
        metadata = {"full_name": REPO, "id": 42, "private": True, "visibility": "internal"}
        with patch.object(self.gh, "request", return_value=metadata):
            with self.assertRaisesRegex(ResearchError, "visibility"):
                self.run_apply()
        self.assertFalse(self.gh.writes)

    def test_issues_round_trip_through_http_transport(self):
        fake = self.gh
        observed = []
        class Opener:
            def open(self, req, timeout):
                method, path = req.get_method(), req.selector
                payload = json.loads(req.data) if req.data is not None else None
                observed.append((method, path, payload))
                if method == "GET" and "?" in path:
                    data = fake.issues(REPO)
                else:
                    data = fake.request(method, path, payload)
                return io.BytesIO(json.dumps(data).encode())
        transport = GitHub(token="dummy", opener=Opener())
        original = plan(self.store, self.c, transport)
        self.assertTrue(all(method == "GET" for method, _, _ in observed))
        apply(self.store, self.c, transport, original["approval"])
        fresh = plan(self.store, self.c, transport)
        apply(self.store, self.c, transport, fresh["approval"])
        writes = [(method, path, payload) for method, path, payload in observed if method != "GET"]
        self.assertEqual(writes, [("POST", "/repos/" + REPO + "/issues",
                                   {"title": title(ALIAS), "body": body(ALIAS, "ready")})])

    def test_public_project_requires_opt_in(self):
        self.project_config()
        self.gh.project_public = True
        with self.assertRaisesRegex(ResearchError, "Public project"):
            plan(self.store, self.c, self.gh)
        self.assertFalse(self.gh.writes)

    def test_project_add_and_status_update(self):
        self.project_config()
        self.run_apply()
        self.assertEqual([w[0] for w in self.gh.writes], ["POST", "add", "set"])
        self.run_apply()
        self.assertEqual(len(self.gh.writes), 3)
        self.store.start("T1", "agent")
        self.run_apply()
        self.assertEqual([w[0] for w in self.gh.writes[-2:]], ["PATCH", "set"])
        self.assertEqual(self.gh.members[0]["option"], "running")

    def test_partial_failure_replan(self):
        self.project_config()
        self.gh.fail_option = True
        with self.assertRaisesRegex(ResearchError, "partial"):
            self.run_apply()
        self.assertEqual(len(self.gh.rows), 1)
        self.assertEqual(len(self.gh.members), 1)
        self.gh.fail_option = False
        self.run_apply()
        self.assertEqual(len(self.gh.rows), 1)
        self.assertEqual(len(self.gh.members), 1)
        self.assertEqual(self.gh.members[0]["option"], "ready")

    def test_archived_item_conflict(self):
        self.project_config()
        self.run_apply()
        self.gh.members[0]["archived"] = True
        with self.assertRaisesRegex(ResearchError, "archived"):
            plan(self.store, self.c, self.gh)

    def test_config_validation(self):
        path = Path(self.tmp.name) / "sync.json"
        path.write_text(json.dumps(self.c), encoding="utf-8")
        self.assertEqual(config(path), self.c)
        for change in ({"allowed_repositories": ["other/repo"]}, {"tasks": {"T1": "private title"}},
                       {"token": "secret"}, {"allow_public": "yes"}, {"repository": "../x"}):
            path.write_text(json.dumps({**self.c, **change}), encoding="utf-8")
            with self.assertRaises(ResearchError):
                config(path)

    def test_unknown_task(self):
        self.c["tasks"] = {"T2": ALIAS}
        with self.assertRaisesRegex(ResearchError, "Unknown configured"):
            plan(self.store, self.c, self.gh)


class TransportTest(unittest.TestCase):
    def test_reject_invalid_token_without_echo(self):
        for token in ("secret\nheader", " secret", "secret\t"):
            with self.assertRaises(ResearchError) as exc:
                GitHub(token=token)
            self.assertNotIn(token, str(exc.exception))

    def test_issue_pagination_and_pr_filter(self):
        gh = GitHub(token="dummy")
        with patch.object(gh, "request", side_effect=[
            [{"number": n, "title": "Synthetic", "body": None} for n in range(100)],
            [{"number": 101, "title": "PR", "body": None, "pull_request": {}}, {"number": 102, "title": "Issue", "body": None}],
        ]) as request:
            self.assertEqual(len(gh.issues(REPO)), 101)
            self.assertIn("page=2", request.call_args.args[1])

    def test_partial_inventory_rejected(self):
        gh = GitHub(token="dummy")
        with patch.object(gh, "request", return_value=[{"number": 1}]):
            with self.assertRaisesRegex(ResearchError, "inventory"):
                gh.issues(REPO)

    def test_partial_graphql_data_rejected(self):
        gh = GitHub(token="dummy")
        with patch.object(gh, "request", return_value={"data": {"node": None}, "errors": [{}]}):
            with self.assertRaises(ResearchError):
                gh.graphql("query { viewer { login } }", {})

    def test_graphql_errors_are_sanitized(self):
        gh = GitHub(token="dummy")
        with patch.object(gh, "request", return_value={"errors": [{"message": "SECRET"}]}):
            with self.assertRaises(ResearchError) as exc:
                gh.graphql("query {}", {})
            self.assertNotIn("SECRET", str(exc.exception))

    def test_http_error_is_sanitized(self):
        class Opener:
            def open(self, req, timeout):
                raise urllib.error.HTTPError(req.full_url, 403, "SECRET", {}, None)
        gh = GitHub(token="dummy", opener=Opener())
        with self.assertRaisesRegex(ResearchError, "403") as exc:
            gh.request("GET", "/repos/example/synthetic")
        self.assertNotIn("SECRET", str(exc.exception))

    def test_project_schema_resolution(self):
        gh = GitHub(token="dummy")
        p = {"id": "PVT_1", "field": "Research status", "options": {s: s for s in STATES}}
        node = {"__typename": "ProjectV2", "id": "PVT_1", "public": False,
                "fields": {"nodes": [{"id": "F_1", "name": p["field"],
                                      "options": [{"id": "O_" + s, "name": s} for s in STATES]}],
                           "pageInfo": {"hasNextPage": False, "endCursor": None}}}
        with patch.object(gh, "graphql", return_value={"node": node}):
            self.assertEqual(gh.project(p, False)["options"]["ready"], "O_ready")

    def test_project_item_query(self):
        gh = GitHub(token="dummy")
        p = {"id": "PVT_1", "field": "Research status"}
        node = {"items": {"nodes": [{"id": "PI_1", "isArchived": False, "content": {"id": "I_1"},
                                     "fieldValueByName": {"optionId": "O_ready"}}],
                          "pageInfo": {"hasNextPage": False, "endCursor": None}}}
        with patch.object(gh, "graphql", return_value={"node": node}) as gql:
            self.assertEqual(gh.items(p), [{"id": "PI_1", "issue": "I_1", "archived": False, "option": "O_ready"}])
            self.assertIn("archivedStates:[ARCHIVED,NOT_ARCHIVED]", gql.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
