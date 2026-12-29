import importlib.util
import json
import sys
import unittest
from pathlib import Path
from hermes_sdk import Plugin, ToolCall
from hermes_sdk.testing import FakeServices, TestHost

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('da_sdk_test', ROOT / '__init__.py', submodule_search_locations=[str(ROOT)])
delegation_advisor = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = delegation_advisor
spec.loader.exec_module(delegation_advisor)




class SdkContract(unittest.TestCase):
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
