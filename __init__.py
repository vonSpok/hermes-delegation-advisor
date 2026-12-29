"""Advisory only. A registration owns its own bounded session cache."""
import json
import re
from collections import OrderedDict
from threading import Lock
from time import monotonic
from hashlib import blake2s

GUARD_VERSION = '3.3.0'


def token(value):
    if not isinstance(value,str) or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,80}',value):
        raise ValueError
    return blake2s(value.encode(),digest_size=16).digest()


def resource(value):
    if isinstance(value,str) and '/' in value:
        if (not re.fullmatch(r'[A-Za-z0-9_./:-]{1,160}',value)
                or any(p in ('','.','..') for p in value.split('/'))):
            raise ValueError
        return blake2s(value.encode(),digest_size=16).digest()
    return token(value)


def group(seq, encode=token):
    if not isinstance(seq,list) or len(seq)>64:
        raise ValueError
    return frozenset(map(encode,seq))


def header(text):
    if not isinstance(text, str):
        return ''
    line, lf, _ = text[:2051].partition('\n')
    if lf:
        line = line.removesuffix('\r')
    return line if len(line) <= 2049 and '\r' not in line else ''


def task(text):
    match=re.fullmatch(r'(?:DELEGATE|L4) ([0-9]{1,15}) ([A-Za-z0-9_.:-]{1,80})',header(text))
    if match:
        return int(match[1]),token(match[2])


def snapshot(result):
    if isinstance(result,str) and len(result)<=262144:
        result=json.loads(result)
    rev=result['revision']; rows=result['todos']; plan={}
    if type(rev) is not int or not 0<=rev<10**15 or not isinstance(rows,list) or len(rows)>512:
        raise ValueError
    ids = set()
    for row in rows:
        if row['id'] in ids: raise ValueError
        ids.add(row['id'])
        h=header(row['content'])
        if h == 'L4' or h.startswith('L4 '):
            h = 'DELEGATE' + h[2:]
        if h!='DELEGATE' and not h.startswith('DELEGATE '):
            continue
        key = token(row['id'])
        state = row['status']
        if h.startswith('DELEGATE {'):
            meta = json.loads(h[len('DELEGATE '):])
        else:
            fields = {}
            for part in h[len('DELEGATE '):].split():
                name, value = part.split('=', 1)
                if name not in ('r','w','a','size','type','context','parts','execution','seconds','costs') or name in fields: raise ValueError
                if name=='execution' and value!='external':raise ValueError
                if name=='size' and value not in ('S','M','L','XL'):raise ValueError
                if name in ('type','context'):token(value)
                if name=='parts':group(value.split(','))
                fields[name] = value.split(',')
            meta = {'locks': list(dict.fromkeys(fields.get('w', [])+fields.get('r',[]))), 'after': fields.get('a', [])}
        if key in plan or set(meta)!={'locks','after'} or state not in ('completed','cancelled','pending','in_progress'):
            raise ValueError
        plan[key]=(state,group(meta['locks'],resource),group(meta['after']))
    return rev,plan


from . import runtime, flow

class Observer:
    def __init__(self):
        self.mode='guard'
        self.minimal=True
        self.features=('before','retest')
        self.sessions=OrderedDict()
        self.lock=Lock()

    def state(self, sid, now):
        state = self.sessions.setdefault(sid, {})
        self.sessions.move_to_end(sid)
        if len(self.sessions) > 32:
            for victim, other in self.sessions.items():
                if not (other.get('jobs') or other.get('pending') or other.get('active') or other.get('overflow')):
                    del self.sessions[victim]
                    if victim == sid:raise ValueError('session capacity')
                    break
        if now >= state.get('expires', 0):
            state.pop('plan', None)
            state.pop('analysis',None);state.pop('local_timer',None)
        for bucket in ('pending', 'active', 'calls', 'stopped'):
            table = state.setdefault(bucket, OrderedDict())
            for k in [k for k, row in table.items() if row[0] <= now]:
                if bucket in ('pending','active'):
                    continue
                del table[k]
        state['uncertain'] = self.uncertain_until(state, now)
        return state

    @staticmethod
    def uncertain_until(state, now):
        if state.get('overflow') or any(t <= now for t,_ in state['pending'].values()):
            return float('inf')
        return state.get('other_uncertain', 0)

    @staticmethod
    def save(state, bucket, key, value):
        table = state[bucket]
        table[key] = value
        table.move_to_end(key)
        if len(table) > 256:
            table.popitem(last=False)
            if bucket in ('pending','active'):state['overflow']=True
            state['uncertain'] = value[0]

    def post(self, state, e, now, call):
        if e['tool_name'] == 'delegate_task':
            if call:
                if call not in state['pending']:return
                if e.get('status')=='ok':
                    rejected=runtime.settle(state,call,e.get('result'))
                    claims=state['pending'][call][1]
                    positions=state.get('positions',{}).get(call,[])
                    for j in reversed(range(len(positions))):
                        if rejected is True or positions[j] in (rejected or set()):
                            del positions[j],claims[j]
                    if not claims:state.get('positions',{}).pop(call,None)
                    if not claims:state['pending'].pop(call)
                self.save(state, 'calls', call, (now+600,))
            return
        if e.get('status') != 'ok':
            return
        try:
            raw=e['result']
            faults={}; unsafe=False
            if self.minimal:
                from .recovery import isolate
                raw,faults,unsafe=isolate(raw)
            rev, plan = snapshot(raw)
        except Exception:
            state.pop('plan', None)
            state.pop('analysis',None);state.pop('local_timer',None)
            return
        if rev < state.get('revision', -1):
            return
        old = state.get('plan')
        if old and old[0] == rev and old[1] != plan:
            plan = {}
        state.pop('advice_snapshot',None)
        state.update(plan=(rev, plan), revision=rev, expires=now+600)
        state.update(faults=faults,unsafe_header=unsafe)
        flow.update(state,rev,plan)
        from .analysis import capture
        capture(state,raw,now,original=e['result'])

    @staticmethod
    def attention(state, now):
        alerts={}
        for row in state.get('analysis',{}).get('rows',()):
            if row['status'] not in ('pending','in_progress'):continue
            status=runtime.disposition(state,token(row['id']),now)
            if status in ('verify','recheck','reconcile'):
                alerts.setdefault(status,[]).append(row['id'])
        return alerts

    def child(self, state, kind, e, now):
        state.pop('advice_snapshot',None)
        child, turn = e.get('child_session_id'), e.get('parent_turn_id')
        if not child or (not turn and kind != 'subagent_stop'):
            return
        pair = (child, turn)
        if kind == 'subagent_stop':
            status=e.get('child_status')
            # Hermes reads the parent's CURRENT turn at stop, not the spawn turn.
            # Only a unique, never reused child with a tracked launch may bridge turns.
            if pair not in state['active'] and runtime.outcome(status) != 'reconcile':
                matches = [p for p in state['active'] if p[0] == child]
                if (len(matches)==1 and state.get('child_turns',{}).get(child)==matches[0][1]
                        and not state.get('identity_overflow')):
                    original = matches[0]
                    attempt = state.get('attempts',{}).get(state['active'][original][1],{})
                    if attempt.get('pair')==original and attempt.get('status')=='running':
                        pair = original
            if not turn and pair not in state['active']:return
            if (self.minimal or status is not None) and runtime.outcome(status)=='reconcile':
                for a in state.get('attempts',{}).values():
                    if a.get('pair')==pair and a['status']=='running':a['lost']=True
                return
            runtime.observe(state,pair,status)
            state['active'].pop(pair, None)
            self.save(state, 'stopped', pair, (now+600,))
            return
        if pair in state['stopped'] or pair in state['active']:
            return
        turns=state.setdefault('child_turns',{})
        if child in turns:turns[child]=None
        elif len(turns)<512:turns[child]=turn
        else:state['identity_overflow']=True
        ref = task(e.get('child_goal'))
        if not ref:
            return
        rev, plan = state.get('plan', (None, {}))
        key = ref[1]
        a=state.get('attempts',{}).get(key)

        # A start carries the parent turn, not the tool-call ID. Transfer only
        # one unambiguous claim; equal lock sets do not prove unique ownership.
        pending = state['pending']
        candidates = [(call, pos, locks) for call, (_, claims) in pending.items()
                      if call[0] == turn for pos, (tag, locks) in enumerate(claims)
                      if tag == ref]
        if len(candidates) == 1:
            call, pos, locks = candidates[0]
            if a and a['call']==call and not a.get('pair') and a['status']=='reconcile':
                a.update(status='running',pair=pair,started=now)
                for row in state.get('analysis',{}).get('rows',[]):
                    if token(row['id'])==key:
                            if row.get('type')=='qa':a['qa']=True
            self.save(state, 'active', pair, (now+3600, key, locks))
            claims = pending[call][1]
            del claims[pos],state['positions'][call][pos]
            if not claims:state['positions'].pop(call,None)
            if not claims:
                del pending[call]
            return
        matches = {locks for _, claims in state['pending'].values()
                   for tag, locks in claims if tag == ref}
        if ref[0] == rev and key in plan:
            matches.add(plan[key][1])
        if len(matches) == 1:
            self.save(state, 'active', pair, (now+3600, key, matches.pop()))
        else:
            state['other_uncertain']=state['uncertain']=now+600

    def evaluate(self, state, refs, now, preview=False, blockers=None, automatic=False):
        rev, plan = state.get('plan', (None, {}))
        seen, busy, claims, issues = set(), set(), [], []
        earlier_ready = []
        data = state.get('analysis', {})
        rows = data.get('rows', data.get('partial_rows', []) if self.minimal else [])
        parents = {n['parent'] for n in rows}
        for n in rows:
            if n['status'] == 'in_progress' and n['id'] not in parents:
                seen.add(token(n['id']))
                busy.update(map(bytes.fromhex, n['writes'] + n['reads']))

        for key, locks in flow.holds(state):
            seen.add(key);busy.update(locks)
        for _, key, locks in state['active'].values():
            seen.add(key)
            busy.update(locks)
        for _, entries in state['pending'].values():
            for tag, locks in entries:
                seen.add(tag[1])
                busy.update(locks)
        # A group and its descendants describe overlapping work. Siblings do not.
        by = {n['id']: n for n in rows}
        relatives, inherited = {}, set()
        for n in rows:
            key, parent = token(n['id']), n['parent']
            visited=set()
            while parent:
                if parent in visited or parent not in by:
                    inherited.add(key)
                    break
                visited.add(parent)
                ancestor = token(parent)
                relatives.setdefault(key, set()).add(ancestor)
                relatives.setdefault(ancestor, set()).add(key)
                p = by[parent]
                if p['status'] in ('completed', 'cancelled') or any(
                        d not in by or by[d]['status'] != 'completed' or token(d) in seen for d in p['after']):
                    inherited.add(key)
                parent = p['parent']
        # Local completed leaves may satisfy dependencies but never become dispatchable.
        inputs=plan
        if self.mode!='classic' and (not data.get('error') or data.get('error')=='MISSING_INPUT'):
            inputs=dict(plan)
            for n in rows:
                if not n['marked']:
                    if n['status'] != 'completed':
                        inputs[token(n['id'])]=(n['status'],frozenset(),frozenset())
                    elif n['id'] not in parents and token(n['id']) not in seen | inherited:
                        inputs[token(n['id'])]=('completed',frozenset(),frozenset())
        for i, ref in enumerate(refs):
            if state.get('unsafe_header') or (self.minimal and data.get('error') in ('CYCLE','INVALID')) or data.get('error') == 'AMBIGUOUS' or not ref or ref[0] != rev or ref[1] not in plan:
                issues.append((i,'UNKNOWN'))
                continue
            key = ref[1]
            status, locks, after = plan[key]
            if now < state.get('uncertain',0):
                issues.append((i,'UNKNOWN'))
                continue
            if key in seen or relatives.get(key, set()) & seen:
                issues.append((i,'DUPLICATE'))
            elif busy & locks:
                issues.append((i,'LOCK'))
            if status in ('completed','cancelled'):
                issues.append((i,'CLOSED'))
            if not after.issubset(inputs) or now < state.get('uncertain',0):
                issues.append((i,'UNKNOWN'))
            elif key in inherited or any(inputs[k][0]!='completed' or k in seen for k in after):
                issues.append((i,'INPUT'))
            if preview and not (issues and issues[-1][0] == i):
                disposition = runtime.disposition(state,key,now)
                if disposition == 'verify' or (automatic and disposition in ('recheck','reconcile')):
                    issues.append((i, disposition.upper()))
            if preview and issues and issues[-1][0]==i:
                if blockers is not None:
                    # One pair per earlier ready task, even for multiple shared keys.
                    blockers.extend((i, j) for j, earlier_key, earlier_locks in earlier_ready
                                    if key == earlier_key or earlier_key in relatives.get(key, ()) or locks & earlier_locks)
                continue
            if blockers is not None:
                earlier_ready.append((i, key, locks))
            seen.add(key)
            busy.update(locks)
            claims.append((ref, locks))
        return issues, claims

    def todo_advice(self, session_id, result):
        """Read the finished snapshot; never ingest, reserve or acknowledge a retry here."""
        from .analysis import fingerprint
        from .review import wave_strategy

        if not isinstance(session_id, str) or not session_id or 'delegation_advice' in result:
            return None
        rows, rev = result.get('todos'), result.get('revision')
        if type(rev) is not int or not isinstance(rows,list) or len(rows)>512:
            return None
        ids = []
        marked = False
        for row in rows:
            if not isinstance(row,dict) or header(row.get('content')).partition(' ')[0] not in ('DELEGATE','L4'):
                continue
            marked = True
            if row.get('status') == 'pending':
                ids.append(row['id'])
        if not marked:
            return None
        with self.lock:
            now = monotonic()
            state = self.sessions.get(session_id, {})
            data = state.get('analysis', {})
            if (now >= state.get('expires', 0) or rev != data.get('rev') or
                    rev != state.get('plan', (None,))[0] or data.get('digest') != fingerprint(rows)):
                return None
            # Re-evaluate live ownership; a duplicate transform is not a cached grant.
            state = dict(state, uncertain=self.uncertain_until(state, now))
            first = ids[:64]
            keys = list(map(token, first))
            issues, _ = self.evaluate(state, [(rev,key) for key in keys], now, preview=True, automatic=True)
            skipped = {i for i,_ in issues}
            types = {row['id']: row.get('type') for row in data.get('rows', ())}
            advice = dict(
                ready=[f'DELEGATE {rev} {name}' for i,name in enumerate(first) if i not in skipped],
                issues=[dict(id=first[i],code=code) for i,code in issues],
                deferred=len(ids)-len(first),
                strategy=wave_strategy(issues, [types.get(name) for name in first], len(ids)>len(first)),
            )
            locks = {}
            runtime.explain_locks(state, keys, issues, locks)
            if locks.get('locks'):
                advice['locks'] = [dict(id=first[item['index']], owner=item['owner'], source=item['source'])
                                   for item in locks['locks']]
            return advice

    def preview(self, args, session_id=None, parent_agent=None, **kwargs):
        """Read-only suggestion; session identity comes from Hermes, never tool args."""
        try:
            slots=args.get('process_slots')
            if 'process_slots' in args and (type(slots)!=int or not 0<=slots<=64):raise ValueError
            ids = args['ids']
            explain = args.get('explain', False)
            diagnose = args.get('diagnose', False)
            limit = args.get('max_ready', 64)
            if type(limit) is not int or not 0 <= limit <= 64:
                raise ValueError
            if type(diagnose) is not bool or type(explain) is not bool or not session_id or not isinstance(ids,list) or len(ids) > 64:
                raise ValueError
            keys = [token(i) for i in ids]
            details = {'blockers': []} if explain and ids else {}
            if self.minimal:details['guard_version']=GUARD_VERSION
            with self.lock:
                now = monotonic()
                if session_id not in self.sessions:
                    if not ids:
                        response=dict(ready=[],revision=None,issues=[],recent=[])
                        if self.mode!='classic':response['refresh']='Read todo_list first.'
                        return json.dumps(response)
                    details['recent'] = []
                    state = {'active': {}, 'pending': {}}
                else:
                    state = self.state(session_id, now)
                if not ids:
                    response=dict(ready=[],recent=[row for at,row in state.get('recent',[]) if at+600>now])
                    if self.mode!='classic':
                        if state.get('jobs'):
                            context={}
                            flow.enrich(state,context)
                            response.update(background=context['background'],next=context['next'])
                        data=state.get('analysis',{})
                        if data.get('error') or not data or state.get('expires',0)<=now:
                            response['refresh']='Read todo_list again; review missing or invalid inputs.'
                        else:
                            response.update(revision=state['revision'],attention=self.attention(state,now))
                    return json.dumps(response)
                rev = state.get('plan', (None, {}))[0]
                issues, _ = self.evaluate(state, [(rev,k) for k in keys], now,
                                          preview=True, blockers=details.get('blockers'))
                if self.mode!='classic':
                    from .runtime import explain_locks
                    explain_locks(state,keys,issues,details)
                    if issues:
                        signature=(rev,tuple(keys),tuple(issues),details.get('locks'))
                        if state.get('last_denied')==signature:
                            details['repeat']='Unchanged blockers: resolve first, then retry only affected IDs.'
                        state['last_denied']=signature
                    else:state.pop('last_denied',None)
                    rows=state.get('analysis',{}).get('rows',[])
                    prior=[n['id'] for n in rows if n['status']=='completed' and
                           (n.get('type')=='qa' or state.get('attempts',{}).get(token(n['id']),{}).get('qa'))]
                    if (not self.minimal or 'retest' in self.features) and prior and any(n.get('type')=='qa' and n['id'] in ids for n in rows):
                        details['qa_followup']=dict(preserve=prior[:64],method='For a defect use analyze_plan(retest) with distinct report, independent reviewer, new version and opposite cases. Keep mandatory QA.')
                if any(code == 'UNKNOWN' for _, code in issues):
                    from .recovery import recovery
                    details['recovery'] = recovery(issues, keys, state.get('plan',(None,{}))[1],
                                                   rev, now < state.get('uncertain',0))
                if self.minimal and rev is not None:
                    from .recovery import guidance
                    guidance(details,state,ids)
                details['capacity']=None
                for i,key in enumerate(keys):
                    status=runtime.disposition(state,key,now)
                    if status=='recheck':details.setdefault('recheck',[]).append(i)
                if slots is not None:
                    issues.extend((i,'AGENT_REQUIRED') for i,k in enumerate(ids) if k in state.get('mandatory',()))
                skip={i for i,_ in issues}
                eligible=[i for i in range(len(ids)) if i not in skip]
                if self.mode=='focus' and not self.minimal:details['benefit']='not assessed; see analyze_plan.pace'
                conflicts=[dict(id=ids[i],decision='direct',warning='Ready is technical compatibility, not a decision to delegate.')
                           for i in eligible if state.get('intent10',{}).get(ids[i],(None,))[0]=='direct']
                if conflicts:details['decision_conflicts']=conflicts
                if slots is not None:
                    limit=min(slots,args.get('max_ready',64),64-len(state.get('jobs',{})))
                    details['background']=[dict(marker=f'# DA {rev} {ids[j]}',background=True,notify=True) for j in eligible[:limit]]
                    details.pop('last_advice',None)
                    details.pop('capacity',None)
                for i in eligible[:limit]:
                    attempt=state.get('attempts',{}).get(keys[i])
                    if attempt and attempt['status']=='recheck':attempt['checked']=rev
            skip = {i for i,_ in issues}
            eligible = [i for i in range(len(ids)) if i not in skip]
            if 'max_ready' in args or len(eligible)>limit:
                details['deferred'] = eligible[limit:]
            return json.dumps(dict(revision=rev, issues=issues,
                ready=[] if slots is not None else [f'DELEGATE {rev} {ids[i]}' for i in eligible[:limit]], **details))
        except Exception:
            return json.dumps(dict(ready=[],issues=[],error='INVALID_REQUEST_OR_SESSION'))

    def handle(self, kind, **e):
        try:
            tool = e.get('tool_name')
            if tool=='terminal' and kind in ('on_tool_start','post_tool_call'):
                sid=e.get('session_id')
                with self.lock:
                    if sid in self.sessions:flow.observe(self.sessions[sid],kind,e,monotonic())
                return
            if kind=='post_tool_call' and tool=='process_manage':
                sid=e.get('session_id')
                with self.lock:
                    if sid in self.sessions:flow.observe_exit(self.sessions[sid],e,monotonic())
                return
            if kind=='post_tool_call' and tool=='todo_list':
                sid=e.get('session_id')
                if not isinstance(sid,str) or not 0<len(sid)<=256 or e.get('status')!='ok':return
                with self.lock:
                    now=monotonic();state=self.state(sid,now)
                    self.post(state,e,now,None)
                return
            if kind=='on_tool_start' and tool!='delegate_task': return
            if kind=='post_tool_call' and tool not in ('todo_list','delegate_task'): return
            sid = e.get('parent_session_id' if kind.startswith('subagent_') else 'session_id')
            if not isinstance(sid,str) or not 0 < len(sid) <= 256: return
            with self.lock:
                now = monotonic()
                state = self.state(sid, now)
                state.pop('last_check',None)
                if kind in ('on_tool_start','subagent_start'):state.pop('local_timer',None)
                cid = e.get('tool_call_id')
                call = (e.get('turn_id'),cid) if cid else None
                if kind=='post_tool_call' or kind.startswith('subagent_'):
                    if kind=='post_tool_call':self.post(state,e,now,call)
                    else:self.child(state,kind,e,now)
                    return
                args = e['args']
                if args.get('action','spawn')!='spawn' or call in state['calls'] or call in state['pending']: return
                refs = [task(x.get('goal')) if isinstance(x,dict) else None
                        for x in args.get('tasks',[args])[:64]]
                issues, claims = self.evaluate(state,refs,now)
                for i,ref in enumerate(refs):
                    attempt=ref and state.get('attempts',{}).get(ref[1])
                    if attempt and attempt['status']=='recheck' and attempt.get('checked')!=ref[0]:
                        issues.append((i,'RECHECK'))
                if issues:
                    revision = state.get('plan',(None,{}))[0]
                    state['recent'] = (state.get('recent',[]) + [(now,(revision,i,c)) for i,c in issues])[-32:]
                if call:
                    state['requested']=state.get('requested',0)+len(refs)
                    self.save(state,'calls',call,(now+600,len(refs)))
                if call and claims:
                    runtime.record(state,refs,call,now)
                    for item in state.get('attempts',{}).values():
                        if item['call']==call:item['issued8']=now
                    self.save(state,'pending',call,(now+120,claims))
                    state['positions']={k:v for k,v in state.get('positions',{}).items() if k in state['pending']}
                    rev,plan=state.get('plan',(None,{}))
                    state['positions'][call]=[i for i,r in enumerate(refs) if r and r[0]==rev and r[1] in plan]
        except Exception:
            return None

from hermes_sdk import Plugin, ToolCall, tool, subagent
from hermes_sdk.hooks import ReplaceResult
from collections.abc import Mapping
from typing import Annotated
from pydantic import Field
from .review import before as strategy, retest as review_fix, RETEST

plugin = Plugin()
plugin.system_prompt_section('delegation.advice', (
    'Before splitting, choose direct for quick/coupled work, batch for mechanical calls, team for independent '
    'owned work, or waves for dependencies/shared resources. Compare time to accepted output including handoff, '
    'integration and QA. For delegated todos use first line DELEGATE w=src/file.py a=A,B '
    '(exact exclusive keys; prerequisite IDs; omit unused fields), then the brief. In todo_list use '
    'delegation_advice: copy only current ready headers to goals within known capacity; resolve LOCK/INPUT/UNKNOWN '
    'before retry. This is not permission or reservation. Use check_delegation for missing/stale advice, '
    'explicit retry or process_slots; ids=[] shows owners/recent warnings. For finite Bash jobs use the marker '
    'first, background=true and notify=true; '
    'confirm exit via process_manage, verify outputs and update todos. Preserve permissions and independent QA.'))

@plugin.setup
def setup(ctx):
    global observer
    observer = Observer()


def plain(value):
    if isinstance(value, Mapping):
        return {k: plain(v) for k,v in value.items()}
    if isinstance(value, (tuple,list)):
        return [plain(v) for v in value]
    return value


def observe_tool(event, kind):
    if event.tool_name not in ('delegate_task','todo_list','terminal','process_manage'):
        return
    observer.handle(kind, tool_name=event.tool_name, args=plain(event.args),
                    session_id=event.session_id, turn_id=event.turn_id, tool_call_id=event.tool_call_id,
                    result=plain(getattr(event,'result',None)), status=getattr(event,'status',None))


@plugin.on(tool.started)
def started(ctx, event):
    observe_tool(event, 'on_tool_start')


@plugin.on(tool.finished)
def finished(ctx, event):
    observe_tool(event, 'post_tool_call')


@plugin.on(tool.transform_result)
def transform_todo_result(ctx, event):
    if event.tool_name != 'todo_list' or event.status != 'ok':
        return None
    try:
        raw = event.result
        if isinstance(raw, str):
            if len(raw) > 262144:
                return None
            raw = json.loads(raw)
        else:
            raw = plain(raw)
        if not isinstance(raw,dict) or 'error' in raw or raw.get('success') is False:
            return None
        advice = observer.todo_advice(event.session_id, raw)
        if advice is not None:
            return ReplaceResult(json.dumps(dict(raw, delegation_advice=advice), ensure_ascii=False))
    except Exception:
        return None  # The native result remains usable independently of advice.


@plugin.on(subagent.started)
def child_requested(ctx, event):
    observer.handle('subagent_start', parent_session_id=event.parent_session_id,
                    parent_turn_id=event.parent_turn_id, child_session_id=event.child_session_id,
                    child_goal=event.child_goal)


@plugin.on(subagent.stopped)
def child_finished(ctx, event):
    observer.handle('subagent_stop', parent_session_id=event.parent_session_id,
                    parent_turn_id=event.parent_turn_id, child_session_id=event.child_session_id,
                    child_status=event.child_status)


@plugin.tool(toolset='delegation_advisor')
def check_delegation(
    call: ToolCall,
    ids: Annotated[list[str], Field(description='Up to 64 pending IDs in priority order. [] checks owners and recent warnings.')],
    max_ready: Annotated[int, Field(description='Limit to known available slots, 0–64. Capacity is not inferred.')]=64,
    explain: Annotated[bool, Field(description='Include blocker indices for conflicts.')]=False,
    process_slots: Annotated[int | None, Field(description='For finite background Bash only: free process slots, 0–64. Use background markers, then poll or wait for exit.')]=None,
):
    """Manually check a delegation wave when todo_list advice is absent or stale, for explicit retry, or to check owners or background slots. Save marked pending todos first; use {"ids":["A"]} for task A. Copy only fresh ready headers to goals. Refresh on NO_PLAN; resolve UNKNOWN via recovery. Not a reservation or permission."""
    args = dict(ids=ids,max_ready=max_ready,explain=explain)
    if process_slots is not None:
        args['process_slots']=process_slots
    return json.loads(observer.preview(args, session_id=call.session_id))


@plugin.tool(toolset='delegation_advisor')
def analyze_plan(
    call: ToolCall,
    before: Annotated[str | None, Field(description='One work shape: coupled, mechanical or independent.')]=None,
    retest: Annotated[dict | None, Field(description='All nine IDs required: defect; old/new versions; negative/positive cases; author/reviewer; prior/report verdicts. Each pair must differ.',json_schema_extra={'properties':{k:{'type':'string'} for k in RETEST}, 'required':list(RETEST), 'additionalProperties':False})]=None,
):
    """Compare work strategies before splitting, e.g. {"before":"independent"}, or request a retest checklist. Use exactly one argument. Fix INVALID values and preserve mandatory QA; advice is not clearance."""
    if (before is None)==(retest is None):
        return dict(error='INVALID',reason='Specify either before or retest')
    try:
        if before is not None:
            return dict(before=strategy(before),not_clearance=True)
        return dict(retest=review_fix(retest),not_clearance=True)
    except ValueError as exc:
        return dict(error='INVALID',reason=str(exc) or 'Invalid identifier')
