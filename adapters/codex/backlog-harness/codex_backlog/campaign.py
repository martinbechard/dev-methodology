"""Codex makes queue decisions; LangGraph executes validated, durable actions."""
from contextlib import contextmanager
from dataclasses import replace
import json
from pathlib import Path
import sqlite3
from typing import TypedDict
from urllib.parse import quote

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from .contracts import ItemRequest, RoleRequest
from .graph import BacklogGraph
from .workspace import Workspaces, component, exclusive_lock, git


DECISION_SCHEMA = {
    'type': 'object', 'properties': {
        'action': {'type': 'string', 'enum': ['dispatch', 'enter_solo', 'recover', 'exit_solo', 'resume_existing', 'wait', 'finish']},
        'item_ids': {'type': 'array', 'items': {'type': 'string'}},
        'reason': {'type': 'string'},
    }, 'required': ['action', 'item_ids', 'reason'], 'additionalProperties': False,
}


class CampaignState(TypedDict, total=False):
    run_id: str
    items: list[dict]
    step: int
    observation: dict
    decision: dict
    results: list[dict]
    feedback: str
    error: str
    pending: dict
    verdict: str


class CampaignGraph:
    """A foreground coordinator loop, never a replacement authoritative queue."""
    def __init__(self, config, ledger, worker, project, *, integration_test_callback=None, scheduling_result_path=None, scheduling_observer=None):
        self.config, self.ledger, self.worker, self.project = config, ledger, worker, project
        self.workspaces = Workspaces(config)
        self.integration_test_callback = integration_test_callback
        self.scheduling_observer = scheduling_observer
        self.scheduling_result_path = Path(scheduling_result_path) if scheduling_result_path else config.state_dir / "scheduling" / "current.json"

    def _op(self, state, name):
        return f'{quote(state["run_id"], safe="")}/coordinator/{state["step"]}/{name}'

    def _guard(self, node):
        def guarded(state):
            try:
                self.ledger.check_halt()
                return node(state)
            except Exception as exc:
                return {'error': f'{type(exc).__name__}: {exc}'}
        return guarded

    def _observe(self, state):
        observation = self.project.observe_mode()
        # The provider owns these facts. Checkpoint copies are only the input to
        # this decision; every action validates a new authoritative observation.
        return {'observation': observation, 'error': ''}

    def _decide(self, state):
        if state['step'] >= self.project.authority.get('max_decisions', 32):
            return {'decision': {'action': 'wait', 'item_ids': [], 'reason': 'Bounded coordinator decision limit reached'}}
        head = git(self.config.source_repo, 'rev-parse', 'HEAD').stdout.strip()
        op = self._op(state, 'snapshot')
        snapshot = self.ledger.perform(op, {'head': head}, lambda: {
            'workspace': str(self.workspaces.clone(self.config.source_repo,
                self.config.state_dir / 'coordinator' / component(op), head))})
        workspace = Path(snapshot['workspace'])
        self.workspaces.assert_frozen(workspace, head)
        observed = state['observation']
        relevant = {item['item_id'] for item in state['items']}
        facts = dict(observed)
        facts['snapshot'] = {key: value for key, value in observed['snapshot'].items() if key not in {'items', 'archive_debt'}}
        facts['snapshot']['items'] = [record for record in observed['snapshot']['items']
                                     if record['active'] or record['item_id'] in relevant or record.get('crisis_epochs')]
        if self.scheduling_observer is not None and not observed.get('epoch'):
            from .scheduling import evaluate_decisions
            shared, _ = evaluate_decisions(self.config.source_repo, observed['snapshot']['items'], self.scheduling_observer())
            facts['shared_scheduling_result'] = shared
        prompt = (
            'You are the Dev Backlog Coordinator, Northstar. You make the backlog scheduling and recovery decisions.\n'
            'Use the authoritative provider files in this read-only checkout and these fresh observations. '
            'Return one structured action; do not edit files or run workers yourself.\n'
            'dispatch: use exactly shared_scheduling_result.next_batch in its recorded order; do not independently select or reorder items. Its operation actions distinguish read-only assessment, preserved resumption and new implementation. If it is absent or empty, wait with the actual reason. '
            'enter_solo: declare a supported observed blockage with selected members; or adopt an existing legacy epoch using its bound original reset evidence (item_ids may be empty for adoption). Never repeat the legacy reset. '
            'recover: select exactly one authorized crisis member, preserving its canonical execution and candidate. '
            'exit_solo: use the normal route only after every member is Awaiting acceptance after verified delivery, Completed, historically Accepted, Abandoned, or Superseded, no active Blocked item or mutator remains, '
            'all crisis changes are committed, and required combined checks have conclusive dispositions. '
            'A configured conditional exit is a separate user-authorized route. Select it only when its complete ordered attempt window ends in three distinct verified deliveries, '
            'its exact unresolved-member report is current, and no active or uncertain mutator remains. The harness validates every bound receipt again under the provider lock. '
            'resume_existing: only during an active recovery epoch or explicit nonordinary resumption authority, request the host to resume one preserved canonical desktop task. '
            'wait: one specific decision or unavailable runtime operation prevents progress. '
            'finish: all selected work is terminal and no active recovery remains.\n'
            'Blockage criteria: five active Blocked items; all active work Blocked; three Blocked items sharing the same preventing cause; '
            'or a nonempty actionable backlog with 60 minutes without completion, abandonment, or delivery/passing verification from Starting/Running work. '
            'Do not invent missing timestamps. User Action Required, Waiting, Holding, Future Ideas, terminal and archived items do not count as active work.\n'
            'Declared recovery drains and preserves other executions, resets claims exactly once, then performs ZERO claim operations until lawful exit. '
            'Ordinary Ready work remains excluded during recovery. Never replace a preserved desktop task with a CLI session. '
            'Ordinary preserved resumption must use dispatch with the exact shared_scheduling_result.next_batch and its resume operation; never independently select another task. '
            'A runtime timeout is uncertainty, not permission to retry.\n'
            f'Permitted actions for this activation: {json.dumps(self.project.authority.get("allowed_actions", list(DECISION_SCHEMA["properties"]["action"]["enum"])))}\n'
            f'Authorized item scopes: {json.dumps(state["items"])}\n'
            f'Observed facts: {json.dumps(facts)}\n'
            f'Last execution results: {json.dumps(state.get("results", []))}\n'
            f'Human or reconciliation feedback: {state.get("feedback", "")}\n')
        request = RoleRequest(self._op(state, 'decision'), 'coordinator', workspace, prompt,
                              self.config.coding_model, self.config.coding_effort, DECISION_SCHEMA)
        with self.project.model_scope(state['run_id']):
            if self.ledger.lookup(request.op_id) is None:
                guard = lambda: self.project.guard_coordinator(state['run_id'])
                guard()
                receipt = self.worker.execute(request, before_go=guard)
            else:
                receipt = self.worker.execute(request)
        self.workspaces.assert_frozen(workspace, head)
        decision = receipt['result']
        if decision['action'] == 'dispatch':
            from .scheduling import evaluate_decisions, publish
            if self.scheduling_observer is None:
                raise ValueError('Ordinary dispatch requires the shared scheduling observer and explicit authority')
            observed = self.project.observe_mode()
            plan, bound = evaluate_decisions(self.config.source_repo, observed['snapshot']['items'], self.scheduling_observer())
            if decision['item_ids'] != plan['next_batch']:
                raise ValueError('Coordinator choice differs from the current durable scheduling decision')
            self.ledger.perform(self._op(state, 'scheduling-result'), {'decision': decision, 'inputs': bound}, lambda: plan)
            publish(plan, self.scheduling_result_path)
            decision = {**decision, 'scheduling_result': plan}
        return {'decision': decision}

    def _scheduling_inputs(self, state, observation):
        from .scheduling import evaluate_decisions
        if self.scheduling_observer is None:
            raise ValueError('Ordinary dispatch requires the shared scheduling observer and explicit authority')
        return evaluate_decisions(self.config.source_repo, observation['snapshot']['items'], self.scheduling_observer())[1]

    def _selected(self, state, observation):
        approved = {item['item_id']: ItemRequest(**item) for item in state['items']}
        records = {record['item_id']: record for record in observation['snapshot']['items']}
        selected = state['decision']['item_ids']
        if len(selected) != len(set(selected)) or any(key not in approved or key not in records for key in selected):
            raise ValueError('Coordinator selection contains an unapproved or missing item')
        result = []
        for key in selected:
            record, item = records[key], approved[key]
            path = self.project._path(record['path'])
            result.append(replace(item, prompt=path.read_text(), provider_path=record['path'], provider_revision=record['revision']))
        return result

    def _execute(self, state):
        decision = state['decision']
        observation = self.project.observe_mode()
        action = decision['action']
        allowed = self.project.authority.get('allowed_actions')
        if allowed is not None and action not in allowed:
            raise ValueError('Coordinator action is outside the current activation scope')
        step = state['step'] + 1
        if action == 'resume_existing':
            if not observation.get('epoch') and self.project.authority.get('allow_nonordinary_resumption') is not True:
                raise ValueError('Ordinary resumption must consume the shared scheduling result')
            selected = decision['item_ids']
            records = [r for r in observation['snapshot']['items'] if r['item_id'] in selected]
            if len(selected) != 1 or len(records) != 1 or len(records[0]['canonical_task_ids']) != 1:
                raise ValueError('Canonical resumption requires one exact provider task identity')
            record = records[0]
            if observation.get('epoch') and record['item_id'] not in observation['recovery'].get('members', []):
                raise ValueError('Canonical resumption is outside the recorded crisis membership')
            if record['stored_state'] not in {'Starting', 'Running', 'Blocked', 'Stalled'}:
                raise ValueError('Canonical execution is not eligible for a resumption decision')
            if observation.get('epoch') and any(r['active'] and r['stored_state'] in {'Starting', 'Running', 'Stalled', 'Awaiting Review'} and r['item_id'] != record['item_id'] for r in observation['snapshot']['items']):
                raise ValueError('Another reserved execution prevents serial canonical resumption')
            return {'step': step, 'verdict': 'interrupted', 'pending': {
                'kind': 'canonical-resumption', 'task_id': record['canonical_task_ids'][0],
                'item_id': record['item_id'], 'provider_path': record['path'],
                'provider_revision': record['revision'], 'epoch': observation.get('epoch'),
                'reason': decision['reason'], 'operation': 'resume_same_task', 'replacement_allowed': False}}
        if action == 'wait':
            return {'step': step, 'pending': {'kind': 'coordinator-decision', 'reason': decision['reason'],
                                            'paused': False, 'mode': observation['mode'], 'epoch': observation.get('epoch')}, 'verdict': 'interrupted'}
        if action == 'finish':
            records = {r['item_id']: r for r in observation['snapshot']['items']}
            if observation.get('epoch') or any(records.get(i['item_id'], {}).get('stored_state') not in {'Awaiting acceptance', 'Completed', 'Accepted', 'Abandoned', 'Superseded'} for i in state['items']):
                raise ValueError('Coordinator finish rejected: unresolved work or recovery remains')
            return {'step': step, 'verdict': 'complete'}
        items = self._selected(state, observation)
        if action == 'enter_solo':
            trigger = observation['trigger']
            if not trigger and observation.get('recovery', {}).get('phase') not in {'legacy', 'declared'}:
                raise ValueError('No observed blockage criterion supports the proposed crisis')
            self.project.declare_crisis(state['run_id'], trigger or {}, items,
                                        {'no_active_mutators': True, 'preserved': True,
                                         'evidence': 'Synchronous item batch returned; ledger is conclusive; model scope joined'})
            return {'step': step}
        if action == 'exit_solo':
            conditional = observation.get('conditional_exit', {})
            if conditional.get('configured') and conditional.get('epoch') == observation.get('epoch'):
                head = git(self.config.source_repo, 'rev-parse', 'HEAD').stdout.strip()
                check_specs = self.project._conditional_check_specs(observation)
                def conditional_checks():
                    path = self.workspaces.clone(
                        self.config.source_repo,
                        self.config.state_dir / 'regression' / component(self._op(state, 'conditional-checks')),
                        head)
                    checks = []
                    for spec in check_specs:
                        check = self.workspaces.test(path, spec['argv'])
                        self.workspaces.assert_frozen(path, head)
                        checks.append({'scope': spec['scope'], 'commit': head, **check})
                    return {'checks': checks}
                checks = self.ledger.perform(
                    self._op(state, 'conditional-checks'),
                    {'head': head, 'checks': check_specs}, conditional_checks)['checks']
                self.project.exit_crisis(state['run_id'], checks)
                return {'step': step}
            head = git(self.config.source_repo, 'rev-parse', 'HEAD').stdout.strip()
            def combined_checks():
                path = self.workspaces.clone(self.config.source_repo,
                                             self.config.state_dir / 'regression' / component(self._op(state, 'checks')), head)
                checks = []
                for item in state['items']:
                    check = self.workspaces.test(path, item['test_argv'])
                    self.workspaces.assert_frozen(path, head)
                    checks.append({'item_id': item['item_id'], 'commit': head, **check})
                return {'checks': checks}
            checks = self.ledger.perform(self._op(state, 'checks'), {'head': head, 'items': state['items']}, combined_checks)['checks']
            self.project.exit_crisis(state['run_id'], checks)
            return {'step': step}
        if action not in {'dispatch', 'recover'} or not items:
            raise ValueError('Coordinator action requires a nonempty item selection')
        if action == 'dispatch':
            from .scheduling import validate_result
            plan = validate_result(decision.get('scheduling_result'), self._scheduling_inputs(state, observation))
            if plan['next_batch'] != decision['item_ids']:
                raise ValueError('Coordinator batch differs from the shared compatible scheduling result')
            from .scheduling import consume
            self.ledger.perform(self._op(state, 'scheduling-consume'), {'result_id': plan['result_id']},
                lambda: consume(plan, self._scheduling_inputs(state, self.project.observe_mode()), self.scheduling_result_path, paused=self.scheduling_observer().get('paused') if self.scheduling_observer else False))
            resumptions = [row for row in plan['dispatch_order'] if row['next_batch'] and row.get('action') in {'resume', 'assess'}]
            if resumptions:
                return {'step': step, 'verdict': 'interrupted', 'pending': {
                    'kind': 'coordinator-operations', 'result_id': plan['result_id'],
                    'operations': [{k: row.get(k) for k in ('item_id', 'action', 'execution_id', 'remaining_gate', 'execution_slots', 'allow_new_attempt')} for row in plan['dispatch_order'] if row['next_batch']],
                    'replacement_allowed': False}}
            if observation.get('epoch') or observation.get('trigger'):
                raise ValueError('Ordinary dispatch is prohibited while a blockage requires recovery')
            if len(items) > observation['capacity']:
                raise ValueError('Coordinator selection exceeds effective capacity')
        else:
            if not observation.get('epoch') or len(items) != 1:
                raise ValueError('Recovery requires exactly one member of an active crisis')
            limit = self.project.authority.get('max_recovery_attempts', 2)
            prior = [r for r in state.get('results', []) if r.get('recovery_item') == items[0].item_id]
            if len(prior) >= limit:
                raise ValueError('Bounded recovery attempts exhausted; a new Coordinator disposition is required')
            items = [self.project.begin_recovery(state['run_id'] + f'/recovery/{state["step"]}', items[0])]
        execution_id = state['run_id'] + f'/execution/{state["step"]}'
        graph = BacklogGraph(self.config, self.ledger, self.worker, self.project,
                             integration_test_callback=self.integration_test_callback)
        results = graph.run(execution_id, items)
        record = {'execution_id': execution_id, 'items': [i.item_id for i in items], 'results': results}
        if action == 'recover':
            record['recovery_item'] = items[0].item_id
        all_results = [*state.get('results', []), record]
        interrupted = [r for r in results if r['verdict'] == 'interrupted']
        if interrupted:
            return {'step': step, 'results': all_results, 'verdict': 'interrupted',
                    'pending': {'kind': 'item-interrupt', 'execution_id': execution_id, 'items': interrupted}}
        return {'step': step, 'results': all_results, 'verdict': ''}

    def _pause(self, state):
        pending = state.get('pending') or {'kind': 'reconciliation', 'reason': state.get('error'), 'automatic_retry': False}
        answer = interrupt(pending)
        results = state.get('results', [])
        if pending['kind'] == 'item-interrupt':
            responses = answer.get('item_answers', {}) if isinstance(answer, dict) else {}
            graph = BacklogGraph(self.config, self.ledger, self.worker, self.project,
                                 integration_test_callback=self.integration_test_callback)
            resumed = {}
            for item in pending['items']:
                item_id = item['item']['item_id']
                current = graph.status(pending['execution_id'], item_id)
                if current['verdict'] == 'interrupted':
                    if item_id not in responses:
                        raise ValueError('Provide item_answers for each interrupted item; no replacement execution is allowed')
                    current = graph.resume(pending['execution_id'], item_id, responses[item_id])
                resumed[item_id] = current
            results = [{**record, 'results': [resumed.get(item['item']['item_id'], item) for item in record['results']]}
                       if record['execution_id'] == pending['execution_id'] else record for record in results]
            still_pending = [item for item in resumed.values() if item['verdict'] == 'interrupted']
            if still_pending:
                return {'results': results, 'pending': {**pending, 'items': still_pending}, 'verdict': 'interrupted'}
        return {'results': results, 'feedback': json.dumps(answer), 'error': '', 'pending': {}, 'verdict': '', 'step': state['step'] + 1}

    def _build(self, saver):
        graph = StateGraph(CampaignState)
        for name in ('observe', 'decide', 'execute'):
            graph.add_node(name, self._guard(getattr(self, '_' + name)))
        graph.add_node('pause', self._pause)
        graph.add_edge(START, 'observe')
        graph.add_conditional_edges('observe', lambda s: 'pause' if s.get('error') else 'decide')
        graph.add_conditional_edges('decide', lambda s: 'pause' if s.get('error') else 'execute')
        graph.add_conditional_edges('execute', lambda s: 'pause' if s.get('error') or s.get('verdict') == 'interrupted' else (END if s.get('verdict') == 'complete' else 'observe'))
        graph.add_conditional_edges('pause', lambda s: 'pause' if s.get('verdict') == 'interrupted' else 'observe')
        return graph.compile(checkpointer=saver)

    @contextmanager
    def _controller(self):
        self.config.state_dir.mkdir(parents=True, exist_ok=True)
        with exclusive_lock(self.config.state_dir / 'campaign.lock', blocking=False):
            connection = sqlite3.connect(self.config.state_dir / 'campaign.sqlite', check_same_thread=False)
            try:
                yield self._build(SqliteSaver(connection))
            finally:
                connection.close()

    def _config(self, run_id):
        return {'configurable': {'thread_id': json.dumps(['campaign', run_id])}, 'recursion_limit': 1000}

    @staticmethod
    def _output(snapshot):
        return {**snapshot.values, 'verdict': 'interrupted' if snapshot.interrupts else snapshot.values.get('verdict', 'blocked'),
                'interrupts': [entry.value for entry in snapshot.interrupts]}

    def run(self, run_id, items):
        with self._controller() as graph:
            self.ledger.perform(f'{quote(run_id, safe="")}/campaign/initialize',
                                {'items': [i.to_dict() for i in items], 'config': BacklogGraph(self.config, self.ledger, self.worker, self.project)._configuration()},
                                lambda: {'config': BacklogGraph(self.config, self.ledger, self.worker, self.project)._configuration()})
            config = self._config(run_id)
            snapshot = graph.get_state(config)
            if not snapshot.interrupts and (not snapshot.values or snapshot.next):
                graph.invoke(None if snapshot.values else {'run_id': run_id, 'items': [i.to_dict() for i in items], 'step': 0, 'results': []}, config, durability='sync')
            return self._output(graph.get_state(config))

    def resume(self, run_id, answer):
        with self._controller() as graph:
            receipt = self.ledger.lookup(f'{quote(run_id, safe="")}/campaign/initialize')
            current = BacklogGraph(self.config, self.ledger, self.worker, self.project)._configuration()
            if not receipt or receipt['config'] != current:
                raise ValueError('Resume must use the original campaign configuration')
            config = self._config(run_id)
            if not graph.get_state(config).interrupts:
                raise ValueError('Campaign has no pending interrupt')
            graph.invoke(Command(resume=answer), config, durability='sync')
            return self._output(graph.get_state(config))

    def status(self, run_id):
        with self._controller() as graph:
            return self._output(graph.get_state(self._config(run_id)))
