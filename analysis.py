"""Pure plan projection. No plan prose survives the analysis pass."""
import json
from graphlib import TopologicalSorter, CycleError
from . import token, header, group, resource

LISTS={'a':'after','r':'reads','w':'writes','parts':'parts'}
FLAGS={'size','type','why','contract','context','execution'}

def parse(row):
    key=row['id']; token(key)
    status=row['status']; text=row['content']; parent=row.get('parent')
    if parent is not None: token(parent)
    if status not in ('pending','in_progress','cancelled','completed') or not isinstance(text,str):
        raise ValueError
    line=header(text); tag,_,attrs=line.partition(' ')
    marked=tag in ('DELEGATE','PLAN','L4')
    n=dict(id=key,parent=parent,status=status,marked=marked,reads=[],writes=[],after=[],text=text)
    if not marked:
        if text.split(None,1)[:1] in (['PLAN'],['DELEGATE'],['L4']): raise ValueError
        return n
    n['text']=text.partition('\n')[2]
    if attrs.startswith('{') and tag!='PLAN':
        x=json.loads(attrs);n.update(writes=x['locks'],after=x['after'])
        group(n['writes'],resource);group(n['after']);return n
    seen=set()
    for attr in attrs.split():
        k,v=attr.split('=',1)
        if k in seen:raise ValueError
        seen.add(k)
        if k in LISTS:
            items=v.split(',');group(items, resource if k in ('w','r') else token);n[LISTS[k]]=items
        elif k in FLAGS:
            token(v);n[k]=v
        elif k in ('seconds','costs'):
            import math
            values=v.split(',')
            if len(values)!=(1 if k=='seconds' else 6):raise ValueError
            values=[float(x) for x in values]
            if any(not math.isfinite(x) or x<0 or x>86400 for x in values):raise ValueError
            if k=='seconds' and values[0]==0 or k=='costs' and values[4]>1:raise ValueError
            n[k]=values[0] if k=='seconds' else values
        else:raise ValueError
    if n.get('execution','flexible') not in ('local','external','flexible'):raise ValueError
    return n

def project(result):
    obj=json.loads(result) if isinstance(result,str) else result
    rows=[parse(r) for r in obj['todos']]
    from .signals import diagnose
    issues=diagnose(rows)
    from .prose import annotate
    annotate(rows)
    for n in rows:
        n['chars']=len(n['text'])
        n['text']=''
        for k in ('reads','writes','parts'):
            if k in n:n[k]=[(token if k=='parts' else resource)(v).hex() for v in n[k]]
        if 'context' in n:n['context']=token(n['context']).hex()
    return rows,issues

def fingerprint(todos):
    from hashlib import sha256
    return sha256(json.dumps(todos,sort_keys=True).encode()).digest()


def capture(state,result,now,original=None):
    raw=result if isinstance(result,str) else json.dumps(result)
    if len(raw)>262144: raise ValueError
    obj=json.loads(raw)
    source=json.loads(original) if isinstance(original,str) else original
    digest=fingerprint((source or obj)['todos'])
    prev=state.get('analysis',{})
    rev=state['revision']
    state.pop('analysis',None)
    if prev.get('rev')==rev:
        if prev.get('digest')!=digest:
            state['analysis']=dict(rev=rev,error='AMBIGUOUS')
        else:state['analysis']=prev
        return
    data=state['analysis']=dict(rev=rev,digest=digest,error='INVALID')
    rows,issues=project(obj)
    ids={n['id'] for n in rows}
    missing={n['id']:sorted(set(n['after']+([n['parent']] if n['parent'] else []))-ids) for n in rows}
    missing={k:v for k,v in missing.items() if v}
    if missing:
        data['missing_inputs']=missing
        data['partial_rows']=rows
    for graph in ({n['id']:n['after'] for n in rows},
                  {n['id']:[n['parent']] if n['parent'] else [] for n in rows}):
        if any(k not in ids for deps in graph.values() for k in deps):
            data['error']='MISSING_INPUT';return
        try:tuple(TopologicalSorter(graph).static_order())
        except CycleError:
            data['error']='CYCLE';return
    completed={n['id'] for n in rows if n['status']=='completed'}
    waiting={n['id'] for n in rows if n['status']=='pending' and not completed.issuperset(n['after'])}
    by={n['id']:n for n in rows}
    closed=False
    for n in rows:
        parent=n['parent']
        while parent:
            p=by[parent]
            if not completed.issuperset(p['after']) or p['status'] in ('completed','cancelled'):
                if n['status']=='pending' and p['status'] in ('completed','cancelled'):closed=True
                waiting.add(n['id']);break
            parent=p['parent']
    old=prev.get('waiting',set())
    data.update(closed=closed,rows=rows,issues=issues,waiting=waiting,opened=old-waiting,at=now,error=None)
