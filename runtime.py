from collections import defaultdict
import json
from . import token

def record(state, refs, call, now):
    ledger=state.setdefault('attempts',{})
    for i,ref in enumerate(refs):
        if not ref or ref[0]!=state.get('revision'): continue
        key=ref[1]
        if key not in state.get('plan',(None,{}))[1]: continue
        ledger[key]=dict(call=call,index=i,status='reconcile',until=now+3600)
    while len(ledger)>512:ledger.pop(next(iter(ledger)))


def outcome(status):
    if status=='completed':return 'verify'
    if status in ('failed','error','timeout','cancelled','interrupted','refused'):return 'recheck'
    return 'reconcile'


def settle(state,call,raw):
    try: data=json.loads(raw) if isinstance(raw,str) else raw
    except ValueError:return
    if not isinstance(data,dict):return
    import re
    rejected=('results' not in data and isinstance(data.get('error'),str) and
              re.match(r'Delegation budget for this one-shot run is exhausted \(\d{1,8}/\d{1,8} subagents used; delegation\.oneshot_max_children\)\.(?: |$)',data['error']))
    if rejected and call in state['calls'] and len(state['calls'][call])==2:
        import re
        m=re.search(r'[(](\d{1,8})/\d{1,8} subagents used;',data['error'])
        state['requested']=max(int(m[1]) if m else 0,state.get('requested',0)-state['calls'][call][1])
    results=defaultdict(list)
    if isinstance(data.get('results'),list):
        for r in data['results'][:64]:
            if isinstance(r,dict) and type(r.get('task_index')) is int:
                results[r['task_index']].append(outcome(r.get('status')))
    for a in state.get('attempts',{}).values():
        if a['call']!=call or a.get('pair') or a['status']!='reconcile':continue
        matches=results.get(a['index'],[])
        if len(matches)==1:a['status']=matches[0]
        elif rejected and not results:a['status']='recheck'

    if rejected and not results:return True
    return {i for i,v in results.items() if len(v)==1 and v[0] in ('verify','recheck')}

def observe(state,pair,status):
    for a in state.get('attempts',{}).values():
        if a.get('pair')==pair and a['status']=='running':a['status']='recheck' if status is None else outcome(status)


def disposition(state,key,now):
    a=state.get('attempts',{}).get(key)
    if not a:return None
    if a['status']=='running' and (a.get('lost') or a.get('pair') not in state['active']):return 'reconcile'
    return a['status']


def explain_locks(state,keys,issues,details):
    from .flow import holds
    if not any(code=='LOCK' for _,code in issues):return
    plan=state['plan'][1]
    data=state.get('analysis',{})
    rows=data.get('rows',data.get('partial_rows',[]))
    names={token(n['id']):n['id'] for n in rows}
    owners=[(k,l,'active') for _,k,l in state['active'].values()]
    owners.extend((tag[1],l,'pending') for _,entries in state['pending'].values() for tag,l in entries)
    owners.extend((k,l,'background') for k,l in holds(state))
    parents={n['parent'] for n in rows}
    owners.extend((token(n['id']),set(map(bytes.fromhex,n['writes']+n['reads'])),'local')
                  for n in rows if n['status']=='in_progress' and n['id'] not in parents)
    blocked={i for i,_ in issues}
    for i,k in enumerate(keys):
        if (i,'LOCK') in issues:
            for owner,resources,source in owners:
                if resources & plan[k][1]:
                    details.setdefault('locks',[]).append(dict(index=i,owner=names.get(owner),source=source))
                    if len(details['locks'])>=64:break
            details['handoff']='Wait for confirmed end; reconcile output and preserve prior QA verdict. Recheck affected IDs after change.'
            if len(details.get('locks',[]))>=64:break
        elif i not in blocked:owners.append((k,plan[k][1],'batch'))
