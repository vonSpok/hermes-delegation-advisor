"""Safe, read-only recovery hints for unknown delegation issues."""


def recovery(issues, keys, plan, revision, uncertain):
    result = []
    for index in sorted({index for index, code in issues if code == 'UNKNOWN'}):
        if uncertain:
            reason, action = 'OWNERSHIP', 'VERIFY_OWNERS'
        elif revision is None:
            reason, action = 'NO_PLAN', 'REFRESH_PLAN'
        elif keys[index] not in plan:
            reason, action = 'UNMARKED', 'MARK_TASK'
        elif not plan[keys[index]][2].issubset(plan):
            reason, action = 'MISSING_INPUT', 'MARK_INPUTS'
        else:
            reason, action = 'UNKNOWN', 'RECHECK'
        result.append([index, reason, action])
    return result

def isolate(raw):
    """Quarantine malformed pending rows, never discard a potential running owner."""
    import json, re
    from . import snapshot, header, token
    from .analysis import parse
    obj=json.loads(raw) if isinstance(raw,str) else raw
    rows=obj['todos']
    if not isinstance(rows,list) or len(rows)>512 or len(json.dumps(obj,ensure_ascii=False))>262144:
        raise ValueError
    ids={r['id'] for r in rows}
    clean=[]; faults={}; unsafe=False
    for row in rows:
        key=row['id']; token(key)
        try:
            n=parse(row)
            snapshot(dict(revision=obj['revision'],todos=[row]))
        except (ValueError,TypeError,KeyError,RecursionError,OverflowError):
            if row['status'] not in ('pending','completed','cancelled','in_progress'):raise
            unsafe |= row['status']=='in_progress'
            field='header'; value='invalid'
            for part in header(row['content']).split()[1:]:
                name,_,v=part.partition('=')
                if name in ('a','r','w'):
                    try:parse(dict(row,content='DELEGATE '+part))
                    except ValueError:
                        field=name
                        if re.fullmatch(r'[A-Za-z0-9.,_:/-]{1,180}',v):value=v
                        break
            faults[key]=dict(id=key,field=field,value=value)
            clean.append(dict(row,status='cancelled',content='PLAN'))
            continue
        missing=[d for d in n['after'] if d not in ids]
        if missing:faults[key]=dict(id=key,field='a',value=','.join(missing)[:180])
        clean.append(row)
    return dict(obj,todos=clean),faults,unsafe


def guidance(details,state,ids):
    faults=state.get('faults',{})
    if not faults:return
    details['diagnostics']=sorted(faults.values(),key=lambda d:d['id'] not in ids)[:12]
    details['fix']='Correct marked rows via todo_list merge. DELEGATE w=src/x.py a=A,B: a only existing todo IDs, never file inputs. Keep actual prerequisites. Recheck after change only.'
    if state.get('unsafe_header'):details['fix']='Verify in-progress owner and repair header first. '+details['fix']
    for item in details.get('recovery',[]):
        if item[1]!='OWNERSHIP' and (ids[item[0]] in faults or state.get('unsafe_header')):
            item[1:]=['INVALID_ROW','FIX_HEADER']
