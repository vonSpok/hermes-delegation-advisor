import importlib.util
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from hermes_sdk import Plugin, ToolCall
from hermes_sdk.testing import FakeServices, TestHost

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('da_sdk_test', ROOT / '__init__.py', submodule_search_locations=[str(ROOT)])
delegation_advisor = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = delegation_advisor
spec.loader.exec_module(delegation_advisor)




class SdkContract(unittest.TestCase):
    def test_discovery_budget(self):
        plugin = delegation_advisor.plugin
        prompt = next(s.content for s in plugin.surfaces if s.id == 'delegation.advice')
        for word in ('DELEGATE', 'ready', 'check_delegation', 'QA', 'notify=true', 'Before delegate_task', 'todo_list'):
            self.assertIn(word, prompt)
        self.assertIn('alone on goal line 1', prompt)
        with self.subTest('system'):
            self.assertLessEqual(len(prompt), 480)
        with self.subTest('tools'):
            self.assertLessEqual(sum(len(json.dumps(t.schema, default=str)) for t in plugin.tools), 1950)

    def test_plugin_is_public_sdk_declaration(self):
        self.assertIsInstance(getattr(delegation_advisor, 'plugin', None), Plugin)
        self.assertEqual({t.name for t in delegation_advisor.plugin.tools}, {'check_delegation', 'analyze_plan'})

class Behavior(unittest.TestCase):
    def setUp(self):
        self.host = self.enterContext(TestHost(delegation_advisor.plugin, services=FakeServices(session_id='one')))
        self.call = self.host.call_tool
        self.fire = self.host.fire_hook
        self.seed(1)

    def event(self, name, args, result=None, start=False):
        record = dict(tool_name=name, args=args, session_id='one', turn_id='t', tool_call_id=name)
        if not start:
            record.update(result=json.dumps(result), status='ok')
        self.fire('on_tool_start' if start else 'post_tool_call', record)

    def seed(self, revision, status='pending'):
        rows = [dict(id=k, content='DELEGATE w='+v, status=status if k=='A' else 'pending')
                for k,v in [('A','mod.py'), ('B','mod.py'), ('C','dup a=A')]]
        self.event('todo_list', {}, dict(todos=rows, revision=revision))

    def check(self, ids=''):
        return self.call('check_delegation', {'ids':list(ids)})

    def transform(self, raw, *, tool='todo_list', status='ok', session='one'):
        results = self.fire('transform_tool_result', dict(tool_name=tool, args={},
                            session_id=session, turn_id='t', tool_call_id=tool,
                            status=status, result=json.dumps(raw)))
        return [json.loads(result) for result in results if result is not None]

    def test_malformed_goal_is_diagnosed_without_claim(self):
        self.event('delegate_task', {'tasks':[{'goal':'DELEGATE 1 A — sensitive brief'}]}, start=True)
        report = self.check()
        self.assertIn([1, 0, 'UNKNOWN'], report['recent'])
        self.assertIn([1, 0, 'HEADER'], report['recent'])
        self.assertNotIn('sensitive', json.dumps(report))
        self.assertEqual(self.check('A')['ready'], ['DELEGATE 1 A'])
        self.seed(2)
        self.fire('on_tool_start', dict(tool_name='delegate_task', session_id='one', turn_id='t',
             tool_call_id='next', args={'tasks':[{'goal':'DELEGATE 2 B\r\nInspect'}]}))
        self.assertNotIn([2, 0, 'HEADER'], self.check()['recent'])
        self.assertFalse(self.check('A')['ready'])

    def test_todo_result_contains_fresh_wave_without_changing_core_fields(self):
        rows = [dict(id=k, content=v, status='pending') for k,v in [
            ('A','DELEGATE w=mod.py'), ('B','DELEGATE w=mod.py'), ('C','DELEGATE a=A')]]
        raw = dict(todos=rows, revision=2, summary={'total':3})
        self.event('todo_list', {}, raw)
        replies = self.transform(raw)
        self.assertEqual(len(replies), 1, replies)
        result = replies[0]
        advice = result.pop('delegation_advice')
        self.assertEqual(result, raw)
        self.assertEqual(advice['ready'], ['DELEGATE 2 A'])
        self.assertEqual(advice['issues'], [{'id':'B','code':'LOCK'}, {'id':'C','code':'INPUT'}])
        self.assertEqual(advice.get('locks'), [{'id':'B','owner':'A','source':'batch'}])
        self.assertEqual(advice['strategy']['choice'], 'waves')
        self.assertEqual(self.check('ABC')['ready'], advice['ready'])

    def test_transform_does_not_seed_or_serve_stale_or_foreign_snapshot(self):
        rows = [dict(id='A', content='DELEGATE w=x', status='pending')]
        first = dict(todos=rows, revision=2)
        self.assertEqual(self.transform(first), [])
        self.event('todo_list', {}, first)
        self.assertEqual(self.transform(first, session='other'), [])
        self.assertEqual(self.transform(first, status='error'), [])
        self.assertEqual(self.transform(first, tool='terminal'), [])
        self.assertEqual(self.transform(dict(first, error='error')), [])
        self.assertEqual(self.transform(dict(first, delegation_advice={'keep':'existing'})), [])
        self.assertEqual(self.transform(first)[0]['delegation_advice']['ready'], ['DELEGATE 2 A'])
        next_ = dict(first, revision=3)
        self.event('todo_list', {}, next_)
        self.event('todo_list', {}, first)
        self.assertEqual(self.transform(first), [])
        self.assertEqual(self.transform(next_)[0]['delegation_advice']['ready'], ['DELEGATE 3 A'])

    def test_transform_does_not_change_cache_recency(self):
        raw = dict(revision=2, todos=[dict(id='A', content='DELEGATE', status='pending')])
        self.event('todo_list', {}, raw)
        self.fire('post_tool_call', dict(tool_name='todo_list', args={}, status='ok',
                  session_id='other', result=json.dumps(raw)))
        self.assertTrue(self.transform(raw))
        self.assertEqual(list(delegation_advisor.observer.sessions), ['one', 'other'])

    def test_transform_does_not_refresh_snapshot_expiry(self):
        raw = dict(revision=2, todos=[dict(id='A', content='DELEGATE', status='pending')])
        with patch.object(delegation_advisor, 'monotonic', return_value=100) as clock:
            self.event('todo_list', {}, raw)
            clock.return_value = 699
            self.assertTrue(self.transform(raw))
            clock.return_value = 700
            self.assertFalse(self.transform(raw))

    def test_same_revision_inconsistent_parent_snapshot_is_not_served(self):
        rows = [dict(id='A', content='DELEGATE', status='pending'),
                dict(id='P', content='Local root', status='pending')]
        first = dict(todos=rows, revision=2)
        self.event('todo_list', {}, first)
        self.assertTrue(self.transform(first)[0]['delegation_advice']['ready'])
        changed = dict(first, todos=[dict(rows[0], parent='P'), rows[1]])
        self.event('todo_list', {}, changed)
        self.assertFalse(self.transform(changed))
        self.assertFalse(self.transform(first))
        self.assertFalse(self.check('A')['ready'])
        next_ = dict(changed, revision=3)
        self.event('todo_list', {}, next_)
        self.assertEqual(self.transform(next_)[0]['delegation_advice']['ready'], ['DELEGATE 3 A'])

    def test_automatic_preview_rechecks_live_ownership_without_acknowledging_retry(self):
        rows = [dict(id=k, content='DELEGATE w=x', status='pending') for k in 'AB']
        raw = dict(todos=rows, revision=2)
        self.event('todo_list', {}, raw)
        args = {'tasks':[{'goal':'DELEGATE 2 A\nWork'}]}
        self.assertEqual(self.transform(raw)[0]['delegation_advice']['ready'], ['DELEGATE 2 A'])
        self.event('delegate_task', args, start=True)
        active = self.transform(raw)[0]['delegation_advice']
        self.assertEqual(active['ready'], [])
        self.assertIn({'id':'B','code':'LOCK'}, active['issues'])
        self.assertEqual(active.get('locks'), [{'id':'B','owner':'A','source':'pending'}])
        self.event('delegate_task', args, {'results':[{'task_index':0,'status':'failed'}]})
        after = self.transform(raw)[0]['delegation_advice']
        self.assertEqual(after['ready'], ['DELEGATE 2 B'])
        self.assertEqual(after['issues'], [{'id':'A','code':'RECHECK'}])
        attempt = delegation_advisor.observer.sessions['one']['attempts'][delegation_advisor.token('A')]
        self.assertIsNone(attempt.get('checked'))
        self.assertEqual(self.check('A')['ready'], ['DELEGATE 2 A'])
        self.assertEqual(attempt['checked'], 2)

    def test_returned_work_does_not_hide_compatible_neighbor_or_satisfy_input(self):
        rows = [dict(id=k, content=v, status='pending') for k,v in [
            ('A','DELEGATE w=x'), ('B','DELEGATE w=x'), ('C','DELEGATE a=A')]]
        raw = dict(todos=rows, revision=2)
        self.event('todo_list', {}, raw)
        args = {'tasks':[{'goal':'DELEGATE 2 A\nWork'}]}
        self.event('delegate_task', args, start=True)
        self.event('delegate_task', args, {'results':[{'task_index':0,'status':'completed'}]})
        after = self.transform(raw)[0]['delegation_advice']
        self.assertEqual(after['ready'], ['DELEGATE 2 B'])
        self.assertEqual(after['issues'], [{'id':'A','code':'VERIFY'}, {'id':'C','code':'INPUT'}])
        accepted = dict(todos=[dict(rows[0], status='completed'), *rows[1:]], revision=3)
        self.event('todo_list', {}, accepted)
        self.assertEqual(self.transform(accepted)[0]['delegation_advice']['ready'], ['DELEGATE 3 B','DELEGATE 3 C'])

    def test_auto_window_defers_unchecked_pending_rows(self):
        rows = [dict(id=str(i), content='DELEGATE', status='pending') for i in range(65)]
        raw = dict(todos=rows, revision=2)
        self.event('todo_list', {}, raw)
        advice = self.transform(raw)[0]['delegation_advice']
        self.assertEqual(advice['ready'], [f'DELEGATE 2 {i}' for i in range(64)])
        self.assertEqual(advice['deferred'], 1)
        self.assertEqual(self.check(['64'])['ready'], ['DELEGATE 2 64'])

    def test_strategy_covers_direct_batch_team_without_analysis_call(self):
        for rev, (headers, choice) in enumerate([
            (['DELEGATE'], 'direct'),
            (['DELEGATE w=x type=mechanical','DELEGATE w=y type=mechanical'], 'batch'),
            (['DELEGATE w=x','DELEGATE w=y'], 'team'),
        ], 2):
            with self.subTest(choice=choice):
                rows = [dict(id=str(i), content=h, status='pending') for i,h in enumerate(headers)]
                raw = dict(todos=rows, revision=rev)
                self.event('todo_list', {}, raw)
                strategy = self.transform(raw)[0]['delegation_advice']['strategy']
                self.assertEqual(strategy['choice'], choice)
                if choice in ('batch', 'team'):
                    self.assertIn('turn', strategy['reason'])

    def test_unmarked_todos_keep_native_response(self):
        raw = dict(todos=[dict(id='A',content='PLAN w=x',status='pending')], revision=2)
        self.event('todo_list', {}, raw)
        self.assertEqual(self.transform(raw), [])

    def test_plan(self):
        result=self.check('ABC')
        self.assertEqual(result['ready'], ['DELEGATE 1 A'], result)
        self.assertEqual(result['issues'], [[1,'LOCK'],[2,'INPUT']])
        self.seed(2,'completed')
        self.assertEqual(self.check('C')['ready'], ['DELEGATE 2 C'])

    def test_child(self):
        goal='DELEGATE 1 A\nInspect'
        self.event('delegate_task', {'tasks':[{'goal':goal}]}, start=True)
        ids=dict(parent_session_id='one', parent_turn_id='t', child_session_id='kid')
        self.fire('subagent_start', dict(ids,child_goal=goal,child_subagent_id='child'))
        self.assertFalse(self.check('B')['ready'])
        self.fire('subagent_stop',dict(ids,child_status='completed',tool_call_history=[],duration_ms=123))
        self.assertEqual(self.check()['attention']['verify'], ['A'])
        self.assertFalse(self.check('A')['ready'])

    def test_background(self):
        args=dict(command='# DA 1 A\ntrue',background=True,notify=True)
        self.event('terminal',args,start=True)
        self.event('terminal',args,dict(session_id='proc_1',notify_on_complete=True))
        for session,reason in [('proc_2','exited'),('proc_1','lost'),('proc_1','exited')]:
            self.event('process_manage',dict(action='poll',session_id='proc_1'),dict(session_id=session,status='exited',exit_code=0,completion_reason=reason))
            self.assertFalse(self.check('B')['ready'])
            self.assertEqual(self.check()['background'][0]['status'], 'verify' if session=='proc_1' and reason=='exited' else 'reconcile')
        self.seed(2,'completed')
        self.assertEqual(self.check('B')['ready'], ['DELEGATE 2 B'])

    def test_analysis(self):
        analyze=lambda **kw:self.call('analyze_plan',kw)
        self.assertEqual(analyze(before='independent')['before']['choice'],'compare_team')
        example=dict(defect='db',old='v1',new='v2',negative='bad',positive='good',author='a',reviewer='b',prior='r1',report='r2')
        self.assertTrue(analyze(retest=example)['not_clearance'])
        self.assertIn('error',analyze(retest=dict(example,reviewer='A')))

    def test_join_without_child_events(self):
        args = {'tasks':[{'goal':'DELEGATE 1 A\nInspect'}]}
        self.event('delegate_task',args,start=True)
        self.event('delegate_task',args,{'results':[{'task_index':0,'status':'completed'}]})
        self.assertEqual(self.check()['attention']['verify'],['A'])
        self.assertFalse(self.check('A')['ready'])

    def test_bad_plan_does_not_create_readiness(self):
        self.event('todo_list',{},dict(revision=2,todos=[dict(id=x,content='DELEGATE a='+y,status='pending') for x,y in [('A','B'),('B','A')]]))
        self.assertFalse(self.check('AB')['ready'])