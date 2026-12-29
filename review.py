def before(shape):
    choices={'coupled':'direct','mechanical':'batch_tools','independent':'compare_team'}
    if not isinstance(shape,str) or shape not in choices:raise ValueError('unknown work shape')
    return dict(choice=choices[shape],independent_qa='retain',
                rule='Compare longest branch plus handoff, integration and QA against direct work before splitting.')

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
