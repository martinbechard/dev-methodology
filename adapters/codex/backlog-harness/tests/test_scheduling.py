"""Shared plan admission and display exercise the same exact inputs."""
import copy
import tempfile
import unittest
from pathlib import Path
from codex_backlog.scheduling import inputs, author_result, validate_result, consume, queue_projection, publish, evaluate_decisions

class SchedulingTests(unittest.TestCase):
    def setUp(self):
        self.items = [{'item_id': x, 'revision': x+'1', 'stored_state': 'Ready', 'eligible': True, 'dependencies': [], 'created_at': '2026-01-01', 'priority': 'High'} for x in 'abc']
        self.scheduling = {'paused': False, 'mode': 'MULTITASK', 'epoch': None, 'concurrency': 2, 'invocation_limit': 2, 'resource_status': 'observed', 'reservations': [], 'authority': [dict(item_id=x,provider_revision=x+'1',allowed_paths=['same.py' if x in 'ab' else 'other.py'],attempts_used=0,max_attempts=2) for x in 'abc']}
        self.bound = inputs('/tmp/example', self.items, self.scheduling)
        self.order = [{'item_id': x, 'why': 'Coordinator selected '+x} for x in 'abc']
    def test_same_order_batch_later_compatible_filler(self):
        result = author_result(self.bound, self.order, producer='coordinator', now=100)
        self.assertEqual(result['next_batch'], ['a','c'])
        self.assertEqual([r['position'] for r in result['dispatch_order']], [1,2,3])
        self.assertEqual(validate_result(result,self.bound,now=101),result)
    def test_stale_priority_creation_revision_and_reservations(self):
        result = author_result(self.bound,self.order,producer='coordinator',now=100)
        for field in ('revision','priority','created_at'):
            changed=copy.deepcopy(self.bound); changed['items'][0][field]='changed'
            with self.assertRaises(ValueError): validate_result(result,changed,now=101)
        changed=copy.deepcopy(self.bound); changed['reservations']=[{'claim_id':'new'}]
        with self.assertRaises(ValueError): validate_result(result,changed,now=101)
        with self.assertRaises(ValueError): validate_result(result,self.bound,now=401)
    def test_paused_and_one_use(self):
        result=author_result(self.bound,self.order,producer='coordinator',now=100)
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'current.json'
            publish(result,path)
            with self.assertRaises(ValueError): consume(result,self.bound,path,paused=True,now=101)
            self.assertEqual(consume(result,self.bound,path,paused=False,now=101)['next_batch'],['a','c'])
            with self.assertRaises(FileExistsError): consume(result,self.bound,path,paused=False,now=101)
    def test_unknown_and_attempt_exclusion(self):
        changed=copy.deepcopy(self.bound); changed['reservation_status']='unknown'
        with self.assertRaises(ValueError): author_result(changed,self.order,producer='coordinator')
        changed=copy.deepcopy(self.bound); changed['authority'][0]['attempts_used']=None
        with self.assertRaises(ValueError): author_result(changed,self.order,producer='coordinator')
    def test_no_result_no_order(self):
        projected=queue_projection('/tmp/example',self.items,self.scheduling)
        self.assertFalse(projected['order_available']);self.assertEqual(projected['dispatch_order'],[])
        self.assertEqual(projected['eligible_unranked'],['a','b','c'])
    def test_work_reservations_only_occupy_slots(self):
        self.scheduling['reservations']=[{'claim_id':'service','resources':['port:8767']},{'claim_id':'work','work_item_id':'elsewhere','activity':'work'}]
        projection=queue_projection('/tmp/example',self.items,self.scheduling)
        self.assertEqual(projection['slots']['occupied'],1)
    def test_reserved_paths_broad_and_named_resources_excluded_before_rank(self):
        for reservation in ({'claim_id':'r','files':['same.py']}, {'claim_id':'r','project_files':True}, {'claim_id':'r','resources':['model:shared']}):
            bound=copy.deepcopy(self.bound)
            bound['authority'][0]['resources']=['model:shared']
            bound['reservations']=[reservation]
            with self.assertRaises(ValueError): author_result(bound,self.order,producer='coordinator')
    def test_invalid_scopes_and_paused_identity(self):
        for scope in ('/tmp/source','../source','a/../b',''):
            bound=copy.deepcopy(self.bound);bound['authority'][0]['allowed_paths']=[scope]
            with self.assertRaises(ValueError): author_result(bound,self.order,producer='coordinator')
        result=author_result(self.bound,self.order,producer='coordinator',now=100)
        bound=copy.deepcopy(self.bound);bound['paused']=True
        with self.assertRaises(ValueError): validate_result(result,bound,now=101)
    def test_terminal_not_waiting_consumed_no_order(self):
        for state in ('Abandoned', 'Accepted'):
            self.items[0].update(stored_state=state,eligible=False)
            projection=queue_projection('/tmp/example',self.items,self.scheduling)
            self.assertNotIn('a',[r['item_id'] for r in projection['waiting']])
        self.scheduling['result']=author_result(inputs('/tmp/example',self.items,self.scheduling),self.order[1:],producer='coordinator')
        self.scheduling['consumed']=True
        self.assertFalse(queue_projection('/tmp/example',self.items,self.scheduling)['order_available'])
    def test_durable_refresh_and_dispatch_share_result(self):
        from codex_backlog.campaign import CampaignGraph
        from types import SimpleNamespace
        import time
        choices=[{**r,'action':'new','why':'Coordinator order'} for r in self.scheduling['authority']]
        self.scheduling['decisions']={'schema_version':1,'producer':'coordinator','decided_at':'2026-01-01T00:00:00Z','decisions':choices}
        first,bound=evaluate_decisions('/tmp/example',self.items,self.scheduling)
        again,_=evaluate_decisions('/tmp/example',self.items,self.scheduling)
        self.assertEqual(first,again)
        self.assertEqual(validate_result(first,bound,now=time.time()+10000),first)
        projection=queue_projection('/tmp/example',self.items,self.scheduling)
        self.assertEqual(projection['result_id'],first['result_id'])
        graph=object.__new__(CampaignGraph);graph.config=SimpleNamespace(source_repo='/tmp/example');graph.scheduling_observer=lambda:self.scheduling
        self.assertEqual(graph._scheduling_inputs({}, {'snapshot':{'items':self.items}}),bound)
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'current.json';publish(first,path)
            self.assertEqual(consume(first,bound,path,paused=False)['next_batch'],first['next_batch'])
        self.items[0]['revision']='changed'
        changed,_=evaluate_decisions('/tmp/example',self.items,self.scheduling)
        self.assertNotEqual(changed['result_id'],first['result_id'])
        self.assertNotIn('a',changed['next_batch'])
        self.assertEqual(changed['dispatch_order'][0]['position'],1)

    def test_solo_capacity_is_one_even_with_parallel_configuration(self):
        self.bound['mode']='SOLO'
        result=author_result(self.bound,self.order,producer='coordinator')
        self.assertEqual(result['next_batch'],['a'])
        self.assertEqual(result['slots']['limit'],1)

    def test_pause_mismatch_and_malformed_authority_fail_closed(self):
        result=author_result(self.bound,self.order,producer='coordinator',now=100)
        paused=copy.deepcopy(self.bound);paused['paused']=True
        planned=author_result(paused,self.order,producer='coordinator',now=100)
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'current.json';publish(planned,path)
            with self.assertRaises(ValueError): consume(planned,paused,path,paused=False,now=101)
        for value in (None, 'invalid', [{"item_id":"a"},{"item_id":"a"}]):
            config=copy.deepcopy(self.scheduling);config['authority']=value
            projected=queue_projection('/tmp/example',self.items,config)
            self.assertFalse(projected['order_available'])
            self.assertEqual(projected['eligible_unranked'],['a','b','c'])
    def test_traceable_pair_and_waiting_actions(self):
        result=author_result(self.bound,self.order,producer='coordinator')
        self.assertIn('a: same.py',result['dispatch_order'][1]['resource_conflicts'][0])
        self.items[0].update(eligible=False,dependencies=['required-item'])
        projected=queue_projection('/tmp/example',self.items,self.scheduling)
        waiting=next(r for r in projected['waiting'] if r['item_id']=='a')
        self.assertIn('Complete or resolve required-item',waiting['next_action'])
        self.assertNotIn('a',projected['eligible_unranked'])

    def test_waiting_uses_no_capacity_retry_or_dispatch_position(self):
        self.items[0].update(stored_state='Waiting', effective_state='Waiting', eligible=False,
                             dependencies=['required-item'],
                             dependency_reason='Waiting for unfinished prerequisites: required-item',
                             dependency_next_action='Wait until every dependency is authoritatively Completed.')

        projected=queue_projection('/tmp/example',self.items,self.scheduling)

        waiting=next(row for row in projected['waiting'] if row['item_id']=='a')
        self.assertEqual(waiting['next_action'],'Wait until every dependency is authoritatively Completed.')
        self.assertNotIn('a',projected['eligible_unranked'])
        self.assertNotIn('a',[row['item_id'] for row in projected['running']])
        self.assertEqual(projected['slots']['occupied'],0)

    def test_actual_claim_incarnation_id_invalidates_plan(self):
        self.scheduling['reservations']=[{'claim_id':'service','incarnation_id':'first','resources':['port:8767']}]
        bound=inputs('/tmp/example',self.items,self.scheduling)
        plan=author_result(bound,self.order,producer='coordinator')
        self.scheduling['reservations'][0]['incarnation_id']='second'
        with self.assertRaises(ValueError): validate_result(plan,inputs('/tmp/example',self.items,self.scheduling))

    def test_campaign_dispatch_without_shared_observer_fails_closed(self):
        from codex_backlog.campaign import CampaignGraph
        graph=object.__new__(CampaignGraph);graph.scheduling_observer=None
        with self.assertRaisesRegex(ValueError,'shared scheduling observer'):
            graph._scheduling_inputs({}, {})

    def test_superseded_plan_cannot_be_consumed(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'current.json'
            old=author_result(self.bound,self.order,producer='coordinator',now=100)
            new=author_result(self.bound,self.order[:1],producer='coordinator',now=101)
            publish(old,path);publish(new,path)
            with self.assertRaisesRegex(ValueError,'superseded'):
                consume(old,self.bound,path,paused=False,now=102)
            self.assertEqual(consume(new,self.bound,path,paused=False,now=102)['next_batch'],['a'])

    def test_resume_exhausted_requires_exact_identity_and_no_new_attempt(self):
        self.items[0]['canonical_execution_id']='preserved/a'
        choice={**self.scheduling['authority'][0], 'action':'resume','why':'Finish accepted candidate proof',
                'execution_id':'preserved/a','remaining_gate':'browser proof','allow_new_attempt':False,'attempts_used':3,'max_attempts':2}
        self.scheduling['decisions']={'schema_version':1,'producer':'coordinator','decided_at':'2026-01-01T00:00:00Z','decisions':[choice]}
        result,_=evaluate_decisions('/tmp/example',self.items,self.scheduling)
        self.assertEqual(result['next_batch'],['a'])
        choice['execution_id']='wrong'
        self.assertEqual(evaluate_decisions('/tmp/example',self.items,self.scheduling)[0]['next_batch'],[])
        choice['execution_id']='preserved/a';choice['allow_new_attempt']=True
        self.assertEqual(evaluate_decisions('/tmp/example',self.items,self.scheduling)[0]['next_batch'],[])

    def test_unknown_attempts_only_allow_explicit_read_only_assessment(self):
        choice={**self.scheduling['authority'][0], 'action':'assess','why':'Reconcile current requirements',
                'remaining_gate':'Read source and history; return admission decision', 'allow_new_attempt':False,
                'attempts_used':None,'max_attempts':None}
        self.scheduling['decisions']={'schema_version':1,'producer':'coordinator','decided_at':'2026-01-01T00:00:00Z','decisions':[choice]}
        result,bound=evaluate_decisions('/tmp/example',self.items,self.scheduling)
        self.assertEqual(result['next_batch'],['a'])
        self.assertEqual(result['dispatch_order'][0]['action'],'assess')
        mutated=copy.deepcopy(result);mutated['dispatch_order'][0]['action']='new'
        from codex_backlog.scheduling import digest
        mutated.pop('result_id');mutated['result_id']=digest(mutated)
        with self.assertRaises(ValueError):validate_result(mutated,bound)
        choice['action']='new'
        self.assertEqual(evaluate_decisions('/tmp/example',self.items,self.scheduling)[0]['next_batch'],[])
        choice['action']='assess';choice['allowed_paths']=['../bad']
        self.assertEqual(evaluate_decisions('/tmp/example',self.items,self.scheduling)[0]['next_batch'],[])

    def test_assessment_does_not_consume_execution_slots(self):
        self.scheduling['concurrency']=1
        self.scheduling['reservations']=[{'claim_id':'other','work_item_id':'busy','activity':'work'}]
        self.scheduling['decisions']={'schema_version':1,'producer':'coordinator','decided_at':'2026-01-01',
            'decisions':[{**self.scheduling['authority'][0],'action':'assess','why':'Read source','remaining_gate':'Scope reconciliation','allow_new_attempt':False,'attempts_used':None,'max_attempts':None}]}
        result,_=evaluate_decisions('/tmp/example',self.items,self.scheduling)
        self.assertEqual(result['slots']['available'],0)
        self.assertEqual(result['next_batch'],['a'])
        self.assertEqual(result['dispatch_order'][0]['execution_slots'],0)

    def test_example_canonical_identity_is_not_own_execution(self):
        from codex_backlog.provider import _own_execution_text
        text='# Work item\n## Context\n### Completed-item example\nCanonical Task: unrelated\n## Execution\nCanonical Task: actual'
        self.assertNotIn('unrelated',_own_execution_text(text))
        self.assertIn('actual',_own_execution_text(text))

    def test_campaign_assessment_executes_only_coordinator_handoff(self):
        from codex_backlog.campaign import CampaignGraph
        from types import SimpleNamespace
        choice={**self.scheduling['authority'][0],'action':'assess','why':'Read source',
                'remaining_gate':'Scope reconciliation','allow_new_attempt':False,'attempts_used':None,'max_attempts':None}
        self.scheduling['decisions']={'schema_version':1,'producer':'coordinator','decided_at':'2026-01-01','decisions':[choice]}
        result,_=evaluate_decisions('/tmp/example',self.items,self.scheduling)
        with tempfile.TemporaryDirectory() as tmp:
            graph=object.__new__(CampaignGraph)
            graph.config=SimpleNamespace(source_repo='/tmp/example')
            graph.scheduling_observer=lambda:self.scheduling
            graph.scheduling_result_path=Path(tmp)/'current.json';publish(result,graph.scheduling_result_path)
            graph.project=SimpleNamespace(authority={},observe_mode=lambda:{'snapshot':{'items':self.items},'mode':'MULTITASK','epoch':None,'capacity':2})
            graph.ledger=SimpleNamespace(perform=lambda op, intent, action:action())
            graph._selected=lambda state, observation:[SimpleNamespace(item_id='a')]
            response=graph._execute({'run_id':'test','step':0,'decision':{'action':'dispatch','item_ids':['a'],'scheduling_result':result}})
            self.assertEqual(response['pending']['kind'],'coordinator-operations')
            operation=response['pending']['operations'][0]
            self.assertEqual(operation['action'],'assess')
            self.assertFalse(operation['allow_new_attempt'])
            self.assertEqual(operation['execution_slots'],0)

    def test_examples_in_item_title_preserve_own_execution(self):
        from codex_backlog.provider import _own_execution_text
        text='# Align Agent Skill Specialization Examples\n## Lifecycle\nCanonical Task: 019ffca1-15fa-7940-a0cb-e0a51da36aae'
        self.assertIn('019ffca1-15fa-7940-a0cb-e0a51da36aae',_own_execution_text(text))

    def test_assessments_share_read_paths_without_fake_conflict(self):
        self.scheduling['invocation_limit']=1
        choices=[{**r,'action':'assess','why':'Read','remaining_gate':'Review scope','allow_new_attempt':False,'attempts_used':None,'max_attempts':None} for r in self.scheduling['authority'][:2]]
        self.scheduling['decisions']={'schema_version':1,'producer':'coordinator','decided_at':'2026-01-01','decisions':choices}
        result,_=evaluate_decisions('/tmp/example',self.items,self.scheduling)
        self.assertEqual(result['dispatch_order'][1]['resource_conflicts'],[])
        self.assertEqual(result['dispatch_order'][1]['batch_reason'],'Invocation limit reached')
    def test_campaign_prompt_uses_shared_override_not_default_item_order(self):
        from codex_backlog.campaign import CampaignGraph
        from types import SimpleNamespace
        from unittest.mock import patch
        from contextlib import nullcontext
        import json
        choices=[{**r,'action':'new','why':'Explicit override'} for r in self.scheduling['authority']]
        self.scheduling['decisions']={'schema_version':1,'producer':'coordinator','decided_at':'2026-01-01','decisions':choices}
        for item in self.items:item['active']=True
        observation={'snapshot':{'items':self.items},'epoch':None}
        with tempfile.TemporaryDirectory() as tmp:
            graph=object.__new__(CampaignGraph);graph.config=SimpleNamespace(source_repo='/tmp/example',state_dir=Path(tmp),coding_model='fixture',coding_effort='low')
            graph.scheduling_observer=lambda:self.scheduling;graph.scheduling_result_path=Path(tmp)/'current.json'
            graph.project=SimpleNamespace(authority={},observe_mode=lambda:observation,model_scope=lambda run:nullcontext(),guard_coordinator=lambda run:None)
            graph.workspaces=SimpleNamespace(clone=lambda *args:tmp,assert_frozen=lambda *args:None)
            graph.ledger=SimpleNamespace(perform=lambda op,intent,action:action(),lookup=lambda op:None)
            def execute(request, **kwargs):
                facts=json.loads(request.prompt.split('Observed facts: ')[1].split('\nLast execution results:')[0])
                shared=facts['shared_scheduling_result']
                self.assertEqual(shared['next_batch'],['a','c'])
                return {'result':{'action':'dispatch','item_ids':shared['next_batch'],'reason':'Shared explicit override'}}
            graph.worker=SimpleNamespace(execute=execute)
            with patch('codex_backlog.campaign.git',return_value=SimpleNamespace(stdout='head')):
                result=graph._decide({'step':0,'run_id':'fixture','items':[{'item_id':x} for x in 'cba'],'observation':observation})
            self.assertEqual(result['decision']['item_ids'],['a','c'])

    def test_latest_dated_execution_cause_matches_current_state(self):
        from codex_backlog.provider import _execution_context
        events=[{'recorded_at':'2026-01-01T00:00:00Z','transition':'Running -> Blocked','preventing_cause':'old'},
                {'recorded_at':'2026-01-02T00:00:00Z','transition':'Blocked -> Running'},
                {'recorded_at':'2026-01-03T00:00:00Z','transition':'Running -> Blocked','preventing_cause':'current'}]
        self.assertEqual(_execution_context(events,'Blocked')['preventing_cause'],'current')
        self.assertIsNone(_execution_context(events,'Ready'))
        self.assertIsNone(_execution_context([{'transition':'Running -> Blocked'}],'Blocked'))

    def test_known_attempt_budget_cannot_override_explicit_no_new_attempt(self):
        choice={**self.scheduling['authority'][0],'action':'new','why':'Contradictory','allow_new_attempt':False}
        self.scheduling['decisions']={'schema_version':1,'producer':'coordinator','decided_at':'2026-01-01','decisions':[choice]}
        self.assertEqual(evaluate_decisions('/tmp/example',self.items,self.scheduling)[0]['next_batch'],[])

    def test_ordinary_legacy_resumption_cannot_bypass_shared_result(self):
        from codex_backlog.campaign import CampaignGraph
        from types import SimpleNamespace
        graph=object.__new__(CampaignGraph)
        graph.project=SimpleNamespace(authority={},observe_mode=lambda:{'epoch':None})
        with self.assertRaisesRegex(ValueError,'must consume the shared scheduling result'):
            graph._execute({'step':0,'decision':{'action':'resume_existing','item_ids':['different-item']}})

    def test_current_work_and_pause_reason_preserve_authoritative_evidence(self):
        self.items[0].update(stored_state='Running', eligible=False,
                            current_execution_cause='Checking accepted candidate',
                            execution_next_action='Complete browser verification')
        self.scheduling.update(paused=True, pause_reason='Review blockers',
                               reservations=[{'claim_id':'work','work_item_id':'b','activity':'work'}])
        projection=queue_projection('/tmp/example',self.items,self.scheduling)
        self.assertEqual(projection['pause_reason'],'Review blockers')
        self.assertEqual([r['item_id'] for r in projection['running']],['a','b'])
        self.assertEqual(projection['running'][0]['current_work'],'Checking accepted candidate')
        self.assertEqual(projection['running'][0]['next_action'],'Complete browser verification')
        self.assertEqual(projection['running'][1]['reason'],'Work reservation recorded')
        self.assertIsNone(projection['running'][1]['current_work'])
        self.assertTrue(projection['current_work_complete'])
        self.scheduling.update(paused=False,resource_status='unavailable',reservations=[])
        projection=queue_projection('/tmp/example',self.items,self.scheduling)
        self.assertIsNone(projection['pause_reason'])
        self.assertFalse(projection['current_work_complete'])
        self.assertEqual(projection['running'][0]['item_id'],'a')

    def test_unknown_mode_does_not_imply_parallel_capacity(self):
        self.scheduling['mode']=None
        projection=queue_projection('/tmp/example',self.items,self.scheduling)
        self.assertIsNone(projection['slots']['limit'])
        self.assertIsNone(projection['slots']['available'])

    def test_serial_waits_for_running_item_independent_of_pause(self):
        self.items[0].update(stored_state='Running',eligible=False)
        for mode,available in [('SOLO',0),('MULTITASK',1)]:
            for paused in [True,False]:
                self.scheduling.update(mode=mode,paused=paused,invocation_limit=1)
                choices=[{**r,'action':'new','why':'Selected'} for r in self.scheduling['authority'][1:]]
                self.scheduling['decisions']={'schema_version':1,'producer':'coordinator','decisions':choices}
                result,_=evaluate_decisions('/tmp/example',self.items,self.scheduling)
                self.assertEqual(result['slots']['available'],available)
                self.assertEqual(len(result['next_batch']),available)

    def test_serial_recovery_dispatches_after_blocked_item_is_set_aside(self):
        self.scheduling.update(mode='SOLO',epoch='crisis-1',resource_status='not_applicable',reservations=[])
        choices=[{**r,'action':'new','why':'Current recovery selection','crisis_epoch':'crisis-1'} for r in self.scheduling['authority']]
        self.scheduling['decisions']={'schema_version':1,'producer':'coordinator','decisions':choices}
        self.items[0].update(stored_state='Running',eligible=False)
        result,_=evaluate_decisions('/tmp/example',self.items,self.scheduling)
        self.assertEqual(result['next_batch'],[])
        self.items[0].update(stored_state='Blocked',eligible=False)
        result,bound=evaluate_decisions('/tmp/example',self.items,self.scheduling)
        self.assertEqual(result['next_batch'],['b'])
        self.assertEqual(result['slots'],{'limit':1,'occupied':0,'available':1})
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'current.json';publish(result,path)
            self.assertEqual(consume(result,bound,path,paused=False)['next_batch'],['b'])
        self.scheduling['epoch']='crisis-2'
        fresh,_=evaluate_decisions('/tmp/example',self.items,self.scheduling)
        self.assertEqual(fresh['next_batch'],[])
        with self.assertRaises(ValueError):
            validate_result(result,inputs('/tmp/example',self.items,self.scheduling))
        for mode in ['MULTITASK',None]:
            self.scheduling.update(mode=mode,resource_status='observed')
            if mode is None:
                with self.assertRaises(ValueError): evaluate_decisions('/tmp/example',self.items,self.scheduling)
            else:
                result,_=evaluate_decisions('/tmp/example',self.items,self.scheduling)
                self.assertEqual(result['next_batch'],[])

    def test_recovery_requires_current_epoch_authority_and_applicable_observation(self):
        self.scheduling.update(mode='SOLO',epoch='crisis-1',resource_status='not_applicable')
        choices=[{**r,'action':'new','why':'Old decision'} for r in self.scheduling['authority']]
        self.scheduling['decisions']={'schema_version':1,'producer':'coordinator','decisions':choices}
        result,_=evaluate_decisions('/tmp/example',self.items,self.scheduling)
        self.assertEqual(result['next_batch'],[])
        self.scheduling['epoch']=None
        with self.assertRaises(ValueError): evaluate_decisions('/tmp/example',self.items,self.scheduling)


def test_plain_language_approval_reason_keeps_coordinator_next_action():
    from codex_backlog.scheduling import _next_action

    action = _next_action({}, ["The coordinator has not approved scheduling this version of the item"])
    assert action == "The coordinator must confirm the current item version, required resources, and allowed attempts"
