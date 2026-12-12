"""File-provider Markdown activity block parsing."""

from .notifications import report_failure
import json
import re

def provider_updates(text, item_id, *, with_locations=False):
    from .activity import validate_event
    # Ignore headings inside examples; only actual provider sections are facts.
    blocks, current, fence, source_line = [], None, None, None
    for line_number, line in enumerate(text.splitlines(), 1):
        marker = re.match(r"^\s{0,3}(`{3,}|~{3,})", line)
        if fence:
            if current is not None:
                current.append(line)
            if marker and marker[1][0] == fence[0] and len(marker[1]) >= len(fence) and not line[marker.end():].strip():
                fence = None
            continue
        if marker:
            fence = marker[1]
        if line.startswith("## "):
            if current is not None:
                blocks.append(("\n".join(current), source_line))
            current = [] if line.strip() == "## Activity Update" else None
            source_line = line_number
        elif current is not None:
            current.append(line)
    if current is not None:
        blocks.append(("\n".join(current), source_line))
    events, errors, seen = [], [], set()
    for block, source_line in blocks:
        match = re.fullmatch(r"\s*```json\n(.*?)\n```\s*", block, re.S)
        try:
            if not match:
                raise ValueError("Incomplete activity update")
            event = validate_event(json.loads(match[1]))
            if event["item_id"] != item_id or event["event_id"] in seen:
                raise ValueError("Activity identity mismatch or duplicate")
            seen.add(event["event_id"])
            events.append((event, source_line) if with_locations else event)
        except ValueError:
            report_failure('file_provider_activity.provider_updates', 'Work item activity could not be read', 'Check the activity recorded on the work item.')
            errors.append("Invalid or incomplete activity update in provider record")
    return events, errors




def record_activity(repository, event):
    """Existing provider-owned append operation; callers retain mutation authority."""
    from .provider import inventory
    inventory_result = inventory(repository)
    matches = [r for r in inventory_result["items"] if r["item_id"] == event["item_id"]]
    if len(matches) != 1 or any(event["item_id"] in e for e in inventory_result["errors"]):
        raise ValueError("Activity requires one valid canonical provider item")
    item = matches[0]
    if event["category"] != item.get("work_category", "unclassified"):
        raise ValueError("Activity category must match the provider's explicit Work Category")
    if event["kind"] == "live_observation" and event["execution_id"] not in [*item.get("canonical_task_ids", []), item.get("canonical_execution_id")]:
        raise ValueError("Live observation must match the provider's canonical execution")
    path = repository / item["path"]
    text = path.read_text(encoding="utf-8")
    events, errors = provider_updates(text, event["item_id"])
    if errors:
        raise ValueError("Repair invalid activity evidence before appending")
    prior = next((e for e in events if e["event_id"] == event["event_id"]), None)
    if prior:
        if prior != event:
            raise ValueError("Conflicting activity identity; original evidence preserved")
        return {"status": "unchanged", "event_id": event["event_id"]}
    if (event["disposition"] == "no_change" and not event["verified_outcome"]
            and re.search(r"merge|integration", event["phase"], re.I)):
        return {"status": "unchanged", "event_id": event["event_id"]}
    with path.open("a", encoding="utf-8") as stream:
        stream.write("\n## Activity Update\n\n```json\n" + json.dumps(event, ensure_ascii=False, sort_keys=True) + "\n```\n")
    return {"status": "recorded", "event_id": event["event_id"]}
