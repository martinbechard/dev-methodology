"""Read accepted checkpoints and their deduplicated, item-bound native usage."""
import argparse
from collections import defaultdict
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3


def readonly(path):
    return closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True))


def legacy_binding(state, execution, item):
    if not isinstance(execution, str) or not re.fullmatch(r"[0-9a-f]{32}", execution):
        return None
    try:
        folder = state / execution
        request = json.loads((folder / "request.json").read_text())
        result = json.loads((folder / "result.json").read_text())
        if (request["role"] == "development" and request["item"]["id"] == item
                and result["status"] == "checkpoint" and (folder / "worker-exit").read_text().strip() == "0"):
            return result["detail"].partition(" ")[0]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def usage(rows):
    gaps = {gap for row in rows for gap in row.get("gaps", []) + row.get("family_gaps", [])
            if gap not in {"missing_model_rate", "missing_long_context_rate", "incomplete_pricing_telemetry"}}
    if not rows:
        gaps.add("no_bound_measurements")
    if any(row.get("partial") or not row.get("complete") for row in rows):
        gaps.add("incomplete_turn")
    def total(key):
        values = [row["usage"].get(key) for row in rows]
        if values and all(type(v) is int and v >= 0 for v in values):
            return sum(values)
        gaps.add("missing_" + key)
        return None
    inputs, cached, outputs = (total(k) for k in ("input_tokens", "cached_input_tokens", "output_tokens"))
    samples = sum(row.get("samples", 0) for row in rows) if rows else None
    exact = (sum(row["exact_requests"] for row in rows)
             if rows and all("exact_requests" in row for row in rows) else None)
    if samples != exact or exact is None:
        gaps.add("request_count_partial_or_historical")
    children = (len({r["thread_id"] for r in rows if not r["root"]})
                if rows and all("root" in r for r in rows) else None)
    if children is None:
        gaps.add("child_breakdown_unavailable")
    return {"requests_confirmed": exact, "usage_samples": samples, "input": inputs, "cached_input": cached,
            "fresh_input": inputs - cached if inputs is not None and cached is not None and inputs >= cached else None,
            "output": outputs, "child_threads_measured": children, "gaps": sorted(gaps)}


def fresh_measurements(repo, state, item, execution, home):
    """Use the ordinary runtime collector before an archived usage projection catches up."""
    from .execution_usage import ExecutionUsageCollector
    from .usage import AppServerUsageCollector
    if not re.fullmatch(r"[0-9a-f]{32}", execution):
        return []
    folder = state / execution
    log = folder / "output.log"
    try:
        request = json.loads((folder / "request.json").read_bytes())
        if (request.get("role") != "development" or request["item"]["id"] != item or log.is_symlink()
                or (folder / "worker-exit").read_text().strip() != "0"):
            return []
        bound_path = folder / "usage-binding.json"
        if bound_path.is_file() and not bound_path.is_symlink():
            pair = json.loads(bound_path.read_bytes())
            roots, turns = [pair["thread"]], [(pair["thread"], pair["turn"])]
        elif log.is_file():
            logs = AppServerUsageCollector(repo)
            logs._read(log, 8_000_000)
            captured = logs.states[log]
            roots = sorted(captured["fresh_threads"])
            turns = [pair for pair in captured["turns"] if pair[0] in roots]
        else:
            return []
        if not roots or not turns:
            return []
        binding = {"invocation_id": execution, "item_id": item, "threads": roots, "turns": turns,
                   "fresh_threads": roots}
        agent = {"id": execution, "item": item, "active": False,
                 "started_at": (folder / "request.json").stat().st_mtime,
                 "finished_at": (folder / "worker-exit").stat().st_mtime}
        collector = ExecutionUsageCollector(home, byte_budget=64_000_000)
        result = collector.collect({"agents": [agent]}, {"invocations": [binding]}, include_turns=True)[0]
        return result.get("turns", [])
    except (OSError, ValueError, KeyError, TypeError):
        return []


def report(repo, state, database, target=None, home=None):
    measurements = defaultdict(dict)
    if database.is_file():
        with readonly(database) as db:
            if db.execute("SELECT project FROM metadata").fetchall() != [(str(repo.resolve()),)]:
                raise ValueError("Usage index belongs to another project")
            for (raw,) in db.execute("SELECT data FROM turns"):
                record = json.loads(raw)
                if target and record["item_id"] != target:
                    continue
                row = record["measurement"]
                measurements[record["item_id"], record["execution_id"]][row["thread_id"], row["turn_id"]] = row
    with readonly(state / "dispatch-receipts.sqlite3") as db:
        receipts = db.execute("SELECT item,evidence,detail FROM receipts WHERE action='checkpoint' "
                              "AND state='finished' AND (? IS NULL OR item=?) ORDER BY rowid",
                              (target, target)).fetchall()
    legacy = defaultdict(list)
    for item, execution in measurements:
        revision = legacy_binding(state, execution, item)
        if revision:
            legacy[item, revision].append(execution)
    result, seen = [], set()
    for item, revision, detail in receipts:
        try:
            record = json.loads(detail)
        except (ValueError, TypeError):
            record = None
        if isinstance(record, dict) and record.get("version") == 1:
            execution, packet = record.get("invocation"), record.get("handoff")
        else:
            matches = legacy[item, revision]
            execution, packet = matches[0] if len(matches) == 1 else None, None
        rows = dict(measurements.get((item, execution), {})) if execution else {}
        if execution and home is not None and (not rows or any("exact_requests" not in r for r in rows.values())):
            for row in fresh_measurements(repo, state, item, execution, home):
                key = row["thread_id"], row["turn_id"]
                if row.get("complete") or key not in rows:
                    rows[key] = row
        values = usage(list(rows.values()))
        counts = None
        if packet is not None:
            counts = dict.fromkeys(("fix_verified", "occurrence_resolved", "handoff_accepted"), 0)
            for outcome in packet["outcomes"]:
                key = item, outcome["kind"], outcome["id"]
                if key not in seen:
                    counts[key[1]] += 1
                    seen.add(key)
        tokens = values["input"] + values["output"] if None not in (values["input"], values["output"]) else None
        n = sum(counts.values()) if counts else 0
        result.append({"item": item, "revision": revision, "invocation": execution, **values,
                       "new_reported_outcomes": counts,
                       "recorded_tokens_per_new_outcome": tokens / n if n and tokens is not None else None})
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", type=Path, default=Path.cwd())
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--usage-db", type=Path, required=True)
    parser.add_argument("--item")
    parser.add_argument("--codex-home", type=Path, default=Path.home() / ".codex")
    args = parser.parse_args()
    print(json.dumps(report(args.repository, args.state, args.usage_db, args.item, args.codex_home), indent=2))


if __name__ == "__main__":
    main()
