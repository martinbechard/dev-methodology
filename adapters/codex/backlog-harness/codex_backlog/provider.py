# Copyright (c) 2026 Martin.Bechard@DevConsult.ca
# AI attribution: Modified with AI assistance.
# Responsibility: Projects authoritative file work items and their dependency state.
# Governing design: design/work-item-provider-and-completion-contracts.md

"""Observe authoritative file work items without maintaining a second queue.

Lifecycle mutations remain with the configured file-provider owner. Observation
never queries claims, which is essential while this repository is in recovery.
"""

from .notifications import report_failure, resolve_failure
from datetime import date, datetime, timezone
from functools import lru_cache
import os
import hashlib
import json
import re
import subprocess
from collections import Counter
from pathlib import Path

import yaml

from .delivery_acceptance import (
    acceptance_dependency_id,
    project_delivery_acceptance,
    validate_delivery_lifecycle,
)

ACTIVE = ("defect-backlog", "feature-backlog", "analysis-backlog", "investigation-backlog",
          "ready", "starting", "running", "waiting", "blocked", "user-action-required", "holding")
ARCHIVES = ("completed-backlog", "failed-backlog")
STATES = {"Ready", "Starting", "Running", "Waiting", "Stalled", "Blocked", "User Action Required", "Holding", "Awaiting Review", "Awaiting acceptance", "Completed", "Accepted", "Failed", "Abandoned", "Superseded"}
INTERVENTION_REQUIRED = {"Blocked", "Stalled", "Holding", "User Action Required", "Failed", "Abandoned", "Superseded"}
ITEM_ID = r"[a-z0-9]+(?:-[a-z0-9]+)*"
TERMINAL_STATES = {"Completed", "Accepted", "Failed", "Abandoned", "Superseded"}

def material_revision(text):
    # Activity timestamps, receipts and model commentary are not new dispatch authority.
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    scope = re.sub(r"^## Activity Update\s*\n```json\n[^\n]+\n```\s*", "", text, flags=re.M)
    return hashlib.sha256(scope.rstrip().encode()).hexdigest()


def handoff_revision(text):
    """Compare handoff instructions without treating header lifecycle bookkeeping as new work."""
    header, separator, body = text.replace("\r\n", "\n").replace("\r", "\n").partition("\n## ")
    header = re.sub(r"^(?:Status|Owner):[^\n]*\n?", "", header, flags=re.M)
    return material_revision(header + separator + body)


def revision(path: str, content: bytes) -> str:
    return hashlib.sha256(path.encode() + b"\0" + content).hexdigest()


def item_budget_scope_revision(text: str) -> str | None:
    """Bind approval to the work scope without lifecycle or evidence churn."""
    selected = []
    for expected in ("Requirements", "Acceptance Criteria"):
        matches = [body.strip() for title, body in _sections(text, retain_examples=True)
                   if title.casefold() == expected.casefold()]
        if len(matches) != 1 or not matches[0]:
            return None
        selected.append(f"## {expected}\n{matches[0]}")
    return hashlib.sha256("\n\n".join(selected).encode()).hexdigest()


def _fenced_json_section(text: str, title: str) -> tuple[dict | None, str | None]:
    matches = [body for heading, body in _sections(text, retain_examples=True)
               if heading.casefold() == title.casefold()]
    if not matches:
        return None, "missing"
    if len(matches) != 1:
        return None, "duplicate"
    fenced = re.fullmatch(r"\s*```json\s*\n(.*?)\n```\s*", matches[0], re.S)
    if not fenced:
        return None, "invalid_fence"
    try:
        value = json.loads(fenced[1])
    except json.JSONDecodeError:
        return None, "invalid_json"
    return (value, None) if isinstance(value, dict) else (None, "invalid_json")


def project_item_budget(text: str, state: str) -> dict:
    """Validate explicit item approval and optional current economic forecast."""
    terminal = state in TERMINAL_STATES
    scope_revision = item_budget_scope_revision(text)
    approval, error = _fenced_json_section(text, "Item Budget Approval")
    result = {"status": "terminal_exempt" if terminal else "missing",
              "terminal_exempt": terminal, "approval": None, "economics": None}
    if error != "missing":
        result["status"] = "invalid"
        result["reason"] = error
    if approval is not None:
        required = {"version", "approval_id", "requestor", "approval_reference",
                    "approved_at", "scope", "scope_revision", "cap_usd"}
        stamp = None
        try:
            stamp = datetime.fromisoformat(str(approval.get("approved_at", "")).replace("Z", "+00:00"))
        except ValueError:
            pass
        date_valid = stamp is not None and (stamp.tzinfo is not None or re.fullmatch(r"\d{4}-\d{2}-\d{2}", approval.get("approved_at", "")))
        valid = (
            set(approval) == required
            and approval.get("version") == 1
            and all(isinstance(approval.get(key), str) and approval[key].strip()
                    for key in required - {"version", "cap_usd"})
            and date_valid
            and type(approval.get("cap_usd")) in (int, float)
            and 0 < approval["cap_usd"] < float("inf")
            and scope_revision is not None
            and approval.get("scope_revision") == scope_revision
        )
        if valid:
            result.update(status="approved", approval=approval)
        else:
            result.update(status="invalid", reason="invalid_or_stale_approval")
    economics, economic_error = _fenced_json_section(text, "Item Budget Economic Summary")
    if economics is not None:
        required = {"version", "approval_id", "phase", "forecast_at",
                    "estimated_cost_to_finish_usd", "trigger", "rationale"}
        try:
            forecast_at = datetime.fromisoformat(str(economics.get("forecast_at", "")).replace("Z", "+00:00"))
        except ValueError:
            forecast_at = None
        valid = (
            set(economics) == required
            and economics.get("version") == 1
            and all(isinstance(economics.get(key), str) and economics[key].strip()
                    for key in required - {"version", "estimated_cost_to_finish_usd"})
            and forecast_at is not None and forecast_at.tzinfo is not None
            and type(economics.get("estimated_cost_to_finish_usd")) in (int, float)
            and 0 <= economics["estimated_cost_to_finish_usd"] < float("inf")
            and result.get("approval") is not None
            and economics.get("approval_id") == result["approval"]["approval_id"]
        )
        if valid:
            result["economics"] = economics
        else:
            result["economic_status"] = "invalid"
    elif economic_error not in (None, "missing"):
        result["economic_status"] = "invalid"
    return result


FOLLOWUP_TITLES = ("Follow-up publication", "Follow-up ownership handoff")


def _sections(text: str, *, retain_examples=False) -> list[tuple[str, str]]:
    """Read actual second-level sections, excluding fenced examples and quotes."""
    sections, title, body, fence = [], None, [], None
    for line in text.splitlines():
        marker = re.match(r"^\s{0,3}(`{3,}|~{3,})", line)
        if marker:
            if retain_examples and title is not None:
                body.append(line)
            token = marker[1]
            if fence is None:
                fence = token
            elif (token[0] == fence[0] and len(token) >= len(fence)
                  and not line[marker.end():].strip()):
                fence = None
            continue
        if fence is not None:
            if retain_examples and title is not None:
                body.append(line)
            continue
        heading = re.match(r"^## ([^#].*?)\s*$", line)
        if heading:
            if title is not None:
                sections.append((title, "\n".join(body)))
            title, body = heading[1], []
        elif title is not None:
            body.append(line)
    if title is not None:
        sections.append((title, "\n".join(body)))
    return sections


def completed_series_index(series: str) -> Path:
    parts = Path(series).parts
    groups = {"defect-backlog": "defects", "feature-backlog": "features",
              "analysis-backlog": "analyses", "investigation-backlog": "investigations"}
    if (len(parts) < 4 or parts[0] != "backlog" or parts[1] not in groups
            or ".." in parts or parts[-1] != "index.md"):
        raise ValueError("Unsupported active series index")
    return Path("backlog", "completed-backlog", groups[parts[1]], *parts[2:])


def numbered_member_targets(body: str) -> list[str]:
    return re.findall(r"^\d+\.\s+\[[^]]+\]\(([^)]+\.md)\)", body, re.M)


def series_members(text: str, expected: set[str]) -> list[str]:
    # Advisory headings are prose. Member backlinks identify the relevant list.
    matches = []
    for heading, body in _sections(text):
        targets = numbered_member_targets(body)
        ids = [Path(target).stem for target in targets]
        if heading == "Required Order" or expected.intersection(ids):
            if set(ids) != expected or len(ids) != len(expected):
                raise ValueError("Series index and member backlinks disagree")
            matches.append(targets)
    if len(matches) != 1:
        raise ValueError("Series index must contain one unambiguous member list")
    return matches[0]


def _section_fields(body: str) -> dict[str, str]:
    """Accept literal labeled paragraphs/bullets, never free-form inferred causes."""
    fields, current = {}, None
    for line in body.splitlines():
        match = re.match(r"^(?:- |\* )?(?:\*\*)?([A-Za-z][A-Za-z -]+):(?:\*\*)?\s*(.*?)\s*$", line)
        if match:
            current = match[1].lower()
            fields[current] = match[2]
        elif current and re.match(r"^ {2,}\S", line):
            fields[current] += " " + line.strip()
        else:
            current = None
    return fields


def _provider_context(text: str, state: str | None) -> tuple[dict | None, dict | None]:
    """Expose the item's own explicit blocker/question without reviving old blocks."""
    sections = _sections(text)
    blocker, selected_index = None, -1
    if state in {"Blocked", "Stalled", "Holding"}:
        for index, (title, body) in enumerate(sections):
            if not (title.lower().endswith("blocker") or title.lower() == "blocked evidence"):
                continue
            fields = _section_fields(body)
            reason = next((fields[key] for key in ("concrete blocker", "exact blocker", "known blocker", "blocker", "preventing cause") if fields.get(key)), None)
            if not reason:
                continue
            recovery = fields.get("recovery work item")
            recovery_match = re.fullmatch(r"`?([a-z0-9]+(?:-[a-z0-9]+)+)`?\.?", recovery or "")
            blocker = {"reason": reason,
                       "owner": fields.get("recovery owner") or fields.get("blocker owner"),
                       "recovery_item_id": recovery_match[1] if recovery_match else None,
                       "unblock_trigger": fields.get("unblock trigger") or fields.get("unblock condition") or fields.get("observable unblock trigger"),
                       "recorded_at": (fields.get("blocked at") or fields.get("recorded at") or "").removesuffix(".") or None,
                       "source_section": title}
            selected_index = index
        # Explicit resolution after this section supersedes it. Current lifecycle
        # alone does not prove that the old, named blocker remains the cause.
        if blocker and any(_section_fields(body).get("resolved blocker") for title, body in sections[selected_index + 1:]
                           if re.search(r"\b(?:Recovery|Resolution|Resolved)\b", title, re.I)):
            blocker = None
    user_action = None
    if state == "User Action Required":
        for title, body in sections:
            if title.lower() not in {"user action required", "current user action required"}:
                continue
            question = re.search(r"^### Question for (?:the )?User\s*\n(.*?)(?=^### |\Z)", body, re.M | re.S | re.I)
            if not question:
                continue
            content = question[1].strip()
            paragraphs = re.split(r"\n\s*\n|\n(?=- )", content, maxsplit=1)
            prompt = paragraphs[0].strip() if paragraphs else ""
            resolution = re.search(r"^### Resolution\s*\n(.*?)(?=^### |\Z)", body, re.M | re.S | re.I)
            user_action = {"question": " ".join(prompt.splitlines()),
                           "options": [line[2:].strip() for line in content.splitlines() if line.startswith("- ")],
                           "resolution": resolution[1].strip() if resolution else None,
                           "source_section": title} if prompt else None
            if user_action:
                affected = re.search(r"^### Affected items\s*\n(.*?)(?=^### |\Z)", body, re.M | re.S | re.I)
                guidance = re.search(r"^### How to answer\s*\n(.*?)(?=^### |\Z)", body, re.M | re.S | re.I)
                if affected:
                    user_action["affected_items"] = [line[2:].strip() for line in affected[1].splitlines()
                                                     if line.startswith("- ") and line[2:].strip()]
                if guidance:
                    user_action["answer_guidance"] = guidance[1].strip()
                elif len(paragraphs) > 1:
                    # Workers can put the reason directly between the question and its choices.
                    context = re.split(r"^- ", paragraphs[1], maxsplit=1, flags=re.M)[0].strip()
                    if context:
                        user_action["answer_guidance"] = context
    if state == "User Action Required":
        # These are explicit provider section contracts, not questions inferred
        # from examples, requirements, or earlier free-form narrative.
        pending = None
        for title, body in sections:
            labeled = _section_fields(body).get("question") if title.lower() == "user action required" else None
            if not (title.lower() in {"pending user question", "pending preparation question"} or title.lower().startswith("authorized user action required") or labeled):
                continue
            prompt = labeled or next((part.strip() for part in re.split(r"\n\s*\n", body)
                                      if "?" in part and not part.lstrip().startswith(("#", "```", "{"))), None)
            if not prompt or prompt.startswith(("{", "###")):
                continue
            fields = _section_fields(body)
            candidate = {"question": " ".join(prompt.splitlines()), "options": [],
                         "resolution": fields.get("resolution"), "source_section": title}
            if title.lower() in {"pending user question", "pending preparation question"}:
                pending = candidate
            else:
                user_action = candidate
        user_action = pending or user_action
        if user_action:
            resolution = user_action.get("resolution") or ""
            user_action["resolved"] = bool(re.match(r"^(?:approved|answered|resolved|accepted|rejected|deferred)\b", resolution.strip(), re.I))
    return blocker, user_action


def _resumption_context(text: str, state: str | None) -> dict | None:
    """Project explicit current Ready restrictions; never change provider lifecycle."""
    if state != "Ready":
        return None
    context = _lifecycle_context(text, state)
    if context and not context.get("resume_condition"):
        return None
    if context and context.get("resume_condition"):
        return {"reason": context["reason"], "next_action": context["resume_condition"],
                "source_section": context["source_section"]}
    # Reopened items can preserve an execution without a Lifecycle Disposition.
    for title, body in reversed(_sections(text)):
        if title.lower() == "lifecycle disposition":
            return None
        if title.lower() == "completion audit and same-item reopening":
            fields = _section_fields(body)
            step = fields.get("next step", "")
            if "does not" in step.lower() and "new runtime identity" in step.lower():
                return {"reason": fields.get("confirmed outstanding scope"), "next_action": step,
                        "source_section": title}
            return None
    return None


def _lifecycle_context(text: str, state: str | None) -> dict | None:
    """Expose the latest explicit disposition only for its recorded lifecycle."""
    selected = None
    for title, body in _sections(text):
        if title.lower() != "lifecycle disposition":
            continue
        fields = _section_fields(body)
        selected = ({"state": state, "reason": fields.get("reason"),
                     "decision_owner": fields.get("decision owner"), "recorded_at": fields.get("recorded at"),
                     "next_action": fields.get("next action"), "resume_condition": fields.get("resume condition"),
                     "evidence": fields.get("evidence"), "source_section": title}
                    if fields.get("state") == state and fields.get("reason") and fields.get("next action") else None)
    return selected


def _date_field(fields, names):
    for name in names:
        value = fields.get(name)
        if not value:
            continue
        try:
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
                return date.fromisoformat(value).isoformat(), {"kind": "explicit", "field": name, "precision": "day"}
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if parsed.tzinfo is not None:
                return parsed.astimezone(timezone.utc).isoformat(), {"kind": "explicit", "field": name, "precision": "second"}
        except ValueError:
            report_failure('provider._date_field', 'Provider data could not be read', 'Check the configured work item provider.')
            pass
    return None, None


def _date_git(repository, *args):
    environment = {**os.environ, "GIT_NO_LAZY_FETCH": "1", "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0"}
    return subprocess.run(["git", "-C", str(repository), *args], capture_output=True,
                          check=True, timeout=8, env=environment).stdout


@lru_cache(maxsize=4)
def _committed_item_dates(repository, head):
    """Walk metadata once per HEAD; stable provider IDs survive archive moves."""
    tree = _date_git(repository, "ls-tree", "-r", "-z", head, "--", "backlog").decode()
    dates, by_id = {}, {}
    for entry in tree.split("\0"):
        if not entry:
            continue
        metadata, path = entry.split("\t", 1)
        mode, kind, blob = metadata.split()
        if (kind != "blob" or mode not in {"100644", "100755"} or not path.endswith(".md")
                or len(Path(path).parts) < 3 or Path(path).parts[1] not in (*ACTIVE, *ARCHIVES)):
            continue
        dates[path] = {"created_at": None, "updated_at": None, "blob": blob}
        by_id.setdefault(Path(path).stem, []).append(path)
    # Combined merge records include content differing from every parent, while
    # inherited branch additions retain their original creation/content dates.
    history = _date_git(repository, "log", "--topo-order", "--root", "--format=%x1e%H %ct", "--raw", "--diff-merges=combined", "--no-abbrev", "-M", "-z", head, "--", "backlog")
    for block in history.decode().split("\x1e")[1:]:
        header, _, changes = block.partition("\0")
        commit, stamp = header.split()
        when = datetime.fromtimestamp(int(stamp), timezone.utc).isoformat()
        tokens, index = changes.lstrip("\n").split("\0"), 0
        while index < len(tokens):
            metadata = tokens[index].lstrip("\n")
            index += 1
            if not metadata:
                continue
            parents = len(metadata) - len(metadata.lstrip(":"))
            parts = metadata.split()
            if parents < 1 or len(parts) != 2 * parents + 3 or index >= len(tokens):
                raise ValueError("Malformed Git date history")
            old_blobs = parts[parents + 1:2 * parents + 1]
            new_blob, change = parts[-2:]
            path = tokens[index]
            index += 1
            if parents == 1 and change.startswith(("R", "C")):
                if index >= len(tokens):
                    raise ValueError("Missing rename path")
                path = tokens[index]
                index += 1
            if (len(Path(path).parts) < 3 or Path(path).parts[1] not in (*ACTIVE, *ARCHIVES)
                    or not path.endswith(".md")):
                continue
            targets = by_id.get(Path(path).stem, [])
            if len(targets) != 1:
                continue
            target = dates[targets[0]]
            if new_blob == target["blob"] and any(blob != new_blob for blob in old_blobs) and target["updated_at"] is None:
                target["updated_at"] = (when, commit)
            if all(set(blob) == {"0"} for blob in old_blobs):
                target["created_at"] = (when, commit)
    return dates


def _attach_item_dates(repository, records):
    reason, context = "source_unavailable", {}
    try:
        head = _date_git(repository, "rev-parse", "HEAD").decode().strip()
        context["repository_revision"] = head
        reason = "malformed_data"
        dates = _committed_item_dates(str(repository), head)
        dirty = set(_date_git(repository, "diff", "--no-ext-diff", "--name-only", "-z", head, "--", "backlog").decode().split("\0"))
        # Concurrent commits must not attach dates from a different provider view.
        context["observed_repository_revision"] = _date_git(repository, "rev-parse", "HEAD").decode().strip()
        if context["observed_repository_revision"] != head:
            reason = "provider_revision_changed"
            raise ValueError("Provider history changed during observation")
    except (OSError, subprocess.SubprocessError, ValueError, UnicodeError) as error:
        if isinstance(error, (OSError, subprocess.SubprocessError)):
            reason = 'source_unavailable'
        report_failure('provider._attach_item_dates', 'Provider data could not be read', 'Refresh the provider observation. If it persists, check repository access.', reason_code=reason, context=context)
        dates, dirty, head = {}, set(), None
    else:
        resolve_failure('provider._attach_item_dates')
    for record in records.values():
        committed = dates.get(record["path"]) if Path(record["path"]).stem == record["item_id"] else None
        provenance = record["date_provenance"]
        provenance["history_status"] = "unavailable" if head is None else "untracked" if committed is None else "modified" if record["path"] in dirty else "available"
        for field in ("created_at", "updated_at"):
            if record[field] is not None or committed is None or field == "updated_at" and record["path"] in dirty:
                continue
            value = committed.get(field)
            if value:
                record[field] = value[0]
                provenance[field] = {"kind": "git", "commit": value[1], "precision": "second",
                                     "basis": "first committed record" if field == "created_at" else "last committed content change"}


def _execution_context(events, state):
    dated = []
    for event in events:
        try:
            when = datetime.fromisoformat(event.get('recorded_at', '').replace('Z', '+00:00'))
            if when.tzinfo is None:
                continue
        except (ValueError, TypeError):
            report_failure('provider._execution_context', 'Provider data could not be read', 'Check the configured work item provider.')
            continue
        dated.append((when, event))
    if not dated:
        return None
    latest = max(at for at, _ in dated)
    matching = [event for at, event in dated if at == latest]
    if len(matching) != 1 or not str(matching[0].get('transition', '')).endswith('-> ' + str(state)):
        return None
    return matching[0]


def _own_execution_text(text):
    """Example sections can quote another work item's canonical identity."""
    headings, retained = [], []
    for line in text.splitlines():
        heading = re.match(r"^(#{1,6})\s+(.*)", line)
        if heading:
            level = len(heading[1])
            headings = [(depth, title) for depth, title in headings if depth < level]
            headings.append((level, heading[2].lower()))
        if not any(depth > 1 and re.search(r"\b(?:completed|blocked)[ -]item example\b", title) for depth, title in headings):
            retained.append(line)
    return "\n".join(retained)


def _dependency_declarations(text: str, item_id: str, source: str) -> tuple[list[str], list[str], list[dict]]:
    """Normalize supported dependency declarations and retain malformed evidence."""
    section = re.search(r"^## Dependencies\s*\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    if not section:
        return [], [], []
    dependencies, acceptance_dependencies, diagnostics = [], [], []
    first_line = text[:section.start(1)].count("\n")
    for offset, raw in enumerate(section[1].splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        if re.match(r"^None(?:[.!]|\s*$)", line, re.I):
            continue
        # Existing records keep this explanatory line beside the declaration.
        if line.startswith("Derived Queue Evidence:"):
            continue
        declaration = re.sub(r"^(?:[-*+]\s+|\d+\.\s+)", "", line)
        required_acceptance = acceptance_dependency_id(declaration)
        if required_acceptance:
            dependencies.append(required_acceptance)
            acceptance_dependencies.append(required_acceptance)
            continue
        candidates = (
            re.match(rf"^`?({ITEM_ID})`?(?=\s*(?:[.:]|$))", declaration),
            re.match(rf"^(?:[^\s:]+/)*({ITEM_ID})\.md(?=\s*(?:[.:]|$))", declaration),
            re.match(rf"^\[[^]]+\]\((?:[^)]+/)?({ITEM_ID})\.md\)(?=\s*(?:[.:]|$))", declaration),
        )
        match = next((candidate for candidate in candidates if candidate), None)
        if match:
            dependencies.append(match[1])
            continue
        diagnostics.append({
            "kind": "malformed_dependency",
            "item_id": item_id,
            "source": source,
            "line": first_line + offset,
            "message": f"Malformed dependency declaration for {item_id} at {source}:{first_line + offset}",
        })
    return list(dict.fromkeys(dependencies)), list(dict.fromkeys(acceptance_dependencies)), diagnostics


def _edge_satisfied(child: dict, parent: dict) -> bool:
    if parent["item_id"] in child["acceptance_dependencies"]:
        return (parent["acceptance"] or {}).get("state") == "accepted"
    return parent["delivery_satisfied"]


def _cycle_diagnostics(records: dict[str, dict], graph: dict[str, list[str]]) -> dict[str, list[dict]]:
    """Find strongly connected components among outstanding prerequisites."""
    index = 0
    indexes, lowlinks, stack, stacked, components = {}, {}, [], set(), []

    def visit(node: str) -> None:
        nonlocal index
        indexes[node] = lowlinks[node] = index
        index += 1
        stack.append(node)
        stacked.add(node)
        for dependency in graph.get(node, []):
            if dependency not in graph:
                continue
            if dependency not in indexes:
                visit(dependency)
                lowlinks[node] = min(lowlinks[node], lowlinks[dependency])
            elif dependency in stacked:
                lowlinks[node] = min(lowlinks[node], indexes[dependency])
        if lowlinks[node] == indexes[node]:
            component = []
            while True:
                member = stack.pop()
                stacked.remove(member)
                component.append(member)
                if member == node:
                    break
            components.append(sorted(component))

    for node in sorted(graph):
        if node not in indexes:
            visit(node)

    result: dict[str, list[dict]] = {item_id: [] for item_id in records}
    for component in components:
        if len(component) == 1 and component[0] not in graph.get(component[0], []):
            continue
        members = set(component)
        for start in component:
            # Produce one stable, real cycle beginning and ending at this node.
            def cycle_path(node: str, path: list[str]) -> list[str] | None:
                for dependency in graph.get(node, []):
                    if dependency not in members:
                        continue
                    if dependency == start:
                        return [*path, start]
                    if dependency not in path:
                        found = cycle_path(dependency, [*path, dependency])
                        if found:
                            return found
                return None

            path = cycle_path(start, [start]) or [start, start]
            result[start].append({
                "kind": "dependency_cycle",
                "item_id": start,
                "source": records[start]["path"],
                "dependency_path": path,
                "message": "Dependency cycle: " + " -> ".join(path),
            })
    return result


def _resolve_dependencies(records: dict[str, dict]) -> list[dict]:
    """Derive dependency state once over the complete normalized provider graph."""
    priorities = {item_id: {dependency: index for index, dependency in enumerate(record["dependencies"])}
                  for item_id, record in records.items()}

    def reporting_priority(cause: dict) -> tuple:
        # Show a cause that blocks this item before a prerequisite it can wait for.
        # Within each group, preserve the declared priority along the path.
        path = cause["dependency_path"]
        ranks = tuple(priorities[parent][dependency] for parent, dependency in zip(path, path[1:]))
        return cause["kind"] == "intervention_required", ranks, tuple(path), cause["kind"], cause["ancestor_item_id"]

    # A delivered record's historical edges are closed. Requested changes reopen
    # its own work while leaving ordinary incoming delivery edges satisfied.
    outstanding = {
        item_id: sorted(dep for dep in row["dependencies"]
                        if dep not in records or not _edge_satisfied(row, records[dep]))
        for item_id, row in records.items()
        if not row["delivery_satisfied"] or (row["acceptance"] or {}).get("state") == "changes_requested"
    }
    cycles = _cycle_diagnostics(records, outstanding)
    local: dict[str, list[dict]] = {}
    for item_id, record in records.items():
        declarations = record.pop("_dependency_diagnostics", [])
        diagnostics = [*declarations, *cycles[item_id]] if item_id in outstanding else []
        for dependency in outstanding.get(item_id, []):
            if dependency not in records:
                diagnostics.append({
                    "kind": "missing_dependency",
                    "item_id": item_id,
                    "dependency_id": dependency,
                    "source": record["path"],
                    "dependency_path": [item_id, dependency],
                    "message": f"Missing dependency {dependency} referenced by {item_id}",
                })
            else:
                parent = records[dependency]
                if parent["active"] and parent["stored_state"] == "Completed" and not parent["delivery_satisfied"]:
                    diagnostics.append({
                        "kind": "unverified_delivery", "item_id": item_id, "dependency_id": dependency,
                        "source": record["path"], "ancestor_state": "Completed", "ancestor_source": parent["path"],
                        "dependency_path": [item_id, dependency],
                        "message": f"Reconcile the missing delivery evidence on active Completed prerequisite {dependency}",
                    })
                elif parent["stored_state"] in {"Abandoned", "Superseded"} or not parent["active"]:
                    diagnostics.append({
                        "kind": "closed_dependency", "item_id": item_id, "dependency_id": dependency,
                        "source": record["path"], "ancestor_state": parent["stored_state"],
                        "ancestor_source": parent["path"], "dependency_path": [item_id, dependency],
                        "message": f"Prerequisite {dependency} closed as {parent['stored_state']} without satisfying the declared prerequisite",
                    })
        local[item_id] = sorted(diagnostics, key=lambda value: (
            value["kind"], tuple(value.get("dependency_path", [])), value.get("line", 0), value["message"]))

    memo: dict[str, list[dict]] = {}

    def resolve(item_id: str) -> list[dict]:
        if item_id in memo:
            return memo[item_id]
        record = records[item_id]
        if item_id not in outstanding:
            memo[item_id] = []
        elif local[item_id]:
            memo[item_id] = [{**diagnostic,
                              "ancestor_item_id": diagnostic.get("dependency_id") or item_id,
                              "ancestor_state": diagnostic.get("ancestor_state", "Missing" if diagnostic["kind"] == "missing_dependency" else "Invalid"),
                              "ancestor_source": diagnostic.get("ancestor_source", record["path"]),
                              "dependency_path": diagnostic.get("dependency_path", [item_id])}
                             for diagnostic in local[item_id]]
        elif record["stored_state"] in INTERVENTION_REQUIRED:
            memo[item_id] = [{
                "kind": "intervention_required",
                "ancestor_item_id": item_id,
                "ancestor_state": record["stored_state"],
                "ancestor_source": record["path"],
                "dependency_path": [item_id],
                "message": f"Dependency {item_id} requires intervention in {record['stored_state']}",
            }]
        else:
            outcomes = []
            for dependency in outstanding[item_id]:
                if dependency not in records:
                    continue
                for outcome in resolve(dependency):
                    path = outcome["dependency_path"]
                    outcomes.append({**outcome, "dependency_path": [item_id, *path] if path[0] != item_id else path})
            memo[item_id] = sorted(outcomes, key=lambda value: (
                tuple(value["dependency_path"]), value["kind"], value["ancestor_item_id"]))
        return memo[item_id]

    snapshot_diagnostics = []
    for item_id in sorted(records):
        record = records[item_id]
        pending = outstanding.get(item_id, [])
        record["causal_items"] = pending
        record["dependency_diagnostics"] = local[item_id]
        blockers = []
        if record["stored_state"] in {"Ready", "Waiting"}:
            if local[item_id]:
                blockers.extend({**diagnostic,
                                 "ancestor_item_id": diagnostic.get("dependency_id") or item_id,
                                 "ancestor_state": diagnostic.get("ancestor_state", "Missing" if diagnostic["kind"] == "missing_dependency" else "Invalid"),
                                 "ancestor_source": diagnostic.get("ancestor_source", record["path"]),
                                 "dependency_path": diagnostic.get("dependency_path", [item_id])}
                                for diagnostic in local[item_id])
            else:
                for dependency in pending:
                    if dependency not in records:
                        continue
                    blockers.extend({**outcome, "dependency_path": [item_id, *outcome["dependency_path"]]}
                                    for outcome in resolve(dependency))
            unique = {}
            for blocker in blockers:
                key = (blocker["kind"], blocker["ancestor_item_id"], tuple(blocker["dependency_path"]))
                unique[key] = blocker
            blockers = sorted(unique.values(), key=reporting_priority)
            if blockers:
                first = blockers[0]
                if not local[item_id]:
                    record["effective_state"] = "Waiting"
                    if first["ancestor_state"] == "Blocked":
                        record["dependency_reason"] = f"Queued behind blocked prerequisite {first['ancestor_item_id']}."
                    else:
                        record["dependency_reason"] = f"Queued behind {first['dependency_path'][1]}. {first['message']}."
                    record["dependency_next_action"] = "The harness handles recovery on the prerequisite."
                else:
                    record["effective_state"] = "Blocked"
                    record["dependency_reason"] = first["message"]
                    record["dependency_next_action"] = ("Check the original run and repair this work item’s history."
                        if first["kind"] == "invalid_item_history" else
                        "Restore the original instructions before resuming this work." if first["kind"] == "invalid_item_text" else
                        "Resolve the identified dependency cause, then check delivery evidence for every dependency.")
            elif pending:
                record["effective_state"] = "Waiting"
                record["dependency_reason"] = "Waiting for unfinished prerequisites: " + ", ".join(pending)
                awaiting_acceptance = [dep for dep in pending if dep in record["acceptance_dependencies"]]
                if awaiting_acceptance:
                    if len(awaiting_acceptance) == len(pending):
                        record["dependency_reason"] = "Human acceptance required for " + ", ".join(awaiting_acceptance) + "."
                    record["dependency_next_action"] = "Wait for explicit human acceptance of " + ", ".join(awaiting_acceptance) + "."
                else:
                    record["dependency_next_action"] = "Wait for verified delivery of every dependency."
            elif record["stored_state"] == "Waiting":
                record["dependency_reason"] = "All dependencies have verified delivery; authoritative Ready promotion is still required."
                record["dependency_next_action"] = "The provider owner must publish Ready after confirming every other readiness condition."
        record["dependency_blockers"] = blockers
        record["dependency_blocker"] = blockers[0] if blockers else None
        record["eligible"] = record["active"] and record["stored_state"] == "Ready" and record["effective_state"] == "Ready"
        snapshot_diagnostics.extend({**diagnostic, "affected_item_id": item_id}
                                    for diagnostic in local[item_id] if record["active"])
    return sorted(snapshot_diagnostics, key=lambda value: (
        value["affected_item_id"], value["kind"], tuple(value.get("dependency_path", [])), value.get("line", 0)))


def _read_record_text(content, relative):
    try:
        return content.decode("utf-8"), None
    except UnicodeDecodeError as exc:
        section = re.search(rb"^## ", content, re.M)
        if not section or exc.start < section.start() or Path(relative).name in {"index.md", "README.md"}:
            raise
        header = content[:section.start()].decode("utf-8")
        for label in ("Work Item ID", "Provider", "Status"):
            if len(re.findall(r"^" + label + ":", header, re.M)) != 1:
                raise
        line = content.count(b"\n", 0, exc.start) + 1
        return header, (f"{relative} contains unreadable UTF-8 at line {line}. Restore the original "
                        "instructions from a known source or ask which source to use.")


def _unavailable_inventory(repository, errors, archive_debt):
    return {"last_verified_progress_at": None, "repository": str(repository), "counts": {},
            "items": [], "errors": sorted(errors), "diagnostics": [],
            "archive_debt": archive_debt, "eligible": [],
            "scheduling_issues": {}, "global_errors": sorted(errors)}


def inventory(repository: Path, *, scheduling_only=False) -> dict:
    """Retry a concurrent record move once before reporting an incomplete observation."""
    repository = repository.resolve()
    for attempt in range(2):
        try:
            return _inventory_once(repository, scheduling_only)
        except FileNotFoundError as exc:
            if attempt == 1:
                return _unavailable_inventory(repository, [f"Backlog changed during both reads: {exc.filename}"], [])


def _parse_record(repository, path, folder, content, modified, text, text_error,
                  scheduling_only, errors, archive_debt):
    """Project one record identically for inventory and bounded submissions."""
    relative = path.relative_to(repository).as_posix()
    header = re.split(r"^## ", text, maxsplit=1, flags=re.M)[0]
    fields = dict(re.findall(r"^([A-Za-z][A-Za-z ]+):\s*(.*?)\s*$", header, re.M))
    if path.name in {"index.md", "README.md"} and "Work Item ID" not in fields:
        return None
    historical_completion = folder == "completed-backlog" and not fields.get("Work Item ID")
    historical_abandonment = (
        folder == "failed-backlog"
        and "Work Item ID" not in fields
        and fields.get("Status") == "Abandoned"
    )
    historical_identity = historical_completion or historical_abandonment
    if folder in ARCHIVES and not historical_identity and not fields.get("Work Item ID"):
        archive_debt.append({"path": relative, "reason": "Historical archive has no explicit Work Item ID"})
        return None
    item_id = path.stem if historical_identity else fields.get("Work Item ID", "")
    if not item_id or item_id != path.stem or not re.fullmatch(ITEM_ID, item_id):
        errors.append(f"Missing, malformed or mismatched Work Item ID: {relative}")
        return None
    stored_state = fields.get("Status") or ("Completed" if historical_completion else None)
    provider_kind = fields.get("Provider") or ("file" if historical_completion else None)
    if stored_state not in STATES or provider_kind != "file":
        errors.append(f"Invalid lifecycle/provider: {relative}")
        return None
    try:
        acceptance, action_receipts = project_delivery_acceptance(text)
    except (ValueError, TypeError, KeyError, json.JSONDecodeError) as error:
        errors.append(f"Invalid delivery acceptance: {relative}: {error}")
        return None
    historical_delivery = folder == "completed-backlog" and stored_state == "Completed" and acceptance is None
    try:
        validate_delivery_lifecycle(acceptance, stored_state, folder in ACTIVE)
    except ValueError:
        errors.append(f"Invalid delivery lifecycle/location: {relative}")
        return None
    origin_id = fields.get("Originating Work Item ID")
    if origin_id and re.fullmatch(ITEM_ID, origin_id) is None:
        errors.append(f"Invalid Originating Work Item ID: {relative}")
        return None
    delivery_satisfied = bool(acceptance or historical_delivery)
    dependencies, acceptance_dependencies, dependency_diagnostics = _dependency_declarations(
        text, item_id, relative)
    if text_error:
        dependency_diagnostics.append({"kind": "invalid_item_text", "item_id": item_id,
                                       "source": relative, "dependency_path": [item_id],
                                       "message": text_error})
        if folder in ARCHIVES or stored_state in {"Awaiting acceptance", "Completed"}:
            archive_debt.append({"path": relative, "reason": text_error})
    recovery_events, execution_events = [], []
    for match in re.finditer(r"^## LangGraph (Recovery|Execution) Evidence[ \t]*\n(.*?)(?=^## |\Z)", text, re.M | re.S):
        try:
            fenced = re.match(r"\s*```json\n(.*?)\n```(?:\n|$)", match[2], re.S)
            if not fenced:
                raise ValueError("Missing history entry")
            event = json.loads(fenced[1])
            if not isinstance(event, dict):
                raise ValueError('Evidence must be an object')
            if match[1] == "Execution" and (
                    any(not isinstance(event.get(key, ""), str) for key in ("recorded_at", "transition"))
                    or any(not isinstance(event.get(key, {}), dict) for key in ("delivery", "focused_verification"))):
                raise ValueError("Invalid execution history fields")
            (recovery_events if match[1] == 'Recovery' else execution_events).append(event)
        except (ValueError, TypeError):
            line = text.count("\n", 0, match.start()) + 1
            reason = f"Cannot read the {match[1].lower()} history for {item_id} at line {line}."
            if folder in ARCHIVES or stored_state in {"Awaiting acceptance", "Completed"}:
                archive_debt.append({"path": relative, "reason": reason})
            dependency_diagnostics.append({
                "kind": "invalid_item_history", "item_id": item_id, "source": relative,
                "line": line, "dependency_path": [item_id],
                "message": reason,
            })
    from .file_provider_activity import provider_updates
    from .activity import CATEGORIES
    activity_updates, activity_errors = ([], []) if scheduling_only else provider_updates(text, item_id)
    execution_context = _execution_context(execution_events, stored_state)
    provider_blocker, user_action = _provider_context(text, stored_state)
    expired_integration = None
    if "Developer finish time:" in text:
        for title, body in reversed(_sections(text)):
            if title == "Blocked Evidence":
                detail = _section_fields(body)
                if detail.get("concrete blocker", "").startswith("Awaiting integration exceeded ") and "developer finish time" in detail:
                    expired_integration = detail["developer finish time"]
                    break
    created, created_source = _date_field(fields, ("Created At", "Created", "Creation Date"))
    updated, updated_source = _date_field(fields, ("Updated At", "Last Updated", "Updated"))
    completed_at = None
    if stored_state in {"Completed", "Accepted"} and not scheduling_only:
        completed_at, _ = _date_field(fields, ("Completed At",))
        if completed_at is None and "completed at:" in text.lower():
            from .file_provider_evidence import recorded_completion_time

            completed_at = recorded_completion_time(text)
    record = {
        "title": next((line[2:].strip() for line in header.splitlines() if line.startswith("# ")), item_id),
        "work_category": fields.get("Work Category") if fields.get("Work Category") in CATEGORIES else "unclassified",
        "activity_updates": activity_updates, "activity_errors": activity_errors,
        "item_id": item_id, "path": relative, "revision": revision(relative, content),
        "dispatch_revision": revision(relative, content) if text_error else material_revision(text),
        "handoff_revision": None if text_error else handoff_revision(text),
        **({"expired_integration": expired_integration} if expired_integration else {}),
        "modified": modified, **({"text_error": text_error} if text_error else {}),
        **({"dispatch_header": header} if scheduling_only else {}),
        **({"followup_publication": True} if scheduling_only and any(
            f"\n## {title}\n" in text for title in FOLLOWUP_TITLES) else {}),
        "created_at": created, "updated_at": updated, "date_provenance": {"created_at": created_source, "updated_at": updated_source},
        "completed_at": completed_at,
        "stored_state": stored_state, "effective_state": stored_state,
        "priority": fields.get("Priority"), "priority_rank": int(fields["Priority"]) if fields.get("Priority", "").isdigit() else None,
        "type": fields.get("Type"), "completion": fields.get("Completion"),
        "budget_phase": fields.get("Budget Phase"),
        "prework_estimate": {
            "size": fields.get("Estimated Size") or fields.get("T-Shirt Size") or fields.get("Size"),
            "complexity": fields.get("Estimated Complexity") or fields.get("Complexity"),
            "components": fields.get("Components"),
            "integration_burden": fields.get("Integration Burden"),
            "verification_burden": fields.get("Verification Burden"),
            "estimated_cost_usd": float(fields["Estimated Cost USD"])
                if re.fullmatch(r"\d+(?:\.\d+)?", fields.get("Estimated Cost USD", "")) else None,
        },
        "owner": fields.get("Owner", "Unowned"), "dependencies": dependencies,
        "acceptance_dependencies": acceptance_dependencies,
        "series": fields.get("Series"), "active": folder in ACTIVE,
        "acceptance": acceptance, "delivery_action_receipts": action_receipts,
        "delivery_satisfied": delivery_satisfied,
        "historical_delivery": historical_delivery,
        "originating_work_item": {"item_id": origin_id} if origin_id else None,
        "identity_provenance": "historical_filename" if historical_identity else "explicit",
        "item_budget": project_item_budget(text, stored_state),
        "recovery_events": recovery_events, "execution_events": execution_events,
        "execution_next_action": execution_context.get("next_action") if execution_context else None,
        "current_execution_cause": execution_context.get("preventing_cause") if execution_context else None,
        "provider_blocker": provider_blocker, "user_action": user_action,
        "lifecycle_context": _lifecycle_context(text, stored_state),
        "resumption": _resumption_context(text, stored_state),
        "recovery_owner": provider_blocker.get("owner") if provider_blocker else None,
        "recovery_item_id": provider_blocker.get("recovery_item_id") if provider_blocker else None,
        "unblock_trigger": provider_blocker.get("unblock_trigger") if provider_blocker else None,
        "blocked_at": provider_blocker.get("recorded_at") if provider_blocker else None,
        "canonical_execution_id": next((e.get('execution_id') for e in execution_events if e.get('execution_id')), None),
        "preventing_cause": next((e.get('preventing_cause') for e in reversed(execution_events) if e.get('preventing_cause')), fields.get('Preventing Cause') or fields.get('Blocker') or (provider_blocker or {}).get('reason')),
        "canonical_task_ids": list(dict.fromkeys(re.findall(r"(?:Canonical (?:Codex )?Task(?: and Conversation)?|Codex Task ID|Canonical Conversation ID):?\s*`?([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})", _own_execution_text(text)))),
        "crisis_epochs": list(dict.fromkeys(re.findall(r"blocked-crisis-[0-9TZ]+", text))),
        "_dependency_diagnostics": dependency_diagnostics,
    }
    return record


def _apply_series_dependencies(repository, record, read_index=None):
    """Normalize required order and historical index locations for every reader."""
    if read_index is None:
        read_index = lambda path: path.read_bytes()

    def series_issue(record, message):
        record["_dependency_diagnostics"].append({
            "kind": "invalid_series", "item_id": record["item_id"], "source": record["path"],
            "dependency_path": [record["item_id"]], "message": message,
        })

    series = record["series"]
    if not series:
        return
    index = (repository / series)
    if record["historical_delivery"] and not index.exists():
        try:
            archived = repository / completed_series_index(series)
            if archived.is_file() and not archived.is_symlink() and archived.resolve().is_relative_to(repository):
                relative = os.path.relpath(repository / record["path"], archived.parent)
                if relative in numbered_member_targets(read_index(archived).decode("utf-8")):
                    index = archived
                    record["series"] = archived.relative_to(repository).as_posix()
        except (OSError, ValueError):
            pass  # The invalid-series diagnostic below retains the original locator.
    if (Path(series).is_absolute() or ".." in Path(series).parts or not index.is_file()
            or index.is_symlink() or not index.resolve().is_relative_to(repository)):
        series_issue(record, f"Invalid series index: {series}")
        return
    try:
        index_text = read_index(index).decode("utf-8")
    except (OSError, UnicodeError) as error:
        series_issue(record, f"Unreadable series index: {series}: {error.__class__.__name__}")
        return
    order = re.search(r"^## Required Order\s*\n(.*?)(?=^## |\Z)", index_text, re.M | re.S)
    if order:
        ordered = [Path(link).stem for link in re.findall(r"^\d+\.\s+\[[^]]+\]\(([^)]+\.md)\)", order[1], re.M)]
        if record["item_id"] not in ordered:
            series_issue(record, f"Item missing from required series order: {record['item_id']}")
        else:
            record["dependencies"] = list(dict.fromkeys(record["dependencies"] + ordered[:ordered.index(record["item_id"]) ]))


def observe_submission_scope(repository: Path, item_ids, *, include_series=False,
                             include_dependencies=False):
    """Read published action targets without computing the dashboard inventory.

    Headers establish identities across queues and archives. Only selected records
    and acceptance-series members need full parsing. Dependency observation also
    reads required-order indexes and unfinished ancestry for a submission's next
    state. This does not reserve or dispatch work.
    """
    from . import recovery_transaction

    repository = repository.resolve()
    head = recovery_transaction.git(repository, 'rev-parse', 'HEAD').decode().strip()
    identities, series_memberships = {}, {}

    def scan_error(error):
        raise error

    for folder in (*ACTIVE, *ARCHIVES):
        root = repository / 'backlog' / folder
        if not root.exists():
            continue
        if root.is_symlink():
            raise ValueError('Unsafe provider directory: ' + str(root))
        for directory, directories, names in os.walk(root, onerror=scan_error):
            if any((Path(directory) / name).is_symlink() for name in directories):
                raise ValueError('Unsafe provider directory: ' + directory)
            for name in sorted(names):
                if not name.endswith('.md'):
                    continue
                path = Path(directory) / name
                if path.is_symlink():
                    raise ValueError('Unsafe provider path: ' + str(path))
                # Do not parse unrelated bodies, activity, dates, or history.
                header = []
                with path.open('rb') as stream:
                    for line in stream:
                        if line.startswith(b'## '):
                            break
                        header.append(line)
                fields = dict(re.findall(r'^([A-Za-z][A-Za-z ]+):\s*(.*?)\s*$',
                                         b''.join(header).decode('utf-8'), re.M))
                if name in {'index.md', 'README.md'} and 'Work Item ID' not in fields:
                    continue
                # Index both names so an invalid alias cannot hide a collision.
                for identity in {path.stem, fields.get('Work Item ID')} - {None, ''}:
                    identities.setdefault(identity, set()).add(path)
                if fields.get('Series'):
                    series_memberships.setdefault(fields['Series'], set()).add(path.stem)

    roots = set(item_ids)
    selected, pending, observations = {}, set(roots), {}
    series_seen = set()
    while pending:
        item_id = pending.pop()
        paths = identities.get(item_id, set())
        if len(paths) > 1:
            raise ValueError('Duplicate Work Item ID: ' + item_id)
        if not paths:
            continue
        path = next(iter(paths))
        relative = path.relative_to(repository).as_posix()
        content = path.read_bytes()
        errors, debt = [], []
        record = _parse_record(repository, path, Path(relative).parts[1], content,
                               path.stat().st_mtime, content.decode('utf-8'), None,
                               True, errors, debt)
        if errors or record is None or record['item_id'] != item_id:
            raise ValueError('Submission record unavailable: ' + ('; '.join(errors) or relative))
        selected[item_id] = record
        observations[relative] = content
        series = record.get('series')
        assess = include_dependencies and (item_id in roots or not record['delivery_satisfied'])
        if assess and series:
            index = repository / series
            if (Path(series).is_absolute() or '..' in Path(series).parts
                    or index.name != 'index.md' or index.is_symlink()
                    or not index.resolve().is_relative_to(repository / 'backlog')):
                raise ValueError('Invalid series index: ' + series)
            read_errors = []

            def read_index(index):
                try:
                    data = index.read_bytes()
                except OSError as error:
                    read_errors.append(error)
                    raise
                observations[index.relative_to(repository).as_posix()] = data
                return data

            if not index.exists():
                observations[series] = None
            _apply_series_dependencies(repository, record, read_index)
            if read_errors:
                raise read_errors[0]
        if assess:
            pending.update(set(record['dependencies']) - selected.keys())
        if include_series and series and series not in series_seen:
            index = repository / series
            if (Path(series).is_absolute() or '..' in Path(series).parts
                    or index.name != 'index.md' or index.is_symlink()
                    or not index.resolve().is_relative_to(repository / 'backlog')):
                raise ValueError('Invalid series index: ' + series)
            index_bytes = index.read_bytes()
            observations[series] = index_bytes
            series_seen.add(series)
            members = series_memberships.get(series, set()) | {
                Path(link).stem for link in numbered_member_targets(index_bytes.decode('utf-8'))}
            missing = members - identities.keys()
            if missing:
                raise ValueError('Missing series members: ' + ', '.join(sorted(missing)))
            pending.update(members - selected.keys())
    if observations:
        committed = recovery_transaction.git_content(repository, head, list(observations),
                                                     recovery_transaction.git)
        if committed != observations:
            raise ValueError('Submission records are not cleanly published on current primary')
    if recovery_transaction.git(repository, 'rev-parse', 'HEAD').decode().strip() != head:
        raise ValueError('Provider revision changed during submission observation')
    return {'items': list(selected.values()), 'head': head, 'observations': observations}


def submission_readiness(snapshot, item_id):
    """Select the new work state without erasing a prior delivery milestone."""
    from copy import deepcopy

    records = {row['item_id']: deepcopy(row) for row in snapshot['items']}
    source = records[item_id]
    if source['delivery_satisfied']:
        # A prerequisite may depend on this item's delivered cycle. Evaluate new
        # work through a separate root so that back-edge still reaches delivery.
        source = deepcopy(source)
        records[item_id + '/submission'] = source
    source.update(stored_state='Ready', effective_state='Ready', delivery_satisfied=False)
    if item_id in source['dependencies']:
        source['_dependency_diagnostics'].append({
            'kind': 'dependency_cycle', 'item_id': item_id, 'source': source['path'],
            'dependency_path': [item_id, item_id], 'message': 'Item depends on itself: ' + item_id})
    _resolve_dependencies(records)
    return {
        'state': source['effective_state'],
        'dependencies': source['dependencies'],
        'reason': (source.get('dependency_reason') or 'Every prerequisite has verified delivery.').replace(
            item_id + '/submission', item_id),
        'next_action': source.get('dependency_next_action') or 'Apply the saved human submission on the preserved work.',
    }


def _inventory_once(repository, scheduling_only):
    candidates, errors, archive_debt = {}, [], []
    unreadable_indexes = {}
    backlog = repository / "backlog"
    try:
        with os.scandir(backlog) as listed:
            present = {entry.name for entry in listed}
    except OSError as error:
        return _unavailable_inventory(repository, [f"Cannot read the backlog directory: {type(error).__name__}"], [])

    def scan_error(error):
        raise error

    for folder in (*ACTIVE, *ARCHIVES):
        if folder not in present:
            continue
        root = backlog / folder
        try:
            paths = sorted(Path(directory) / name for directory, _, names in os.walk(root, onerror=scan_error)
                           for name in names if name.endswith(".md"))
        except FileNotFoundError:
            raise
        except OSError as error:
            errors.append(f"Unreadable provider directory: {root.relative_to(repository).as_posix()}: {error.__class__.__name__}")
            continue
        for path in paths:
            relative = path.relative_to(repository).as_posix()
            if path.is_symlink() or not path.resolve().is_relative_to(repository):
                errors.append(f"Unsafe provider path: {relative}")
                continue
            try:
                with path.open("rb") as stream:
                    content = stream.read()
                    modified = os.fstat(stream.fileno()).st_mtime
                text, text_error = _read_record_text(content, relative)
            except FileNotFoundError:
                raise
            except (OSError, UnicodeError) as error:
                message = f"Unreadable provider record: {relative}: {error.__class__.__name__}"
                if path.name == "index.md":
                    unreadable_indexes[relative] = message
                else:
                    errors.append(message)
                continue
            record = _parse_record(repository, path, folder, content, modified, text,
                                   text_error, scheduling_only, errors, archive_debt)
            if record is not None:
                candidates.setdefault(record['item_id'], []).append(record)
    # An explicitly referenced series index belongs to its members. Unknown
    # unreadable files still prevent a trustworthy inventory.
    referenced_indexes = {record["series"] for found in candidates.values() for record in found}
    errors.extend(message for path, message in unreadable_indexes.items() if path not in referenced_indexes)
    for item_id, found in sorted(candidates.items()):
        if len(found) > 1:
            errors.append(f"Duplicate Work Item ID {item_id}: " + ", ".join(sorted(record["path"] for record in found)))
    if errors:
        return _unavailable_inventory(repository, errors, archive_debt)
    records = {item_id: found[0] for item_id, found in candidates.items()}
    if not scheduling_only:
        _attach_item_dates(repository, records)
    for record in records.values():
        _apply_series_dependencies(repository, record)
    diagnostics = _resolve_dependencies(records)
    scheduling_issues = {}
    for diagnostic in diagnostics:
        scheduling_issues.setdefault(diagnostic["affected_item_id"], diagnostic["message"])
    direct_scheduling_issues = set(scheduling_issues)
    if scheduling_issues:
        # Preserve item-scoped scheduler recovery while resolving Waiting ancestry.
        while True:
            affected = {key: "Prerequisite requires repair: " + dep
                        for key, record in records.items() if key not in scheduling_issues
                        for dep in record["causal_items"] if dep in scheduling_issues}
            if not affected:
                break
            scheduling_issues.update(affected)
        for key in scheduling_issues:
            records[key]["eligible"] = False
    active = [r for r in records.values() if r["active"]]
    verified = [e.get('recorded_at') for r in records.values() for e in r['execution_events']
                if e.get('recorded_at') and (e.get('transition', '').endswith((' -> Awaiting acceptance', ' -> Completed', ' -> Abandoned'))
                    or e.get('delivery', {}).get('verdict') == 'complete'
                    or e.get('focused_verification', {}).get('returncode') == 0)]
    return {"last_verified_progress_at": max(verified) if verified else None,
            "repository": str(repository), "counts": dict(Counter(r["stored_state"] for r in active)),
            "items": list(records.values()), "errors": errors, "diagnostics": diagnostics, "archive_debt": archive_debt,
            "eligible": [r["item_id"] for r in active if r["eligible"]],
            "scheduling_issues": scheduling_issues, "inherited_scheduling_issues": sorted(scheduling_issues.keys() - direct_scheduling_issues),
            "global_errors": []}


def readiness(repository: Path, recovery: dict) -> dict:
    """Fail closed on unresolved execution/recovery; configuration is not activation."""
    snapshot = inventory(repository)
    project = yaml.safe_load((repository / "PROJECT.yaml").read_text())
    selection = project.get("workflow_selection", {})
    branch = subprocess.run(["git", "-C", str(repository), "symbolic-ref", "--short", "HEAD"], capture_output=True, text=True, check=False).stdout.strip()
    blockers = list(snapshot["errors"])
    if selection.get("canonical_primary_branch") != branch or branch not in {"main", "master"}:
        blockers.append("Configured primary branch does not match attached checkout")
    if selection.get("persistence", {}).get("default") != "file":
        blockers.append("Configured Persistence is not file")
    if selection.get("commit", {}).get("default") != "main-branch":
        blockers.append("Configured Commit requires a different delivery adapter")
    executions = [r for r in snapshot["items"] if r["active"] and r["stored_state"] in {"Starting", "Running", "Stalled", "Awaiting Review"}]
    if executions:
        blockers.append("Existing reserved executions require same-task lifecycle recovery before new dispatch")
    # Recovery authority is an observation supplied by the Coordinator, never an
    # automatic inference that old crisis mentions expired with time.
    if recovery.get("effective_mode") != "MULTITASK" or not recovery.get("exit_evidence"):
        blockers.append("Recovery remains SOLO until the Coordinator records lawful crisis exit")
    if recovery.get("provider_operations_verified") is not True:
        blockers.append("Provider lifecycle and primary delivery bridge has not been activated and verified")
    return {**snapshot, "observed_branch": branch, "effective_mode": recovery.get("effective_mode", "UNKNOWN"),
            "recovery_epoch": recovery.get("crisis_epoch"), "existing_executions": executions,
            "parallel_activation": "BLOCKED" if blockers else "READY", "blockers": blockers,
            "mutations": []}
