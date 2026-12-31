def wave_strategy(issues, types, deferred):
    if issues or deferred:
        return dict(choice='waves', reason='Resolve blocked work, then reassess only the next wave.')
    if len(types) < 2:
        return dict(choice='direct', reason='Prefer direct work unless an independent owner or QA is required.')
    if all(kind=='mechanical' for kind in types):
        return dict(choice='batch', reason='Batch independent calls in one turn; skip extra handoffs.')
    return dict(choice='team', reason='Compare turns: longest branch + handoff, integration and QA vs direct.')


def before(shape):
    choices={'coupled':'direct','mechanical':'batch_tools','independent':'compare_team'}
    if not isinstance(shape,str) or shape not in choices:raise ValueError('unknown work shape')
    return dict(choice=choices[shape],independent_qa='retain',
                rule='Compare turns to acceptance: longest branch + handoff, integration and QA vs direct.')

RETEST=('defect','old','new','negative','positive','author','reviewer','prior','report')
def retest(d):
    from . import token
    if not isinstance(d,dict) or set(d)!=set(RETEST):raise ValueError('incomplete retest')
    for value in d.values():token(value)
    for a,b in [('old','new'),('negative','positive'),('author','reviewer'),('prior','report')]:
        if d[a].casefold()==d[b].casefold():raise ValueError('distinct '+a+' and '+b+' required')
    return dict(defect=d['defect'],baseline=d['old'],target=d['new'],checks=[d['negative'],d['positive']],
        reviewer=d['reviewer'],preserve=d['prior'],write=d['report'],independent_required=True,
        scope='Reproduce on baseline; check both cases on target plus impacted interfaces and all mandatory QA. Reuse only current unaffected evidence; expand if uncertain. Verify identities and versions independently; not approval.')
