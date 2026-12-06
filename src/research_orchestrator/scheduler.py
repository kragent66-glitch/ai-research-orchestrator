"""Deterministic capacity-aware autonomous multi-agent scheduler."""
from __future__ import annotations

from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import signal
import sys
import threading
import time
from typing import Any, Callable, Mapping
import uuid

from researchproof.cli import LedgerError, audit as proof_audit, load as proof_load

from .adapters import (
    AgentAdapter,
    AgentRunRequest,
    AgentRunResult,
    ExecutionOutcome,
    build_adapter_from_config,
)
from .checkpoint import (
    build_continuation_prompt,
    build_verification_prompt,
    parse_and_validate_ai_checkpoint,
    parse_review_verdict,
)
from .isolation import (
    commit_worktree_for_review,
    detect_branch_conflicts,
    hash_workspace_files,
    inspect_workspace,
    integrate_task_branch,
    prepare_task_workspace,
    preserve_uncommitted_snapshot,
    workspace_lock,
)
from .policy import ExecutionPolicy, redact_sensitive
from .reporting import overnight_report
from .runtime_state import (
    acquire_lease,
    configure_task,
    count_task_attempts,
    create_execution_run,
    ensure_runtime_schema,
    finish_execution_run,
    get_provider_capacity,
    get_run_control,
    get_task_dependencies,
    get_task_settings_map,
    increment_review_cycle,
    iso_utc,
    list_agent_configs,
    mark_quota_available,
    mark_quota_unavailable,
    parse_iso,
    record_attempt_finish,
    record_attempt_start,
    recover_stale_state,
    release_lease,
    renew_lease,
    save_checkpoint,
    scheduler_lock,
    seed_default_agents,
    set_run_control,
)
from .store import ResearchError, Store, identity, now


def _inspect_proof_ledgers(directory: Path) -> str | None:
    """Check any standard ResearchProof ledger files present in directory (never modifies them)."""
    candidates = [directory / "claims.json", directory / "proof.json"]
    candidates.extend(sorted(directory.glob("*.proof.json")))
    seen: set[Path] = set()
    summaries: list[str] = []
    for path in candidates:
        resolved = path.resolve()
        if resolved in seen or not path.is_file():
            continue
        seen.add(resolved)
        try:
            res = proof_audit(path, proof_load(path))
            counts = res.get("counts", {})
            summaries.append(f"{path.name}: {json.dumps(counts, sort_keys=True)}")
        except (LedgerError, OSError, json.JSONDecodeError) as exc:
            summaries.append(f"{path.name}: audit error ({redact_sensitive(str(exc))})")
    return "\n".join(summaries) if summaries else None


class AutonomousScheduler:
    """Deterministic Python scheduler independent of any LLM."""

    def __init__(
        self,
        store: Store,
        policy: ExecutionPolicy | None = None,
        *,
        adapter_overrides: Mapping[str, AgentAdapter] | None = None,
        clock: Callable[[], datetime] | None = None,
        sleep_fn: Callable[[float], None] | None = None,
        install_signals: bool = True,
    ) -> None:
        self.store = store
        self.policy = policy or ExecutionPolicy()
        self.adapter_overrides = dict(adapter_overrides or {})
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.sleep_fn = sleep_fn or time.sleep
        self.install_signals = install_signals
        self.cancel_event = threading.Event()
        self._db_write_lock = threading.RLock()

    def _adapter_for(self, cfg: Mapping[str, Any]) -> AgentAdapter:
        return build_adapter_from_config(cfg, overrides=self.adapter_overrides)

    def _is_agent_allowed(self, cfg: Mapping[str, Any]) -> bool:
        if not cfg.get("enabled"):
            return False
        if self.policy.allowed_agents is not None:
            allowed = {identity(a) for a in self.policy.allowed_agents}
            if identity(str(cfg["name"])) not in allowed:
                return False
        return True

    def _refresh_agent_pool(
        self,
        *,
        now_dt: datetime,
    ) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
        configs = seed_default_agents(self.store)
        capacity = get_provider_capacity(self.store, now_dt=now_dt)
        eligible: list[dict[str, Any]] = []
        blocked: dict[str, dict[str, Any]] = {}

        for cfg in configs:
            name = cfg["name"]
            if not cfg["enabled"]:
                blocked[name] = {"reason": "disabled_in_config"}
                continue
            if self.policy.allowed_agents is not None and identity(name) not in {identity(x) for x in self.policy.allowed_agents}:
                blocked[name] = {"reason": "excluded_by_run_policy"}
                continue
            cap_info = capacity.get(cfg["quota_group"], {"status": "available"})
            if cap_info["status"] != "available":
                blocked[name] = {
                    "reason": f"quota_group_{cap_info['status']}",
                    "quota_group": cfg["quota_group"],
                    "unavailable_until": cap_info.get("unavailable_until"),
                    "detail": cap_info.get("reason", ""),
                }
                continue
            adapter = self._adapter_for(cfg)
            preflight = adapter.preflight_billing(
                self.policy,
                agent_spend_cap=float(cfg.get("max_additional_spend", 0.0)),
            )
            if not preflight.eligible:
                blocked[name] = {
                    "reason": "preflight_rejected",
                    "billing_mode": preflight.billing_mode,
                    "requires_interactive_auth": preflight.requires_interactive_auth,
                    "detail": preflight.reason,
                }
                continue
            eligible.append({**cfg, "_adapter": adapter, "_preflight": preflight})

        return eligible, blocked

    def _is_dependency_satisfied(
        self,
        dep_task: dict[str, Any],
        dep_settings: dict[str, Any],
    ) -> bool:
        if dep_settings.get("needs_human_decision"):
            return False
        if dep_task["status"] == "approved":
            return True
        if dep_task["status"] == "review":
            if not dep_settings.get("review_required", True) or not self.policy.require_independent_review:
                return True
            decs = dep_task.get("review_decisions") or []
            return bool(decs) and all(d == "pass" for d in decs)
        return False

    def _collect_work_queue(self, now_dt: datetime) -> dict[str, Any]:
        tasks = self.store.status()
        task_map = {t["id"]: t for t in tasks}
        deps = get_task_dependencies(self.store)
        settings_map = get_task_settings_map(self.store)

        ready_impl: list[tuple[int, str, dict[str, Any], dict[str, Any]]] = []
        ready_review: list[tuple[int, str, dict[str, Any], dict[str, Any]]] = []
        blocked_tasks: list[dict[str, Any]] = []

        for t in tasks:
            tid = t["id"]
            st = t["status"]
            cfg = settings_map.get(
                tid,
                {
                    "priority": 50,
                    "task_type": "general",
                    "preferred_agents": [],
                    "max_attempts": self.policy.max_attempts_per_task,
                    "review_required": self.policy.require_independent_review,
                    "review_cycles": 0,
                    "max_review_cycles": self.policy.max_review_cycles,
                    "needs_human_decision": False,
                    "human_decision_reason": "",
                },
            )
            if st == "approved":
                continue
            if st == "draft" or t["revision"] < 1:
                blocked_tasks.append({"task": tid, "status": st, "reason": "needs_initial_prompt"})
                continue
            if cfg.get("needs_human_decision"):
                blocked_tasks.append({"task": tid, "status": st, "reason": "needs_human_decision", "detail": cfg.get("human_decision_reason", "")})
                continue

            if st in ("ready", "waiting"):
                unmet = [
                    d for d in deps.get(tid, [])
                    if d not in task_map or not self._is_dependency_satisfied(
                        task_map[d],
                        settings_map.get(d, {"review_required": self.policy.require_independent_review, "needs_human_decision": False}),
                    )
                ]
                if unmet:
                    blocked_tasks.append({"task": tid, "status": st, "reason": "unmet_dependencies", "depends_on": unmet})
                    continue
                used_attempts = count_task_attempts(self.store, tid, t["revision"], role="implement")
                max_att = min(int(cfg["max_attempts"]), self.policy.max_attempts_per_task)
                if used_attempts >= max_att:
                    blocked_tasks.append({"task": tid, "status": st, "reason": "attempt_budget_exhausted"})
                    continue
                ready_impl.append((int(cfg["priority"]), tid, t, cfg))

            elif st == "review":
                review_req = bool(cfg.get("review_required", True)) and self.policy.require_independent_review
                if not review_req:
                    continue
                if not t.get("review_decisions"):
                    ready_review.append((int(cfg["priority"]) + 10, tid, t, cfg))

        ready_impl.sort(key=lambda item: (-item[0], item[1]))
        ready_review.sort(key=lambda item: (-item[0], item[1]))
        return {
            "ready_implement": ready_impl,
            "ready_review": ready_review,
            "blocked": blocked_tasks,
            "total_open": len([t for t in tasks if t["status"] != "approved"]),
        }

    def _select_agent_for_implement(
        self,
        task_cfg: dict[str, Any],
        eligible_agents: list[dict[str, Any]],
        last_failed_agent: str | None = None,
    ) -> dict[str, Any] | None:
        if not eligible_agents:
            return None
        preferred = [identity(a) for a in task_cfg.get("preferred_agents", [])]
        task_type = str(task_cfg.get("task_type", "general")).casefold()

        def score(ag: dict[str, Any]) -> tuple[int, int, int, int, str]:
            name = identity(ag["name"])
            not_last_failed = 1 if (last_failed_agent is None or name != identity(last_failed_agent)) else 0
            in_task_pref = 1 if name in preferred else 0
            in_agent_pref = 1 if task_type in [p.casefold() for p in ag.get("task_preferences", [])] else 0
            in_caps = 1 if task_type in [c.casefold() for c in ag.get("capabilities", [])] else 0
            pref_order = -preferred.index(name) if name in preferred else 0
            return (not_last_failed, in_task_pref, in_agent_pref, in_caps, pref_order, name)

        # Sort descending by preference tuple (except name ascending tiebreak handled cleanly).
        ranked = sorted(eligible_agents, key=lambda ag: (-score(ag)[0], -score(ag)[1], -score(ag)[2], -score(ag)[3], -score(ag)[4], ag["name"]))
        return ranked[0]

    def _cooldown_wait_candidates(
        self,
        queue: dict[str, Any],
        blocked_agents: Mapping[str, Mapping[str, Any]],
        cur_dt: datetime,
    ) -> list[datetime]:
        """Return cooldown wake timestamps ONLY for agents that could legally serve pending work."""
        cooled = {
            identity(name): parse_iso(str(info.get("unavailable_until")))
            for name, info in blocked_agents.items()
            if info.get("reason") == "quota_group_cooldown" and info.get("unavailable_until")
        }
        cooled = {name: dt for name, dt in cooled.items() if dt is not None and dt > cur_dt}
        if not cooled:
            return []

        if queue["ready_implement"]:
            return list(cooled.values())

        wake_times: list[datetime] = []
        with self.store.transaction() as db:
            for _prio, tid, t, _cfg in queue["ready_review"]:
                impl_agents = {
                    identity(r[0])
                    for r in db.execute(
                        "SELECT agent FROM handoffs WHERE task=? AND revision=?", (tid, t["revision"])
                    ).fetchall()
                }
                for name, dt in cooled.items():
                    if name not in impl_agents:
                        wake_times.append(dt)
        return wake_times

    def _wait_for_capacity(
        self,
        next_wake: datetime,
        cur_dt: datetime,
        deadline_dt: datetime | None,
    ) -> tuple[bool, str | None, str | None]:
        """Wait boundedly until capacity resets; return (continue_loop, exit_status, stop_reason)."""
        if deadline_dt is not None and next_wake >= deadline_dt:
            return False, "waiting_capacity", "all_agents_unavailable_beyond_window"
        wait_seconds = min(
            max(0.1, (next_wake - cur_dt).total_seconds()),
            float(self.policy.backoff_max_seconds),
        )
        if deadline_dt is not None:
            remaining = (deadline_dt - cur_dt).total_seconds()
            if remaining <= 0:
                return False, "window_expired", "execution_window_elapsed"
            wait_seconds = min(wait_seconds, remaining)

        if self.sleep_fn is time.sleep:
            slept = 0.0
            while slept < wait_seconds:
                if self.cancel_event.is_set():
                    return False, "stopped", "stop_requested"
                ctrl = get_run_control(self.store)
                if ctrl["state"] == "stop_requested":
                    return False, "stopped", ctrl.get("reason") or "stop_requested"
                now_real = self.clock()
                if deadline_dt is not None and now_real >= deadline_dt:
                    return False, "window_expired", "execution_window_elapsed"
                step = min(1.0, wait_seconds - slept)
                self.sleep_fn(step)
                slept += step
            return True, None, None

        before = self.clock()
        self.sleep_fn(wait_seconds)
        after = self.clock()
        if after <= before:
            return False, "waiting_capacity", "clock_not_advancing_during_wait"
        return True, None, None

    def _select_agent_for_review(
        self,
        tid: str,
        prompt_revision: int,
        eligible_agents: list[dict[str, Any]],
    ) -> dict[str, Any] | None:
        if not eligible_agents:
            return None
        with self.store.transaction() as db:
            impl_agents = {
                identity(r[0])
                for r in db.execute(
                    "SELECT agent FROM handoffs WHERE task=? AND revision=?", (tid, prompt_revision)
                ).fetchall()
            }
            impl_qgroups = {
                r[0]
                for r in db.execute(
                    "SELECT quota_group FROM execution_attempts WHERE task=? AND prompt_revision=? AND role='implement'",
                    (tid, prompt_revision),
                ).fetchall()
            }
        # Strictly exclude any implementing agent identity for this revision (matches Store.review()).
        candidates = [ag for ag in eligible_agents if identity(ag["name"]) not in impl_agents]
        if not candidates:
            return None
        # Prefer a different provider/quota_group first, then verification preference.
        candidates.sort(
            key=lambda ag: (
                0 if ag["quota_group"] not in impl_qgroups else 1,
                0 if "verification" in [p.casefold() for p in ag.get("task_preferences", [])] else 1,
                ag["name"],
            )
        )
        return candidates[0]

    def dry_run(self) -> dict[str, Any]:
        """Inspect readiness, preflight billing checks, capacity, and planned assignments."""
        now_dt = self.clock()
        eligible, blocked_agents = self._refresh_agent_pool(now_dt=now_dt)
        queue = self._collect_work_queue(now_dt)

        planned_impl = []
        for prio, tid, t, cfg in queue["ready_implement"]:
            chosen = self._select_agent_for_implement(cfg, eligible)
            planned_impl.append(
                {
                    "task": tid,
                    "role": "implement",
                    "priority": prio,
                    "selected_agent": chosen["name"] if chosen else None,
                    "selected_quota_group": chosen["quota_group"] if chosen else None,
                }
            )
        planned_rev = []
        for prio, tid, t, cfg in queue["ready_review"]:
            chosen = self._select_agent_for_review(tid, t["revision"], eligible)
            planned_rev.append(
                {
                    "task": tid,
                    "role": "review",
                    "priority": prio,
                    "selected_agent": chosen["name"] if chosen else None,
                    "reason_if_none": None if chosen else "No independent verifier outside implementing agent(s) is currently eligible",
                }
            )
        return {
            "dry_run": True,
            "policy": self.policy.to_dict(),
            "eligible_agents": [
                {
                    "name": ag["name"],
                    "quota_group": ag["quota_group"],
                    "billing_mode": ag["_preflight"].billing_mode,
                    "uncertainties": list(ag["_preflight"].uncertainties),
                }
                for ag in eligible
            ],
            "blocked_agents": blocked_agents,
            "planned_implementations": planned_impl,
            "planned_reviews": planned_rev,
            "blocked_tasks": queue["blocked"],
        }

    def _run_implement_attempt(
        self,
        run_id: str,
        task: dict[str, Any],
        task_cfg: dict[str, Any],
        agent_cfg: dict[str, Any],
        *,
        shared_dir_lock_active: bool = False,
    ) -> dict[str, Any]:
        tid = task["id"]
        agent_name = agent_cfg["name"]
        adapter: AgentAdapter = agent_cfg["_adapter"]
        attempt_id = uuid.uuid4().hex[:12]
        worker_id = f"worker-{threading.get_ident()}"

        prep = prepare_task_workspace(
            self.store.root,
            tid,
            isolation_mode=self.policy.workspace_isolation,
        )
        baseline_hashes = None if prep.is_git else hash_workspace_files(prep.working_dir)
        log_rel = Path(".research") / "logs" / f"attempt-{attempt_id}.log"
        log_abs = self.store.root / log_rel

        with self._db_write_lock:
            leased = acquire_lease(
                self.store,
                tid,
                run_id,
                attempt_id,
                worker_id,
                ttl_seconds=self.policy.lease_ttl_seconds,
                worktree_path=str(prep.working_dir),
                branch=prep.branch,
                now_dt=self.clock(),
            )
            if not leased:
                return {"task": tid, "outcome": "lease_busy", "agent": agent_name}
            # Transition store task status -> running cleanly if not already running by same agent.
            resume_ctx = self.store.resume(tid)
            if resume_ctx["task"]["status"] in ("ready", "waiting"):
                self.store.start(tid, agent_name)
            elif resume_ctx["task"]["status"] == "running" and identity(resume_ctx["task"]["owner"] or "") != identity(agent_name):
                release_lease(self.store, tid, attempt_id)
                return {"task": tid, "outcome": "owner_conflict", "agent": agent_name}
            record_attempt_start(
                self.store,
                attempt_id=attempt_id,
                run_id=run_id,
                tid=tid,
                prompt_revision=task["revision"],
                role="implement",
                agent=agent_name,
                quota_group=agent_cfg["quota_group"],
                start_commit=prep.start_commit,
                branch=prep.branch,
                worktree_path=str(prep.working_dir),
                billing_mode=agent_cfg["_preflight"].billing_mode,
                log_path=log_rel.as_posix(),
            )
            last_cp = None
            with self.store.transaction() as db:
                row = db.execute(
                    "SELECT * FROM checkpoints WHERE task=? AND valid=1 ORDER BY rowid DESC LIMIT 1",
                    (tid,),
                ).fetchone()
                if row:
                    last_cp = {
                        **dict(row),
                        "machine_evidence": json.loads(row["machine_evidence_json"]),
                        "ai_report": json.loads(row["ai_report_json"]),
                    }
            prompt_text = build_continuation_prompt(
                task=resume_ctx["task"],
                prompt_body=resume_ctx["prompt"]["body"],
                last_handoff=resume_ctx["handoff"],
                last_checkpoint=last_cp,
                reviews=resume_ctx["current_reviews"],
            )

        hb_stop = threading.Event()

        def _heartbeat() -> None:
            while not hb_stop.wait(self.policy.heartbeat_interval_seconds):
                with self._db_write_lock:
                    renew_lease(
                        self.store, tid, attempt_id,
                        ttl_seconds=self.policy.lease_ttl_seconds, now_dt=self.clock(),
                    )

        hb_thread = threading.Thread(target=_heartbeat, daemon=True)
        hb_thread.start()

        prev_session = None
        if last_cp and last_cp.get("agent") == agent_name:
            prev_session = last_cp.get("session_id")

        req = AgentRunRequest(
            attempt_id=attempt_id,
            task_id=tid,
            prompt=prompt_text,
            cwd=prep.working_dir,
            role="implement",
            session_id=prev_session,
            model=agent_cfg.get("model"),
            timeout_seconds=self.policy.attempt_timeout_seconds,
            log_path=log_abs,
            policy=self.policy,
        )

        try:
            result = adapter.execute(req, cancel_event=self.cancel_event)
        finally:
            hb_stop.set()
            hb_thread.join(timeout=2)

        obs = inspect_workspace(
            prep.working_dir,
            start_commit=prep.start_commit,
            baseline_hashes=baseline_hashes,
        )
        cp_valid, ai_report, cp_err = parse_and_validate_ai_checkpoint(result.final_output)
        end_commit = obs.get("head_commit")

        with self._db_write_lock:
            try:
                if result.outcome == ExecutionOutcome.USAGE_LIMIT:
                    snap_rel = preserve_uncommitted_snapshot(self.store.root, prep.working_dir, tid, attempt_id)
                    if snap_rel:
                        obs["preserved_snapshot"] = snap_rel
                    mark_quota_unavailable(
                        self.store,
                        agent_cfg["quota_group"],
                        result.error_message or "Usage limit reached",
                        unavailable_until=result.reset_at,
                        error_class="usage_limit",
                        backoff_base=self.policy.backoff_base_seconds,
                        backoff_max=self.policy.backoff_max_seconds,
                        now_dt=self.clock(),
                    )
                    cont = build_continuation_prompt(
                        task=resume_ctx["task"],
                        prompt_body=resume_ctx["prompt"]["body"],
                        last_handoff=resume_ctx["handoff"],
                        last_checkpoint={"machine_evidence": obs, "ai_report": ai_report if cp_valid else {}},
                        reviews=resume_ctx["current_reviews"],
                    )
                    save_checkpoint(
                        self.store, tid=tid, attempt_id=attempt_id, prompt_revision=task["revision"],
                        agent=agent_name, session_id=result.session_id, source="usage_limit_failover",
                        valid=cp_valid, machine_evidence=obs, ai_report=ai_report, continuation_prompt=cont,
                    )
                    handoff_payload = {
                        "agent": agent_name,
                        "status": "waiting",
                        "prompt_revision": task["revision"],
                        "last_action": f"Agent {agent_name} reached usage limit; checkpoint and artifacts preserved.",
                        "remaining_work": ", ".join(ai_report.get("remaining_work", [])) or "Transfer to next available agent and complete task deliverables.",
                        "continuation_prompt": cont,
                        "expected_deliverables": task["acceptance"],
                        "next_action": "Transfer task to next eligible agent after usage limit",
                        "blocker": f"Usage limit reached on quota group {agent_cfg['quota_group']}",
                        **({"resume_at": result.reset_at} if result.reset_at else {}),
                        **({"branch": prep.branch} if prep.branch else {}),
                        "working_directory": str(prep.working_dir),
                    }
                    hid = self.store.handoff(tid, handoff_payload)
                    record_attempt_finish(
                        self.store, attempt_id=attempt_id, status="failed", outcome=result.outcome.value,
                        exit_code=result.exit_code, duration_seconds=result.duration_seconds,
                        session_id=result.session_id, end_commit=end_commit,
                        estimated_additional_spend=result.estimated_additional_spend_usd,
                        error_summary=result.error_message, review_handoff_id=hid,
                    )
                    return {"task": tid, "outcome": result.outcome.value, "agent": agent_name, "failover": True}

                if result.outcome in (
                    ExecutionOutcome.AUTH_REQUIRED,
                    ExecutionOutcome.SPEND_AUTH_REQUIRED,
                    ExecutionOutcome.TEMP_SERVICE_ERROR,
                    ExecutionOutcome.NETWORK_UNAVAILABLE,
                    ExecutionOutcome.TIMEOUT,
                    ExecutionOutcome.PERMISSION_REQUIRED,
                    ExecutionOutcome.INVALID_TASK,
                    ExecutionOutcome.UNKNOWN_FAILURE,
                ):
                    snap_rel = preserve_uncommitted_snapshot(self.store.root, prep.working_dir, tid, attempt_id)
                    if snap_rel:
                        obs["preserved_snapshot"] = snap_rel
                    if result.outcome == ExecutionOutcome.AUTH_REQUIRED:
                        mark_quota_unavailable(
                            self.store, agent_cfg["quota_group"], result.error_message or "Auth required",
                            unavailable_until=None, error_class="auth_required", now_dt=self.clock(),
                        )
                    elif result.outcome == ExecutionOutcome.SPEND_AUTH_REQUIRED:
                        mark_quota_unavailable(
                            self.store, agent_cfg["quota_group"], result.error_message or "Spend authorization required",
                            unavailable_until=None, error_class="auth_required", now_dt=self.clock(),
                        )
                    elif result.outcome in (ExecutionOutcome.TEMP_SERVICE_ERROR, ExecutionOutcome.NETWORK_UNAVAILABLE):
                        mark_quota_unavailable(
                            self.store, agent_cfg["quota_group"], result.error_message or result.outcome.value,
                            unavailable_until=None, error_class=result.outcome.value,
                            backoff_base=min(60, self.policy.backoff_base_seconds),
                            backoff_max=self.policy.backoff_max_seconds,
                            now_dt=self.clock(),
                        )
                    cont = build_continuation_prompt(
                        task=resume_ctx["task"],
                        prompt_body=resume_ctx["prompt"]["body"],
                        last_handoff=resume_ctx["handoff"],
                        last_checkpoint={"machine_evidence": obs, "ai_report": ai_report if cp_valid else {}},
                        reviews=resume_ctx["current_reviews"],
                    )
                    save_checkpoint(
                        self.store, tid=tid, attempt_id=attempt_id, prompt_revision=task["revision"],
                        agent=agent_name, session_id=result.session_id, source="failure_recovery",
                        valid=cp_valid, machine_evidence=obs, ai_report=ai_report, continuation_prompt=cont,
                    )
                    hid = self.store.handoff(
                        tid,
                        {
                            "agent": agent_name,
                            "status": "waiting",
                            "prompt_revision": task["revision"],
                            "last_action": f"Attempt ended with {result.outcome.value}; preserved state.",
                            "remaining_work": "Retry or transfer to another eligible agent.",
                            "continuation_prompt": cont,
                            "expected_deliverables": task["acceptance"],
                            "next_action": f"Recover from {result.outcome.value}",
                            "blocker": redact_sensitive(result.error_message) or result.outcome.value,
                            **({"branch": prep.branch} if prep.branch else {}),
                            "working_directory": str(prep.working_dir),
                        },
                    )
                    record_attempt_finish(
                        self.store, attempt_id=attempt_id, status="failed", outcome=result.outcome.value,
                        exit_code=result.exit_code, duration_seconds=result.duration_seconds,
                        session_id=result.session_id, end_commit=end_commit,
                        estimated_additional_spend=result.estimated_additional_spend_usd,
                        error_summary=result.error_message, review_handoff_id=hid,
                    )
                    return {"task": tid, "outcome": result.outcome.value, "agent": agent_name}

                # Outcome is SUCCESS — apply strict non-trivial validation!
                mark_quota_available(self.store, agent_cfg["quota_group"], now_dt=self.clock())
                no_progress = (
                    not obs["all_changed_files"]
                    and not result.final_output.strip()
                    and result.events_count == 0
                )
                partial_only = ai_report.get("ready_for_review") is False
                if not cp_valid or no_progress or partial_only:
                    reason = (
                        cp_err if not cp_valid
                        else ("Agent returned exit 0 with empty output and no file changes" if no_progress else "Agent checkpoint indicates partial work remaining")
                    )
                    snap_rel = preserve_uncommitted_snapshot(self.store.root, prep.working_dir, tid, attempt_id)
                    if snap_rel:
                        obs["preserved_snapshot"] = snap_rel
                    cont = build_continuation_prompt(
                        task=resume_ctx["task"],
                        prompt_body=resume_ctx["prompt"]["body"],
                        last_handoff=resume_ctx["handoff"],
                        last_checkpoint=last_cp,
                        reviews=resume_ctx["current_reviews"],
                    )
                    save_checkpoint(
                        self.store, tid=tid, attempt_id=attempt_id, prompt_revision=task["revision"],
                        agent=agent_name, session_id=result.session_id,
                        source="invalid_checkpoint" if not cp_valid else "partial_progress",
                        valid=cp_valid, machine_evidence=obs, ai_report=ai_report, continuation_prompt=cont,
                    )
                    hid = self.store.handoff(
                        tid,
                        {
                            "agent": agent_name,
                            "status": "waiting",
                            "prompt_revision": task["revision"],
                            "last_action": f"Attempt completed with conservative hold: {reason}",
                            "remaining_work": ", ".join(ai_report.get("remaining_work", [])) or "Complete implementation and emit valid review deliverable.",
                            "continuation_prompt": cont,
                            "expected_deliverables": task["acceptance"],
                            "next_action": "Continue implementation cleanly",
                            "blocker": reason,
                            **({"branch": prep.branch} if prep.branch else {}),
                            "working_directory": str(prep.working_dir),
                        },
                    )
                    record_attempt_finish(
                        self.store, attempt_id=attempt_id,
                        status="failed" if not cp_valid or no_progress else "partial",
                        outcome="invalid_checkpoint" if not cp_valid else ("no_progress" if no_progress else "partial"),
                        exit_code=result.exit_code, duration_seconds=result.duration_seconds,
                        session_id=result.session_id, end_commit=end_commit,
                        estimated_additional_spend=result.estimated_additional_spend_usd,
                        error_summary=reason, review_handoff_id=hid,
                    )
                    return {"task": tid, "outcome": "partial_or_invalid", "agent": agent_name}

                # Clean deliverables on isolated branch and check for conflicts.
                if prep.isolated and prep.is_git:
                    end_commit = commit_worktree_for_review(prep.working_dir, tid, agent_name)
                    obs = inspect_workspace(prep.working_dir, start_commit=prep.start_commit)
                    other_files: dict[str, list[str]] = {}
                    for other_t in self.store.status():
                        if other_t["id"] != tid and other_t["status"] in ("running", "waiting", "review") and prep.base_branch:
                            from .isolation import branch_changed_files
                            bf = branch_changed_files(self.store.root, f"aro/{other_t['id']}", prep.base_branch)
                            if bf:
                                other_files[other_t["id"]] = bf
                    conflict_info = detect_branch_conflicts(
                        self.store.root, prep.branch or "", prep.base_branch or "", other_active_files=other_files,
                    )
                    obs["conflict_check"] = conflict_info
                    if conflict_info["has_conflicts"]:
                        cont = build_continuation_prompt(
                            task=resume_ctx["task"],
                            prompt_body=resume_ctx["prompt"]["body"],
                            last_handoff=resume_ctx["handoff"],
                            last_checkpoint={"machine_evidence": obs, "ai_report": ai_report},
                            reviews=resume_ctx["current_reviews"],
                        )
                        save_checkpoint(
                            self.store, tid=tid, attempt_id=attempt_id, prompt_revision=task["revision"],
                            agent=agent_name, session_id=result.session_id, source="conflict_detected",
                            valid=True, machine_evidence=obs, ai_report=ai_report, continuation_prompt=cont,
                        )
                        configure_task(
                            self.store, tid,
                            needs_human_decision=True,
                            human_decision_reason="Conflicting file modifications or Git merge conflict detected; manual review required before overwrite.",
                        )
                        hid = self.store.handoff(
                            tid,
                            {
                                "agent": agent_name,
                                "status": "waiting",
                                "prompt_revision": task["revision"],
                                "last_action": f"Preserved changes on {prep.branch}; conflict detected against target/peer branches.",
                                "remaining_work": "Human decision required to resolve overlapping modifications.",
                                "continuation_prompt": cont,
                                "expected_deliverables": task["acceptance"],
                                "next_action": "Inspect conflict report and resolve manually",
                                "blocker": json.dumps(conflict_info, ensure_ascii=False),
                                **({"branch": prep.branch} if prep.branch else {}),
                                "working_directory": str(prep.working_dir),
                            },
                        )
                        record_attempt_finish(
                            self.store, attempt_id=attempt_id, status="succeeded_with_conflict", outcome="conflict_detected",
                            exit_code=result.exit_code, duration_seconds=result.duration_seconds,
                            session_id=result.session_id, end_commit=end_commit,
                            estimated_additional_spend=result.estimated_additional_spend_usd,
                            error_summary="File overlap or merge conflict detected", review_handoff_id=hid,
                        )
                        return {"task": tid, "outcome": "conflict_detected", "agent": agent_name, "conflicts": conflict_info}

                # Ready for independent verification (or branch preservation if no review needed).
                save_checkpoint(
                    self.store, tid=tid, attempt_id=attempt_id, prompt_revision=task["revision"],
                    agent=agent_name, session_id=result.session_id, source="implementation_complete",
                    valid=True, machine_evidence=obs, ai_report=ai_report,
                    continuation_prompt=f"Inspect deliverables on branch {prep.branch or 'working tree'} for revision {task['revision']}.",
                )
                handoff_body = {
                    "agent": agent_name,
                    "status": "review",
                    "prompt_revision": task["revision"],
                    "last_action": result.summary or f"Completed implementation by {agent_name}",
                    "remaining_work": "Independent verification required prior to researcher approval.",
                    "continuation_prompt": f"Verify deliverables for {tid} (revision {task['revision']}) against acceptance criteria.",
                    "expected_deliverables": task["acceptance"],
                    "next_action": "Run independent verification",
                    "uncommitted_changes": "none",
                    "working_directory": str(prep.working_dir),
                }
                if prep.branch:
                    handoff_body["branch"] = prep.branch
                if prep.start_commit:
                    handoff_body["base_commit"] = prep.start_commit
                if end_commit:
                    handoff_body["commit"] = end_commit
                if obs["all_changed_files"]:
                    handoff_body["outputs"] = ", ".join(obs["all_changed_files"][:20])
                hid = self.store.handoff(tid, handoff_body)
                record_attempt_finish(
                    self.store, attempt_id=attempt_id, status="succeeded", outcome=ExecutionOutcome.SUCCESS.value,
                    exit_code=result.exit_code, duration_seconds=result.duration_seconds,
                    session_id=result.session_id, end_commit=end_commit,
                    estimated_additional_spend=result.estimated_additional_spend_usd,
                    review_handoff_id=hid,
                )
                return {"task": tid, "outcome": "ready_for_review", "agent": agent_name, "handoff_id": hid}
            finally:
                release_lease(self.store, tid, attempt_id)

    def _run_review_attempt(
        self,
        run_id: str,
        task: dict[str, Any],
        task_cfg: dict[str, Any],
        verifier_cfg: dict[str, Any],
    ) -> dict[str, Any]:
        tid = task["id"]
        verifier_name = verifier_cfg["name"]
        adapter: AgentAdapter = verifier_cfg["_adapter"]
        attempt_id = uuid.uuid4().hex[:12]
        worker_id = f"verifier-{threading.get_ident()}"

        prep = prepare_task_workspace(self.store.root, tid, isolation_mode=self.policy.workspace_isolation)
        log_rel = Path(".research") / "logs" / f"attempt-{attempt_id}.log"
        log_abs = self.store.root / log_rel

        with self._db_write_lock:
            if not acquire_lease(
                self.store, tid, run_id, attempt_id, worker_id,
                ttl_seconds=self.policy.lease_ttl_seconds,
                worktree_path=str(prep.working_dir), branch=prep.branch, now_dt=self.clock(),
            ):
                return {"task": tid, "outcome": "lease_busy", "agent": verifier_name}
            resume_ctx = self.store.resume(tid)
            handoff = resume_ctx["handoff"]
            if handoff is None or resume_ctx["task"]["status"] != "review":
                release_lease(self.store, tid, attempt_id)
                return {"task": tid, "outcome": "not_in_review", "agent": verifier_name}
            with self.store.transaction() as db:
                row = db.execute(
                    "SELECT * FROM checkpoints WHERE task=? AND valid=1 ORDER BY rowid DESC LIMIT 1", (tid,)
                ).fetchone()
                machine_evidence = json.loads(row["machine_evidence_json"]) if row else inspect_workspace(prep.working_dir)
            proof_note = _inspect_proof_ledgers(prep.working_dir)
            record_attempt_start(
                self.store, attempt_id=attempt_id, run_id=run_id, tid=tid,
                prompt_revision=task["revision"], role="review", agent=verifier_name,
                quota_group=verifier_cfg["quota_group"], start_commit=prep.start_commit,
                branch=prep.branch, worktree_path=str(prep.working_dir),
                billing_mode=verifier_cfg["_preflight"].billing_mode, log_path=log_rel.as_posix(),
            )
            prompt_text = build_verification_prompt(
                task=resume_ctx["task"], prompt_body=resume_ctx["prompt"]["body"],
                handoff=handoff, machine_evidence=machine_evidence, proof_note=proof_note,
            )

        req = AgentRunRequest(
            attempt_id=attempt_id, task_id=tid, prompt=prompt_text, cwd=prep.working_dir,
            role="review", model=verifier_cfg.get("model"),
            timeout_seconds=self.policy.attempt_timeout_seconds, log_path=log_abs, policy=self.policy,
        )
        result = adapter.execute(req, cancel_event=self.cancel_event)

        with self._db_write_lock:
            try:
                if result.outcome != ExecutionOutcome.SUCCESS:
                    if result.outcome == ExecutionOutcome.USAGE_LIMIT:
                        mark_quota_unavailable(
                            self.store, verifier_cfg["quota_group"], result.error_message or "Usage limit",
                            unavailable_until=result.reset_at, error_class="usage_limit",
                            backoff_base=self.policy.backoff_base_seconds,
                            backoff_max=self.policy.backoff_max_seconds,
                            now_dt=self.clock(),
                        )
                    record_attempt_finish(
                        self.store, attempt_id=attempt_id, status="failed", outcome=result.outcome.value,
                        exit_code=result.exit_code, duration_seconds=result.duration_seconds,
                        session_id=result.session_id, error_summary=result.error_message,
                    )
                    return {"task": tid, "outcome": f"review_{result.outcome.value}", "agent": verifier_name}

                mark_quota_available(self.store, verifier_cfg["quota_group"], now_dt=self.clock())
                decision, note = parse_review_verdict(result.final_output)
                self.store.review(tid, verifier_name, decision, note, handoff["id"])
                record_attempt_finish(
                    self.store, attempt_id=attempt_id, status="succeeded", outcome=f"review_{decision}",
                    exit_code=result.exit_code, duration_seconds=result.duration_seconds,
                    session_id=result.session_id, end_commit=prep.start_commit, review_handoff_id=handoff["id"],
                )

                if decision == "pass":
                    if prep.isolated and prep.branch and prep.base_branch:
                        integrate_task_branch(
                            self.store.root, prep.branch, prep.base_branch,
                            policy=self.policy.integration_policy,
                        )
                    return {"task": tid, "outcome": "verified_pass", "agent": verifier_name}

                if decision == "fail":
                    cycle = increment_review_cycle(self.store, tid)
                    max_cycles = min(int(task_cfg.get("max_review_cycles", 2)), self.policy.max_review_cycles)
                    if cycle <= max_cycles:
                        rework_prompt = (
                            f"{resume_ctx['prompt']['body']}\n\n"
                            f"[Rework cycle {cycle}/{max_cycles} triggered by independent verifier {verifier_name}]:\n{note}"
                        )
                        new_rev = self.store.prompt(tid, rework_prompt, f"scheduler-rework:{verifier_name}")
                        return {"task": tid, "outcome": "rework_queued", "agent": verifier_name, "new_revision": new_rev}
                    configure_task(
                        self.store, tid, needs_human_decision=True,
                        human_decision_reason=f"Review failed and rework limit ({max_cycles}) exhausted: {note}",
                    )
                    return {"task": tid, "outcome": "human_decision_needed", "agent": verifier_name}

                # Inconclusive review -> flag for human researcher decision.
                configure_task(
                    self.store, tid, needs_human_decision=True,
                    human_decision_reason=f"Independent review was inconclusive ({verifier_name}): {note}",
                )
                return {"task": tid, "outcome": "review_inconclusive", "agent": verifier_name}
            finally:
                release_lease(self.store, tid, attempt_id)

    def run(
        self,
        *,
        max_hours: float | None = None,
        until: datetime | None = None,
        max_cycles: int | None = None,
    ) -> dict[str, Any]:
        """Execute eligible autonomous work deterministically within time and budget bounds."""
        start_dt = self.clock()
        deadlines: list[datetime] = []
        if max_hours is not None:
            deadlines.append(start_dt + timedelta(hours=max_hours))
        if until is not None:
            deadlines.append(until.astimezone(timezone.utc))
        deadline_dt = min(deadlines) if deadlines else None
        deadline_iso = iso_utc(deadline_dt) if deadline_dt else None

        with scheduler_lock(self.store):
            seed_default_agents(self.store)
            recover_stale_state(
                self.store,
                now_dt=start_dt,
                workspace_inspector=lambda wt, tid: inspect_workspace(Path(wt) if wt else self.store.root),
            )
            set_run_control(self.store, "running", "Started autonomous run")
            run_id = create_execution_run(self.store, self.policy, deadline_iso)

            old_sigint = old_sigterm = None
            if self.install_signals and threading.current_thread() is threading.main_thread():
                def _handle_signal(signum: int, _frame: Any) -> None:
                    self.cancel_event.set()
                    try:
                        set_run_control(self.store, "stop_requested", f"Signal {signum}")
                    except Exception:
                        pass

                old_sigint = signal.getsignal(signal.SIGINT)
                old_sigterm = signal.getsignal(signal.SIGTERM)
                signal.signal(signal.SIGINT, _handle_signal)
                signal.signal(signal.SIGTERM, _handle_signal)

            exit_status = "completed"
            stop_reason = "no_remaining_actionable_work"
            wait_cycles = 0
            cycle = 0

            try:
                while True:
                    cycle += 1
                    if max_cycles is not None and cycle > max_cycles:
                        stop_reason = "max_cycles_reached"
                        break
                    cur_dt = self.clock()
                    if deadline_dt is not None and cur_dt >= deadline_dt:
                        exit_status = "window_expired"
                        stop_reason = "execution_window_elapsed"
                        break

                    ctrl = get_run_control(self.store)
                    if ctrl["state"] == "stop_requested" or self.cancel_event.is_set():
                        exit_status = "stopped"
                        stop_reason = ctrl.get("reason") or "stop_requested"
                        break
                    if ctrl["state"] == "paused":
                        wait_cycles += 1
                        if wait_cycles > self.policy.max_wait_cycles:
                            exit_status = "paused"
                            stop_reason = "paused_timeout"
                            break
                        self.sleep_fn(1.0)
                        continue

                    eligible, blocked_agents = self._refresh_agent_pool(now_dt=cur_dt)
                    queue = self._collect_work_queue(cur_dt)

                    if not queue["ready_implement"] and not queue["ready_review"]:
                        stop_reason = "no_ready_tasks"
                        break

                    # Build up to max_concurrency independent jobs for this wave.
                    jobs: list[tuple[str, dict[str, Any], dict[str, Any], dict[str, Any]]] = []
                    busy_tasks: set[str] = set()

                    for _prio, tid, t, cfg in queue["ready_review"]:
                        if len(jobs) >= self.policy.max_concurrency:
                            break
                        verifier = self._select_agent_for_review(tid, t["revision"], eligible)
                        if verifier is not None and tid not in busy_tasks:
                            jobs.append(("review", t, cfg, verifier))
                            busy_tasks.add(tid)

                    with self.store.transaction() as db:
                        last_failed_rows = {
                            (r["task"], r["prompt_revision"]): r["agent"]
                            for r in db.execute(
                                "SELECT task, prompt_revision, agent FROM execution_attempts "
                                "WHERE role='implement' AND status != 'succeeded' ORDER BY rowid ASC"
                            ).fetchall()
                        }

                    for _prio, tid, t, cfg in queue["ready_implement"]:
                        if len(jobs) >= self.policy.max_concurrency:
                            break
                        if self.policy.workspace_isolation == "shared" and jobs:
                            # Never run multiple file-modifying jobs concurrently on an unisolated shared directory.
                            break
                        ag = self._select_agent_for_implement(cfg, eligible, last_failed_agent=last_failed_rows.get((tid, t["revision"])))
                        if ag is not None and tid not in busy_tasks:
                            jobs.append(("implement", t, cfg, ag))
                            busy_tasks.add(tid)

                    if not jobs:
                        # Wait only if at least one cooled-down agent can legally execute or review pending work.
                        cooldown_times = self._cooldown_wait_candidates(queue, blocked_agents, cur_dt)
                        if cooldown_times and wait_cycles < self.policy.max_wait_cycles:
                            wait_cycles += 1
                            cont_loop, wait_exit, wait_reason = self._wait_for_capacity(
                                min(cooldown_times), cur_dt, deadline_dt
                            )
                            if cont_loop:
                                continue
                            exit_status = wait_exit or "waiting_capacity"
                            stop_reason = wait_reason or "all_agents_unavailable"
                            break
                        exit_status = "waiting_capacity" if not eligible else "blocked"
                        stop_reason = "all_agents_unavailable" if not eligible else "no_eligible_agent_for_pending_work"
                        break

                    wait_cycles = 0
                    if self.policy.workspace_isolation == "shared" and not inspect_workspace(self.store.root)["is_git"]:
                        with workspace_lock(self.store.root):
                            for kind, t, cfg, ag in jobs:
                                if kind == "implement":
                                    self._run_implement_attempt(run_id, t, cfg, ag, shared_dir_lock_active=True)
                                else:
                                    self._run_review_attempt(run_id, t, cfg, ag)
                    elif len(jobs) == 1:
                        kind, t, cfg, ag = jobs[0]
                        if kind == "implement":
                            self._run_implement_attempt(run_id, t, cfg, ag)
                        else:
                            self._run_review_attempt(run_id, t, cfg, ag)
                    else:
                        with ThreadPoolExecutor(max_workers=min(len(jobs), self.policy.max_concurrency)) as pool:
                            futures: set[Future[dict[str, Any]]] = set()
                            for kind, t, cfg, ag in jobs:
                                fn = self._run_implement_attempt if kind == "implement" else self._run_review_attempt
                                futures.add(pool.submit(fn, run_id, t, cfg, ag))
                            while futures:
                                done, futures = wait(futures, timeout=1.0, return_when=FIRST_COMPLETED)
                                for fut in done:
                                    fut.result()

                report = overnight_report(self.store, run_id=run_id, now_dt=self.clock())
                finish_execution_run(
                    self.store, run_id, exit_status,
                    {"stop_reason": stop_reason, "tasks_attempted": report["tasks_attempted"]},
                )
                return {**report, "run_status": exit_status, "stop_reason": stop_reason}
            finally:
                if old_sigint is not None:
                    signal.signal(signal.SIGINT, old_sigint)
                if old_sigterm is not None:
                    signal.signal(signal.SIGTERM, old_sigterm)
