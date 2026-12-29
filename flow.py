"""Advisory session-local background ownership. Never execute or keep commands."""
import json
import re
from . import token, header


def observe(state, kind, e, now):
    call = (e.get('turn_id'), e.get('tool_call_id'))
    jobs = state.setdefault('jobs', {})
    if kind == 'on_tool_start':
        args = e.get('args', {})
        marker = re.fullmatch(r'# DA ([0-9]{1,15}) ([A-Za-z0-9_.:-]{1,80})', header(args.get('command')))
        if not marker or args.get('background') is not True or call in jobs:
            return
        rev, plan = state.get('plan', (None, {}))
        name = marker[2]
        key = token(name)
        if not call[1] or int(marker[1]) != rev or key not in plan or len(jobs)>=64:
            state['overflow'] = True
            return
        jobs[call] = dict(id=name, revision=rev, locks=plan[key][1], inputs=plan[key][2], started=now,
                          status='reconcile', session_id=None, notify=False)
    elif call in jobs and not jobs[call]['session_id'] and e.get('status')=='ok':
        result=e.get('result')
        if isinstance(result,str):result=json.loads(result)
        pid=result.get('session_id')
        if isinstance(pid,str) and re.fullmatch('proc_[a-zA-Z0-9_-]{1,80}',pid):
            jobs[call].update(session_id=pid,notify=result.get('notify_on_complete') is True)
    state.pop('advice_snapshot',None)


def holds(state):
    for job in state.get('jobs',{}).values():
        yield token(job['id']),job['locks']


def background(state):
    fields=('id','revision','session_id','notify','status','exit_code','observed_rev','until_observed_s')
    return [{k:j[k] for k in fields if k in j} for j in state.get('jobs',{}).values()]


def enrich(state,p):
    if state.get('jobs'):
        p['background']=background(state)
        for field in ('schedule','comparison','redistribution','regroup','seconds','agent_seconds','tentative','alternatives','root'):p.pop(field,None)
        actions=[]
        counts={}
        for j in state['jobs'].values():
            key=token(j['id'])
            counts[key]=counts.get(key,0)+1
        for j in state['jobs'].values():
            owner=f"{j['id']} ({j['session_id'] or 'unknown session'})"
            if counts[token(j['id'])]>1:
                actions.append(f"{owner}: ambiguous task owner; retain locks and resolve all owners externally.")
            elif j['status']=='recheck':
                actions.append(f"{owner}: inspect the artifact; then explicitly mark the same task cancelled with unchanged locks and inputs in a revision newer than {j['observed_rev']}.")
            elif j['status']=='verify':
                actions.append(f"{owner}: inspect the artifact; then mark the same task completed or cancelled with unchanged locks and inputs in a revision newer than {j['observed_rev']}.")
            else:
                actions.append(f"{owner}: reconcile the process owner and confirm termination before artifact inspection; do not release the lock.")
        p.update(choice='REVIEW',first=[],next=' '.join(actions)+' Exit is not acceptance; cancelled tasks do not satisfy dependencies.')


def observe_exit(state,e,now):
    """Only a matching explicit poll/wait may advance a job to verification."""
    args=e.get('args',{})
    if e.get('status')!='ok' or args.get('action') not in ('poll','wait'):
        return
    result=e.get('result')
    if isinstance(result,str):result=json.loads(result)
    if not isinstance(result,dict) or result.get('status')!='exited':return
    sid=result.get('session_id')
    if not sid or args.get('session_id')!=sid or result.get('completion_reason')!='exited':return
    code=result.get('exit_code')
    if type(code) is not int:return
    matches=[j for j in state.get('jobs',{}).values() if j.get('session_id')==sid]
    if len(matches)!=1 or 'observed_rev' in matches[0]:return
    job=matches[0]
    job.update(status='verify' if code==0 else 'recheck',exit_code=code,
               observed_rev=state['revision'],until_observed_s=round(now-job['started'],3))


def update(state,rev,plan):
    jobs=state.get('jobs',{})
    owners={}
    for j in jobs.values():
        key=token(j['id'])
        owners[key]=owners.get(key,0)+1
    for call,j in list(jobs.items()):
        if owners[token(j['id'])]!=1:continue
        if rev<=j.get('observed_rev',rev):continue
        item=plan.get(token(j['id']))
        if not item or item[1]!=j['locks'] or item[2]!=j['inputs']:continue
        if item[0]=='cancelled' or (item[0]=='completed' and j['status']=='verify'):
            del jobs[call]
