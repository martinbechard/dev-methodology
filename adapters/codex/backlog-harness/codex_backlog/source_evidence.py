"""Provider-neutral measurement coverage and compatibility delegations."""
from .file_provider_evidence import event_time as event_time


def project_source(repository, item, items, observed_at):
    from .work_item_provider import configured_provider
    return configured_provider(repository).source_evidence(item, items, observed_at)


def artifact_detail(snapshot, reference, item_id, repository, public):
    from .work_item_provider import configured_provider
    return configured_provider(repository).artifact_detail(snapshot, reference, item_id, public)


def measurement_coverage(raw, item_id, state_dirs):
    """Explain only observed exclusions; never guess why absent receipts are missing."""
    rows = [row for row in raw.get('executions', []) if row.get('item_id') == item_id]
    qualifying = [row for row in rows if row.get('source_repository_match') is True and row.get('fixture') is False and row.get('evidence_kind') == 'live']
    notes = []
    if not state_dirs:
        notes.append('No folders are configured for execution records.')
    if any(row.get('source_repository_match') is not True or row.get('evidence_kind') != 'live' or row.get('fixture') is None for row in rows):
        notes.append('Some records were excluded because we could not confirm they belong to this repository and came from real work rather than test data.')
    if any(row.get('fixture') is True for row in rows):
        notes.append('Test data is excluded.')
    if any(row.get('usage', {}).get('input_tokens') is None or row.get('usage', {}).get('output_tokens') is None for row in qualifying):
        notes.append('Some matching execution records have no token counts. Usage totals include only the available measurements.')
    if raw.get('history', {}).get('truncated'):
        notes.append('Older work item history was omitted.')
    for issue in raw.get('coverage', {}).get('issues', []):
        if issue.get('item_id') != item_id and item_id not in issue.get('affected_items', []):
            continue
        if issue.get('code') in {'outside_time_window', 'out_of_window'}:
            notes.append('Some records for this item fall outside the configured time range.')
        elif issue.get('code') in {'incomplete_history', 'history_unavailable'}:
            notes.append('Some history for this item is missing or could not be read.')
    return {"qualifying_receipts": len(qualifying), "scope": "Includes records from the configured sources that match this repository and work item and come from real work, not tests.",
            "window": "Includes all collected execution records for this item. Chart date filters do not change this view.",
            "configured_window": raw.get("coverage", {}).get("window"),
            "history_limit": raw.get('history', {}).get('limit'), "notes": notes}
