"""Observable recovery criteria and validation; a Codex Coordinator decides actions."""
from collections import Counter
from datetime import datetime, timezone

TERMINAL = {'Awaiting acceptance', 'Completed', 'Accepted', 'Abandoned', 'Superseded'}
MUTATING = {'Starting', 'Running', 'Stalled', 'Awaiting Review'}
ACTIVE = {'Ready', 'Starting', 'Running', 'Stalled', 'Awaiting Review', 'Blocked'}


class RecoveryPolicy:
    ACKNOWLEDGED_FIELDS = (
        'item_id', 'path', 'revision', 'stored_state', 'effective_state',
        'preventing_cause', 'canonical_task_ids',
    )

    @classmethod
    def _acknowledged(cls, record: dict, acknowledgments: list[dict]) -> bool:
        return any(all(record.get(field) == acknowledgment.get(field)
                       for field in cls.ACKNOWLEDGED_FIELDS)
                   for acknowledgment in acknowledgments)

    @staticmethod
    def _conclusive_checks(checks: list[dict]) -> bool:
        return bool(checks) and all(
            type(check.get('returncode')) is int
            and (not check['returncode'] or check.get('disposition'))
            for check in checks
        )

    @classmethod
    def trigger(cls, snapshot: dict, now: datetime | None = None,
                acknowledgments: list[dict] | None = None) -> dict | None:
        acknowledgments = acknowledgments or []
        active = [r for r in snapshot['items']
                  if r['active'] and r['effective_state'] in ACTIVE
                  and not cls._acknowledged(r, acknowledgments)]
        blocked = [r for r in active if r.get('stored_state', r['effective_state']) == 'Blocked']
        causes = Counter(r.get('preventing_cause') for r in blocked if r.get('preventing_cause'))
        criteria = []
        if len(blocked) >= 5:
            criteria.append('five-blocked')
        if active and len(blocked) == len(active):
            criteria.append('all-active-blocked')
        if any(count >= 3 for count in causes.values()):
            criteria.append('three-same-cause')
        # Absence of timestamps is unknown, never an invented inactivity interval.
        progress = snapshot.get('last_verified_progress_at')
        if active and progress:
            observed = datetime.fromisoformat(progress.replace('Z', '+00:00'))
            if observed.tzinfo and ((now or datetime.now(timezone.utc)) - observed).total_seconds() >= 3600:
                criteria.append('sixty-minutes-no-verified-progress')
        return {'criteria': criteria, 'blocked_items': [r['item_id'] for r in blocked], 'active_count': len(active)} if criteria else None

    @classmethod
    def validate_exit(cls, snapshot: dict, recovery: dict, checks: list[dict],
                      conditional: dict | None = None) -> None:
        records = {r['item_id']: r for r in snapshot['items']}
        if conditional is not None:
            if any(r['active'] and r['stored_state'] in MUTATING for r in records.values()):
                raise ValueError('Active or uncertain mutators prevent conditional crisis exit')
            unresolved = [records[item_id] for item_id in recovery.get('members', [])
                          if item_id in records and records[item_id].get('stored_state') not in TERMINAL]
            blocked = [record for record in unresolved
                       if record.get('active') and record.get('stored_state') == 'Blocked'
                       and record.get('effective_state') == 'Blocked']
            acknowledgments = conditional.get('acknowledged_records', [])
            if ({record['item_id'] for record in blocked}
                    != {record.get('item_id') for record in acknowledgments}
                    or any(not cls._acknowledged(record, acknowledgments) for record in blocked)):
                raise ValueError('Conditional acknowledgments must exactly cover active Blocked crisis members')
            if not cls._conclusive_checks(checks):
                raise ValueError('Conditional checks require conclusive results and failure dispositions')
            return
        if not recovery.get('members') or any(records.get(i, {}).get('stored_state') not in TERMINAL for i in recovery['members']):
            raise ValueError('Every crisis member must be terminal')
        if any(r['active'] and (r.get('stored_state', r['effective_state']) == 'Blocked' or r['stored_state'] in MUTATING) for r in records.values()):
            raise ValueError('Blocked items or active mutators prevent crisis exit')
        if not cls._conclusive_checks(checks):
            raise ValueError('Combined checks require conclusive results and failure dispositions')
