"""Publish durable item budgets from canonical approval and native accounting.

Admitted requests can finish while the next launch waits for complete usage.
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import logging
import os
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from .item_usage import ItemUsageCollector
from .item_budget import evaluate
from .operational_usage import OperationalUsageCollector
from .spending_checkpoint import _number, _save
from .usage import (
    ITEM_BUDGET_LEDGER, USAGE_REGISTRATION_LIMIT, USAGE_SOURCE_REGISTRY, AppServerUsageCollector,
    _stamp, _usage_json, standalone_source_paths,
)
from .work_item_provider import configured_provider

logger = logging.getLogger(__name__)


def read_receipts(directory, repository, state):
    result = []
    for path in sorted(directory.glob("*.json")):
        if path.is_symlink() or path.stat().st_size > 65536:
            raise ValueError("Unsafe admission receipt")
        row = json.loads(path.read_text())
        identity = row.get("invocation_id") if isinstance(row, dict) else None
        if (
            not isinstance(identity, str)
            or len(identity) != 32
            or any(c not in "0123456789abcdef" for c in identity)
            or path.stem != identity
            or type(row.get("version")) is not int
            or row["version"] not in (1, 2)
            or (row["version"] == 2 and not (isinstance(row.get("approval_id"), str)
                                             and row["approval_id"]))
            or row.get("repository") != repository
            or any(
                not isinstance(row.get(k), str) or not row[k]
                for k in ("item_id", "window_id")
            )
            or row.get("folder") != str(state / identity)
            or not _number(row.get("admitted_at"))
            or not _number(row.get("bootstrap_deadline"))
            or not 0 < row["bootstrap_deadline"] - row["admitted_at"] <= 25
        ):
            raise ValueError("Invalid retained admission")
        result.append(row)
    return result


class WindowUsage(AppServerUsageCollector):
    """Scope the normal parser to exact, pre-launch admission receipts."""

    def __init__(self, repository, cache, codex_home=None):
        super().__init__(repository)
        self.receipts = []
        self.items = ItemUsageCollector(
            codex_home, repository=repository, directory=cache
        )
        self.operational = OperationalUsageCollector(repository, cache)

    def _deployments(self):
        # The validated admission manifest replaces project-wide discovery.
        return [(self.root, {})], []

    def _standalone_states(self, attempted):
        # Project-wide registrations belong to reports. Only validated
        # admission receipts may supply logs to this window.
        return [], {}, []

    def _logs(self, deployment):
        logs = []
        for receipt in self.receipts:
            folder = Path(receipt["folder"])
            if (
                not self._safe(folder)
                or self._request(folder).get("item", {}).get("id") != receipt["item_id"]
            ):
                raise ValueError("Admission and saved request disagree")
            log = folder / "output.log"
            if log.exists():
                if not self._safe(log):
                    raise ValueError("Unsafe admitted usage log")
                logs.append((log, folder))
        return logs

    def measure(self, item, receipts, now):
        with self.lock:
            self.receipts = receipts
            app, _ = self._collect()
        # These are open accounting families, not a UI assertion that a process
        # is live. Descendants remain attributable after their root turn ends.
        families = [
            {"id": r["invocation_id"], "item": item, "started_at": r["admitted_at"]}
            for r in receipts
        ]
        runtime = {"agents": families, "heartbeat": now}
        row = self.items.collect([{"item_id": item}], app, app, runtime,
                                 self.operational.item_records())[0]
        executions = self.items.execution.collect(runtime, app, include_turns=True)
        row["executions"] = executions
        complete = {
            r["execution_id"]
            for r in executions
            if r["cost_status"] == "estimated" and not r["gaps"]
        }
        pending = [
            r["bootstrap_deadline"]
            for r in receipts
            if r["invocation_id"] not in complete
        ]
        # A later child must never extend an existing admission's deadline.
        # After initial bootstrap, incomplete descendant accounting holds work.
        source_complete = bool(app["sources"]) and all(
            s["result"] == "success" for s in app["sources"]
        )
        return row, complete, min(pending, default=0), source_complete, self.items.turn_records()


def turn_coverage(executions, previous, now):
    """Preserve priced turns and bound only new native child startup delays."""
    old = previous.get("priced_turns", {})
    priced, pending, eligible = {}, {}, set()
    ever_covered = set(previous.get("ever_covered", previous.get("covered", [])))
    for execution in executions:
        invocation = execution["execution_id"]
        unpriced = []
        for turn in execution.get("turns", []):
            key = json.dumps([invocation, turn["thread_id"], turn["turn_id"]])
            if (
                turn["complete"]
                and turn["cost_complete"]
                and not turn["gaps"]
                and turn["samples"] > 0
                and _number(turn["cost_usd"])
            ):
                priced[key] = {"samples": turn["samples"], "cost_usd": turn["cost_usd"]}
            else:
                unpriced.append((key, turn))
        known_threads = {
            json.loads(key)[1] for key in old if json.loads(key)[0] == invocation
        }
        if (
            invocation in ever_covered
            and known_threads
            and unpriced
            and execution["gaps"] == ["incomplete_thread_telemetry"]
            and all(
                not turn["root"]
                and turn["thread_id"] not in known_threads
                and turn["samples"] == 0
                and turn["complete"]
                and not turn["gaps"]
                and turn["completed_unix"] is None
                and _number(turn["started_unix"])
                and turn["started_unix"] <= now
                for _, turn in unpriced
            )
        ):
            eligible.add(invocation)
            pending.update({key: turn["started_unix"] + 25 for key, turn in unpriced})
    retained = dict(old)
    for key, value in old.items():
        current = priced.get(key)
        if (
            current is None
            or current["samples"] < value["samples"]
            or current["cost_usd"] < value["cost_usd"]
        ):
            return (
                retained,
                previous.get("pending_children"),
                set(),
                0,
                "lost_priced_turn",
            )
    retained.update(priced)
    prior = previous.get("pending_children")
    if prior and not set(prior["turns"]) <= priced.keys() | pending.keys():
        return retained, prior, set(), 0, "missing_pending_child"
    if pending:
        deadline = min(pending.values())
        if prior:
            deadline = min(deadline, prior["deadline"])
        state = {"turns": sorted(pending), "deadline": deadline}
        if now >= deadline:
            return retained, state, set(), deadline, "child_startup_expired"
        return retained, state, eligible, deadline, None
    return retained, None, set(), 0, None


def decide(
    approval, row, covered, pending_until, source_complete, receipts, previous, now
):
    """Maintain a monotonic window total and a latched, explicitly reviewed hold."""
    limit = approval.get("limit_usd", 5)
    checkpoint = approval.get("checkpoint_usd", limit)
    if (
        not _number(limit)
        or not _number(checkpoint)
        or not 0 < checkpoint <= limit
        or not isinstance(approval.get("review_id"), str)
        or not approval["review_id"]
        or not isinstance(approval.get("approval_reference"), str)
        or not approval["approval_reference"]
        or not _number(approval.get("approved_at"))
        or approval["approved_at"] > now
        or not isinstance(approval.get("prior_history"), dict)
    ):
        raise ValueError("Invalid explicit spending approval")
    previous = previous or {"cost_usd": 0, "hold": None, "reviews": [], "covered": []}
    priced, child_state, continuation, child_deadline, turn_error = turn_coverage(
        row.get("executions", []), previous, now
    )
    incomplete = {r["invocation_id"] for r in receipts} - covered
    if continuation and incomplete <= continuation:
        pending_until = child_deadline
    if not _number(previous["cost_usd"]) or not isinstance(previous["reviews"], list):
        raise ValueError("Invalid saved spending total")
    review = approval["review_id"]
    current_review = previous.get("review_id")
    if review != current_review and review in previous["reviews"]:
        raise ValueError("An old review cannot release a later hold")
    terms = {
        k: approval.get(k)
        for k in ("limit_usd", "checkpoint_usd", "size", "approved_at", "prior_history")
    }
    if current_review == review and previous.get("terms") != terms:
        raise ValueError("Changing allowance terms requires review")
    cost = row.get("cost_usd")
    bootstrap = bool(receipts) and now < pending_until
    allowed_gaps = {
        "no_usage_events",
        "missing_execution_thread_binding",
        "incomplete_thread_telemetry",
        "missing_execution_start",
        "missing_execution_boundary",
        "native_root_not_indexed",
        "native_root_pending_log",
    }
    complete = row.get("cost_status") == "estimated" and not row.get("gaps")
    # Before the first admitted launch there can be zero *window* spend only
    # because this is an explicit new grant, not because history was absent.
    if not receipts:
        cost, complete = cost if _number(cost) else 0, True
    if cost is None and bootstrap and previous["cost_usd"] == 0:
        cost = 0
    reason = None
    admitted = {r["invocation_id"] for r in receipts}
    retained = set(previous.get("admitted", previous.get("covered", [])))
    previously_covered = set(previous.get("ever_covered", previous.get("covered", [])))
    if not retained <= admitted:
        reason = "missing_admission"
    elif turn_error:
        reason = turn_error
    elif not previously_covered <= covered | continuation:
        reason = "lost_invocation_coverage"
    elif not admitted <= covered and not bootstrap:
        reason = "incomplete_invocation_coverage"
    elif any(r["admitted_at"] < approval["approved_at"] for r in receipts):
        reason = "admission_predates_approval"
    elif not source_complete or (
        not complete and not (bootstrap and set(row.get("gaps", [])) <= allowed_gaps)
    ):
        reason = "incomplete_usage"
    elif not _number(cost) or cost < previous["cost_usd"]:
        reason = "missing_or_regressed_cost"
    total = max(previous["cost_usd"], cost if _number(cost) else 0)
    if total >= checkpoint:
        reason = "checkpoint_reached"
    if reason is None and review == current_review:
        reason = previous["hold"]
    reviews = list(previous["reviews"])
    if review not in reviews:
        reviews.append(review)
    return {
        "cost_usd": total,
        "hold": reason,
        "review_id": review,
        "reviews": reviews,
        "terms": terms,
        "covered": sorted(covered),
        "ever_covered": sorted(previously_covered | covered),
        "priced_turns": priced,
        "pending_children": child_state,
        "lease_deadline": pending_until,
        "admitted": sorted(retained | admitted),
        "prior_history": approval["prior_history"],
        "bootstrap_allowed": complete,
        "observed_at": now,
    }


def phase_forecast(settings, approval, canonical, receipts, saved, row, now):
    """Apply an approved remaining-work estimate only to a fully accounted phase."""
    plan = settings.get("automatic_forecast")
    if not plan or not approval or not receipts or saved.get("hold"):
        return None
    if plan.get("approval_id") != approval["approval_id"] or not canonical.get("item_budget", {}).get("economics"):
        return None
    if row.get("cost_status") != "estimated" or row.get("gaps"):
        return None
    roles = []
    for receipt in sorted(receipts, key=lambda r: r["admitted_at"]):
        folder = Path(receipt["folder"])
        role = json.loads((folder / "request.json").read_text())["role"]
        result = folder / "result.json"
        if not result.is_file() or result.is_symlink():
            return None
        if result.stat().st_size > 1_048_576:
            return None
        outcome = json.loads(result.read_text())
        if (not isinstance(outcome, dict) or outcome.get("status") != "success"
                or type(outcome.get("transient", False)) is not bool
                or not isinstance(outcome.get("detail", ""), str)):
            return None
        if role == "development":
            exit_file = folder / "worker-exit"
            if not exit_file.is_file() or exit_file.is_symlink() or exit_file.read_text().strip() != "0":
                return None
        elif role == "merge":
            journal = folder.parent / "activities.jsonl"
            if not journal.is_file() or journal.is_symlink():
                return None
            with journal.open() as stream:
                if not any(event.get("event") == "agent_exited" and event.get("exit_code") == 0
                           and event.get("role") == role and event.get("item") == receipt["item_id"]
                           and event.get("invocation") == receipt["invocation_id"]
                           for event in map(json.loads, stream)):
                    return None
        roles.append(role)
    # A correction, retry, or unexpected operation requires a fresh assessment.
    if roles == ["development"]:
        phase, estimate = "integration", plan["integration_usd"]
        if not _number(estimate) or not 0 < estimate <= approval["cap_usd"]:
            raise ValueError("Invalid remaining integration estimate")
    elif roles == ["development", "merge"] and canonical.get("stored_state") == "Awaiting acceptance":
        phase, estimate = "handoff", 0
    else:
        return None
    observation = {"phase": phase, "estimated_cost_to_finish_usd": estimate,
                   "spent_usd": row["cost_usd"], "approval_id": approval["approval_id"],
                   "receipts": sorted(r["invocation_id"] for r in receipts)}
    prior = saved.get("phase_forecast") or {}
    if all(prior.get(k) == v for k, v in observation.items()):
        # A later explicit handoff review can supersede a forecast made
        # before the last measured turn. Polling alone cannot rearm a hold.
        economics = canonical["item_budget"]["economics"]
        reviewed = _stamp(economics.get("forecast_at"))
        previous = _stamp(prior.get("forecast_at"))
        held_since = saved.get("economic_review_since")
        if not (phase == "handoff" and economics.get("phase") == phase
                and economics.get("estimated_cost_to_finish_usd") == 0
                and reviewed and previous and previous < reviewed
                and held_since is not None and held_since < reviewed.timestamp() <= now):
            return prior
    return {**observation, "forecast_at": datetime.fromtimestamp(now, timezone.utc).isoformat()}


class SpendingMonitor:
    def __init__(self, policy_path, gate_path, state, codex_home=None):
        self.policy_path, self.gate_path = Path(policy_path), Path(gate_path)
        self.state_path = Path(state).absolute()
        self.state = self.state_path.resolve()
        self.directory = self.gate_path.parent
        self.admissions = self.directory / "spending-admissions"
        self.admissions.mkdir(parents=True, exist_ok=True)
        self.ledger_path = self.directory / ITEM_BUDGET_LEDGER
        self.history_path = self.directory / "spending-ledger.json"
        self.failure_path = self.directory / "spending-failure.json"
        self.collectors = {}
        self.home = codex_home

    def _usage_source(self, policy, project):
        config_path = policy["harness_config"]
        if not isinstance(config_path, str) or Path(config_path).suffix != ".json":
            raise ValueError("Set harness_config to an absolute local JSON file.")
        config = _usage_json(Path(config_path))
        ledger = self.ledger_path.absolute()
        standalone_source_paths(project, self.state_path, ledger)
        if config.get("project") != str(project) or config.get("state") != str(self.state):
            raise ValueError("harness_config must identify this project and the monitor's exact --state directory.")
        return {"version": 1, "repository": str(project), "state": str(self.state),
                "item_budget_ledger": str(ledger)}

    def _publish_usage_source(self, project, source):
        directory = project / ".agent-ops" / USAGE_SOURCE_REGISTRY
        if directory.resolve() != directory:
            raise ValueError("Restore the usage source registry as a local directory without symlinks.")
        directory.mkdir(exist_ok=True)
        identity = hashlib.sha256(json.dumps([source["state"], source["item_budget_ledger"]]).encode()).hexdigest()
        path = directory / f"{identity}.json"
        try:
            if _usage_json(path, USAGE_REGISTRATION_LIMIT) == source:
                return
        except (OSError, RuntimeError, ValueError):
            pass  # Replace an absent or invalid registration with the validated binding.
        with tempfile.NamedTemporaryFile(mode="w", dir=directory, delete=False) as stream:
            temporary = Path(stream.name)
            try:
                json.dump(source, stream)
                stream.flush()
                os.fsync(stream.fileno())
                os.replace(temporary, path)
            finally:
                temporary.unlink(missing_ok=True)

    def tick(self):
        started = time.time()
        policy = json.loads(self.policy_path.read_text())
        repository = str(Path(policy["repository"]).resolve())
        if policy.get("version") != 2 or not isinstance(policy.get("items"), dict):
            raise ValueError("Invalid spending policy")
        project = Path(repository)
        usage_source = self._usage_source(policy, project) if "harness_config" in policy else None
        inventory = configured_provider(Path(repository)).inventory()
        if inventory.get("errors"):
            raise ValueError("Canonical work-item approval source is unavailable")
        item_records = {row["item_id"]: row for row in inventory["items"]}
        with (self.admissions / "writer.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            receipts = read_receipts(self.admissions, repository, self.state)
        source = self.ledger_path if self.ledger_path.exists() else self.history_path
        if source.exists():
            ledger = json.loads(source.read_text())
            if (not isinstance(ledger, dict) or ledger.get("repository") != repository
                    or not isinstance(ledger.get("windows"), dict)):
                raise ValueError("Invalid spending checkpoint identity")
            if source == self.history_path:
                identities = ledger.get("items")
                if identities is None:
                    # The original writer keyed windows by item and window, with
                    # the same identity fields in each row and no active index.
                    windows = {}
                    items = {}
                    for key, row in ledger["windows"].items():
                        item = row.get("item_id") if isinstance(row, dict) else None
                        if not isinstance(item, str) or not item:
                            raise ValueError("Historical spending checkpoint has no item identity")
                        window = row.get("window_id")
                        expected = hashlib.sha256(json.dumps([item, window]).encode()).hexdigest()
                        previous_key = items.get(item)
                        if previous_key is not None:
                            windows[previous_key]["legacy_reconciliation_required"] = True
                            continue
                        items[item] = key
                        windows[key] = {
                            **row,
                            "legacy_reconciliation_required": not (
                                isinstance(window, str) and bool(window) and key == expected
                            ),
                            "retained_receipts": sorted(set(row.get("admitted", []))
                                                        | set(row.get("covered", []))
                                                        | set(row.get("ever_covered", []))),
                        }
                    ledger["windows"] = windows
                else:
                    if not isinstance(identities, dict) or not set(identities.values()) <= ledger["windows"].keys():
                        raise ValueError("Historical spending checkpoint needs explicit reconciliation")
                    ledger["windows"] = {key: ledger["windows"][key] for key in identities.values()}
        else:
            ledger = {"repository": repository, "windows": {}, "error": None}
        prior_by_item = {row["item_id"]: (key, row) for key, row in ledger["windows"].items()}
        before = {**ledger, "windows": ledger["windows"].copy()}
        active = {}
        analytics = Path(policy.get("analytics_dir", self.directory)).resolve()
        for item, settings in policy["items"].items():
            if not isinstance(settings, dict):
                raise ValueError("Invalid spending policy item")
            window = settings.get("window_id")
            if (
                not isinstance(window, str)
                or not window
                or not isinstance(item, str)
                or not item
            ):
                raise ValueError("Invalid window identity")
            canonical = item_records.get(item, {})
            item_budget = canonical.get("item_budget", {})
            approved = item_budget.get("approval") if item_budget.get("status") == "approved" else None
            approval_id = approved.get("approval_id") if approved else "unapproved"
            identity = hashlib.sha256(json.dumps([item, approval_id, window]).encode()).hexdigest()
            history = [r for r in receipts if r["item_id"] == item]
            local = [r for r in history if r["version"] == 2
                     and r["window_id"] == window and r["approval_id"] == approval_id]
            receipt_ids = {r["invocation_id"] for r in history}
            old_identity, prior_active = prior_by_item.get(item, (None, {}))
            retained_ids = set(prior_active.get("retained_receipts", prior_active.get("covered_receipts", [])))
            retained_ids.update(receipt_ids)
            if identity not in self.collectors:
                self.collectors[identity] = WindowUsage(
                    Path(repository),
                    analytics,
                    self.home,
                )
            collector = self.collectors[identity]
            try:
                row, covered, _, healthy, turns = collector.measure(item, history, started)
            except ValueError as error:
                logger.warning("Unable to measure spending for %s: %s", item, error)
                row, covered, healthy, turns = {"cost_status": "partial"}, set(), False, []
            current_ids = {r["invocation_id"] for r in local}
            saved = ledger["windows"].get(identity, {})
            if old_identity and old_identity != identity:
                # Carry lifetime protection forward while binding local receipt coverage to the new grant.
                saved = {**prior_active, "admitted": [], "covered": [], "ever_covered": [],
                         "pending_children": None}
                del ledger["windows"][old_identity]
            previous = saved if "cost_usd" in saved and "reviews" in saved else None
            unfinished = retained_ids - covered
            # In-flight work gets no additional launch. Missing historical
            # evidence and finished but unpriced work need explicit review.
            accounting_pending = bool(previous and healthy and unfinished
                and unfinished <= current_ids - set(saved.get("covered", []))
                and all(not (Path(r["folder"]) / "worker-exit").exists()
                        and not (Path(r["folder"]) / "result.json").exists()
                        and not (Path(r["folder"]) / "backend-not-started").exists()
                        for r in local if r["invocation_id"] in unfinished))
            # A newly linked review may lack its first usage sample. Block admission
            # without latching an operator intervention while the parent is running.
            plan = settings.get("automatic_forecast")
            automatic = bool(plan and approved and plan.get("approval_id") == approval_id)
            if automatic and healthy and unfinished and unfinished <= current_ids:
                in_flight = all(not any((Path(r["folder"]) / name).exists()
                                       for name in ("worker-exit", "result.json", "backend-not-started"))
                                for r in local if r["invocation_id"] in unfinished)
                if in_flight and previous and not saved.get("hold"):
                    accounting_pending = True
            if unfinished or not healthy:
                row = {**row, "cost_status": "partial", "history_coverage": "partial"}
            phase = None
            observed_at = started
            if automatic and not unfinished and healthy and receipt_ids == retained_ids == current_ids:
                # A scan can observe a turn that finished after the scan began.
                # Timestamp its forecast after measurement. Keep the original
                # scan start for gate freshness and admission deadlines.
                observed_at = round(time.time(), 6)
                phase = phase_forecast(settings, approved, canonical, local, saved, row, observed_at)
            assessment = canonical
            if phase:
                assessment = {**canonical, "item_budget": {**item_budget, "economics": phase}}
            economic = evaluate(assessment, row, turns) if canonical else {
                "admission_allowed": False, "reason": "missing_canonical_work_item",
            }
            review_since = saved.get("economic_review_since")
            approval_at = None
            if approved:
                approved_date = datetime.fromisoformat(approved["approved_at"].replace("Z", "+00:00"))
                if approved_date.tzinfo is None:
                    approved_date = approved_date.replace(tzinfo=timezone.utc)
                approval_at = approved_date.timestamp()
                previous_terms = (previous or {}).get("terms") or {}
                if (previous_terms and approved["approval_id"] != previous.get("review_id")
                        and approval_at <= previous_terms["approved_at"] and economic["admission_allowed"]):
                    economic = {**economic, "admission_allowed": False,
                                "reason": "approval_must_postdate_current_review"}
            forecast = item_budget.get("economics")
            forecast_at = datetime.fromisoformat(forecast["forecast_at"].replace("Z", "+00:00")).timestamp() if forecast else None
            if retained_ids - receipt_ids:
                economic = {**economic, "admission_allowed": False, "reason": "missing_admission"}
            if saved.get("legacy_reconciliation_required"):
                economic = {**economic, "admission_allowed": False,
                            "reason": "ambiguous_historical_spending_checkpoint"}
            if "reforecast_required" in saved and previous is None and local:
                economic = {**economic, "admission_allowed": False,
                            "reason": "lost_accounting_checkpoint"}
            if accounting_pending and economic["reason"] == "unknown_lifetime_telemetry":
                economic = {**economic, "reason": "unaccounted_admission"}
            if (automatic and not phase and economic.get("reforecast_triggers") == ["spend_threshold"]
                    and local and any(not (Path(r["folder"]) / "worker-exit").exists()
                                      and (not (Path(r["folder"]) / "result.json").exists()
                                           or started - (Path(r["folder"]) / "result.json").stat().st_mtime < 30)
                                      for r in local)
                    and economic["reason"] == "spend_threshold"):
                economic = {**economic, "reason": "unaccounted_admission"}
            if not economic["admission_allowed"] and economic["reason"] != "unaccounted_admission":
                review_since = review_since if review_since is not None else started
            if economic["admission_allowed"] and review_since is not None:
                if forecast_at is not None and forecast_at > review_since:
                    review_since = None
                else:
                    economic = {**economic, "admission_allowed": False, "reason": "explicit_budget_review_required"}
            context = {"item_id": item, "window_id": window, "approval_id": approval_id,
                       "canonical_path": canonical.get("path"), "canonical_revision": canonical.get("revision"),
                       "covered_receipts": sorted(covered), "retained_receipts": sorted(retained_ids),
                       "budget": economic,
                       "observed_at": observed_at, "economic_review_since": review_since}
            if saved.get("phase_history"):
                context["phase_history"] = saved["phase_history"]
            if phase:
                context["phase_forecast"] = phase
                prior_phases = saved.get("phase_history", [])
                context["phase_history"] = (prior_phases if prior_phases[-1:] == [phase]
                                            else [*prior_phases, phase])
            active[item] = identity
            if item_budget.get("terminal_exempt") or not economic["admission_allowed"]:
                result = {**saved, **context}
                result["observed_at"] = saved.get("observed_at", started)
                if result != saved:
                    result["observed_at"] = observed_at
                ledger["windows"][identity] = result
                continue
            approval = {"limit_usd": approved["cap_usd"], "checkpoint_usd": approved["cap_usd"],
                "review_id": approved["approval_id"], "approved_at": approval_at,
                "approval_reference": approved["approval_reference"],
                "prior_history": {"scope_revision": approved["scope_revision"]}}
            result = decide(
                approval,
                row,
                covered & current_ids,
                0,
                healthy,
                local,
                previous,
                started,
            )
            result = {**result, **context, "reviews": [result["review_id"]],
                      "observed_at": saved.get("observed_at", started)}
            if result != saved:
                result["observed_at"] = observed_at
            ledger["windows"][identity] = result
        ledger["items"] = active
        with (self.admissions / "writer.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if read_receipts(self.admissions, repository, self.state) != receipts:
                return  # A newer receipt must be measured before another launch.
            if ledger != before or not self.ledger_path.exists():
                _save(self.ledger_path, ledger)
                os.utime(self.ledger_path, (started, started))
            elif (started - self.ledger_path.stat().st_mtime >= 30
                  and any(ledger["windows"][key]["budget"].get("admission_allowed") is True
                          and ledger["windows"][key].get("hold") is None for key in active.values())):
                os.utime(self.ledger_path, (started, started))
            if usage_source:
                self._publish_usage_source(project, usage_source)
        return ledger

    def fail(self, error):
        # Never clear a failure merely because the next poll succeeds. Repair
        # requires the operator to reconcile this durable diagnostic explicitly.
        with (self.admissions / "writer.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if not self.failure_path.exists():
                _save(self.failure_path, {"error": str(error), "observed_at": time.time()})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--policy", required=True)
    parser.add_argument("--gate", required=True, help="Legacy path used to locate the budget directory; no lease is published")
    parser.add_argument("--state", required=True)
    args = parser.parse_args()
    monitor = SpendingMonitor(args.policy, args.gate, args.state)
    with (monitor.directory / "spending-monitor.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        while True:
            try:
                monitor.tick()
            except Exception as error:
                monitor.fail(error)
                logger.exception("Spending publication failed; new launches held")
            time.sleep(1)


if __name__ == "__main__":
    main()
