"""Bounded, advisory-only task decomposition and dependency diagnostics."""
import re
from collections import defaultdict, deque


def diagnose(nodes):
    """Return candidate signals without mutating input or disclosing its content."""
    result = []
    def emit(code, ids, action, confidence='candidate'):
        if len(result) < 64:
            result.append(dict(code=code, nodes=list(ids), confidence=confidence, action=action))

    by_id = {n['id']: n for n in nodes}
    parents = {n.get('parent') for n in nodes if n.get('parent') is not None}
    leaves = [n for n in nodes if n['id'] not in parents and n['status'] in ('pending','in_progress')]
    leaf_ids = {n['id'] for n in leaves}
    for n in leaves:
        text = n.get('text', '').lower()
        title,sep,body=text.partition(':')
        body=body if sep else text
        parts=re.split(r'[,;]|[.!?]\s+|\s+(?:и|and)\s+',body.strip().rstrip('.'))
        # Distinguish deliverables from field lists and explicitly linked steps.
        linked=re.search(r'\b(?:затем|потом|после|сначала|then|before|after|его|её|их|it|them|провер\w*|тест\w*|tests?|qa)\b',body)
        fields=sep and re.search(r'\b(?:ключ\w*|пол[яе]|атрибут\w*|параметр\w*|объект\w*|формат\w*|fields?|keys?|columns?|schema|record)\b',title)
        actions=sum(bool(re.match(r'\s*(?:[а-яё]{3,}ть(?:ся)?|build|design|implement|create|write|prepare|develop|generate|collect|update|analyze)\s+\S',p)) for p in parts)
        work_title=sep and re.search(r'\b(?:оркестратор|модул\w*|команда|направлен\w*|задач\w*|компонент\w*|работ\w*|tasks?|modules?|components?|workstreams?)\b',title)
        listing=work_title and 3<=len(parts)<=12 and all(0<len(p.split())<=3 for p in parts) and not actions
        if actions>=2:
            objects=[word for p in parts for word in set(p.split()[1:]) if len(word)>3]
            linked=linked or len(objects)!=len(set(objects)) or re.search(r'\b(?:определить|уточнить|выяснить|identify|determine)\b',body)
        orchestration=(not linked and not fields and (listing or actions>=2)
                       and n.get('type') not in ('qa','review','test'))
        if len(n.get('parts', [])) >= 2 or orchestration:
            emit('COMPOSITE', [n['id']], 'SPLIT')

    # Incomplete references, duplicate identifiers, and cycles invalidate graph
    # assumptions. Do not infer independence or offer topology changes then.
    complete = len(by_id) == len(nodes) and all(
        p in by_id for n in nodes for p in n.get('after', []))
    preds = {n['id']: set(n.get('after', [])) & by_id.keys() for n in nodes}
    succ = defaultdict(set)
    indegree = {i: len(p) for i, p in preds.items()}
    for i, ps in preds.items():
        for p in ps:
            succ[p].add(i)
    queue = deque(i for i in by_id if indegree[i] == 0)
    order = []
    while queue:
        i = queue.popleft()
        order.append(i)
        for j in sorted(succ[i]):
            indegree[j] -= 1
            if not indegree[j]:
                queue.append(j)
    valid = complete and len(order) == len(by_id)
    ancestors = {}
    if valid:
        for i in order:
            ancestors[i] = set(preds[i])
            for p in preds[i]:
                ancestors[i].update(ancestors[p])

    def conflict(a, b):
        ar, aw = set(a.get('reads', [])), set(a.get('writes', []))
        br, bw = set(b.get('reads', [])), set(b.get('writes', []))
        return bool(aw & (br | bw) or bw & ar)

    def independent(a, b):
        return a not in ancestors[b] and b not in ancestors[a]

    if valid:
        for n in leaves:
            i = n['id']
            direct = sorted(preds[i] & leaf_ids)
            why = n.get('why', 'unknown')
            is_qa = n.get('type', '').lower() in ('qa', 'test', 'review')
            for p in direct:
                if why in ('', 'unknown'):
                    emit('UNEXPLAINED_EDGE', [p, i], 'CLUSTER')
                    # A second path still enforces ordering; resource evidence is
                    # a reason to keep ordering even if why is absent.
                    alternate = any(p in ancestors[q] for q in preds[i] if q != p)
                    if not is_qa and not alternate and not conflict(by_id[p], n):
                        emit('HIDDEN_PARALLELISM', [p, i], 'REMOVE_BARRIER')
                if why == 'data' and by_id[p].get('contract') == 'unknown':
                    emit('CONTRACT_OPPORTUNITY', [p, i], 'EXTRACT_CONTRACT')
            if len(direct) >= 2 and not is_qa and why in ('', 'unknown') and all(not conflict(by_id[p], n) for p in direct):
                emit('JOIN_BARRIER', direct + [i], 'REMOVE_BARRIER')

        writers=defaultdict(set);users=defaultdict(set)
        for n in leaves:
            for key in n['writes']:writers[key].add(n['id'])
            for key in n['reads']+n['writes']:users[key].add(n['id'])
        seen=set()
        for key in sorted(writers):
            for i in sorted(writers[key]):
                for j in sorted(users[key]):
                    pair=tuple(sorted((i,j)))
                    if i!=j and pair not in seen and independent(i,j):
                        seen.add(pair);emit('RESOURCE_CONFLICT',pair,'ISOLATE','fact')
                    if len(result)>=64:break
                if len(result)>=64:break
            if len(result)>=64:break

        # Longest predecessor path, iterative even for 512-node chains.
        paths = {}
        for i in order:
            paths[i] = max((paths[p] for p in preds[i]), key=len, default=[]) + [i]
            if len(paths[i]) >= 5 and all(x in leaf_ids for x in paths[i]):
                if len(paths[i]) == 5:
                    emit('DEEP_CHAIN', paths[i], 'FLATTEN')
            if len(paths[i]) >= 3 and all(by_id[x].get('why') == 'data' for x in paths[i][-2:]):
                if len(paths[i]) == 3:
                    emit('DATA_CHAIN', paths[i], 'PIPELINE')

        groups = defaultdict(list)
        for n in leaves:
            if n.get('size') == 'S' and n.get('type') and n.get('type', '').lower() not in ('qa', 'test', 'review'):
                groups[(n.get('parent'), n['type'])].append(n)
        for group in groups.values():
            # A single conflicting or ordered pair makes the whole group unsafe.
            if len(group) >= 4 and all(independent(a['id'], b['id']) and not conflict(a, b)
                    for pos, a in enumerate(group) for b in group[pos + 1:]):
                ids = [n['id'] for n in group]
                emit('OVER_FRAGMENTATION', ids, 'MERGE')
                emit('BATCH_OPPORTUNITY', ids, 'BATCH')

    contexts = defaultdict(list)
    for n in leaves:
        if n.get('context'):
            contexts[n['context']].append(n['id'])
    for ids in contexts.values():
        if len(ids) >= 3:
            emit('REPEATED_CONTEXT', ids, 'CLUSTER')
    return result