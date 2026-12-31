"""Guide project review, design studies and delivery using a common applicability snapshot."""
from pathlib import Path
import csv
if __package__:
    from . import rules33 as rules
else:
    import rules33 as rules


def build(view):
    rules.check(view)
    limits={};manual=[];refs={};subjects={}
    for item in view["items"]:
        if item["state"]!="governing":continue
        key=item["quantity"]
        if subjects.setdefault(key,item['subject'])!=item['subject']:
            raise ValueError("name quantities separately for distinct subjects")
        refs.setdefault(key,[]).append(item['id'])
        if item["limit"]:limits.setdefault(key,[]).append(item["limit"])
        else:manual.append(item['id'])
    return dict(revision=view['digest'],ready=view['ready'] and bool(refs),limits=limits,
                goals=sorted(refs),sources=refs,independent_checks=manual)


def next_action(view,program=None,inputs=None,*,methods=None,changes=(),audit=None,limit=6):
    if not 1<=limit<=50:raise ValueError("invalid review size")
    plan=build(view)
    if audit is not None and audit['revision']!=plan['revision']:raise ValueError("stale audit")
    if view['partial']:return dict(action="extract_sources",sources=view["partial"][:limit])
    if view['unlocated']:return dict(action="locate_reference",items=view["unlocated"][:limit])
    if view['conflicts']:return dict(action="resolve_conflicts",items=view['conflicts'][:limit])
    if not plan['ready']:return dict(action="review_scope",ids=view["pending"][:limit])
    if audit is not None:
        return dict(action=audit['next_action'],errors=audit['errors'][:limit])
    if program is None:return dict(action="model",goals=plan['goals'],manual=plan['independent_checks'])
    diag=program.decompose(plan["goals"],inputs or {},methods=methods,changes=changes)
    return dict(action=diag["next_action"],sources=plan["sources"],diagnostic=diag)


def solve(view,program,inputs,candidates,cases,objective,**options):
    plan=build(view)
    if not plan['ready'] or not plan['limits']:raise ValueError("resolve scope and supply numeric criteria first")
    result=program.study(inputs,candidates,cases,plan['limits'],objective,**options)
    return dict(result,scope=plan['revision'],source_map=plan['sources'],
                independent_checks=plan['independent_checks'],next_action='audit' if result['top'] else 'repair')


def register(view,path=None,*,capacity=None):
    if not build(view)['ready']:raise ValueError("resolve scope before issuing register")
    rows=[dict(document=x['path'],clause=x['clause'],value=x['quote'],applies_to=x['subject'])
          for x in view['items'] if x['state']=='governing']
    if capacity is not None and len(rows)>capacity:
        raise ValueError("review required: register capacity exceeded")
    if path is None:return rows
    path=Path(path)
    fields=list(rows[0])
    if path.suffix.lower()=='.csv':
        with path.open('w',newline='',encoding='utf8') as f:
            w=csv.DictWriter(f,fieldnames=fields)
            w.writeheader()
            w.writerows(rows)
        with path.open(encoding='utf8',newline='') as f:readback=list(csv.DictReader(f))
    elif path.suffix.lower()=='.xlsx':
        import openpyxl
        book=openpyxl.Workbook()
        sheet=book.active
        sheet.title="Requirements"
        sheet.append(fields)
        for row in rows:
            sheet.append(list(row.values()))
            for cell in sheet[sheet.max_row]:cell.data_type='s'
        book.save(path)
        book.close()
        book=openpyxl.load_workbook(path,read_only=True)
        try:
            it=iter(book.active.values)
            keys=next(it)
            readback=[dict(zip(keys,v)) for v in it]
        finally:book.close()
    else:raise ValueError("choose .csv or .xlsx")
    if rows!=readback:raise ValueError("register readback mismatch")
    return readback

def understand(prj,program,goals,inputs,*,methods=None,changes=(),depth=16,limit=3):
    """Translate calculation dependencies into evidence questions. No source is auto-approved."""
    if not 1<=limit<=10:raise ValueError("request 1..10 leads per input")
    graph=program.decompose(goals,inputs,methods=methods,depth=depth,changes=changes)
    items=rules.compile(prj)
    targets=graph['plan']['goals']
    questions={};needs={}
    for key in dict.fromkeys([*targets,*graph['prerequisites']]):
        page=rules.project.rank(prj,items,query=key.replace('_',' '),limit=limit)
        terms=set(rules.project._terms(key,prj['aliases']))
        leads=[v['id'] for v in page if terms.intersection(rules.project.tokens(v['text']))]
        if key in targets:questions[key]=dict(methods=graph['nodes'].get(key,[]),evidence=leads)
        if key in graph['prerequisites']:
            needs[key]=dict(can_derive=bool(graph["nodes"].get(key)),required_by=graph['prerequisites'][key],evidence=leads)
    return dict(questions=questions,inputs=needs,interfaces=prj['interfaces'],ready=graph['ready'],
                evidence_review_required=True,source_revision=prj['revision'],language_revision=program.version,
                next_action=graph['next_action'],conflicts=graph['plan']['choices'],units=graph['errors'],
                cycles=graph['cycles'],shared=graph['shared'],affected=graph['affected'],frontier=graph['frontier'])

def closeout(graph,archive,member,*,sheet,required=(),runs=(),confirm=None,aliases=None,
             columns=(1,2,3,4),first=2,limit=8):
    """Replay the selected scope on final bytes, including unused independent requirements."""
    import hashlib
    if not 1<=limit<=100:raise ValueError('invalid repair window')
    e=rules.evidence
    stale=[p for p,d in graph['sources'].items()
           if not Path(p).is_file() or hashlib.sha256(Path(p).read_bytes()).hexdigest()!=d]
    if stale:return dict(ready=False,action='rescan',sources=stale[:limit])
    rows=e.readback(archive,member,sheet=sheet,columns=columns,first=first)
    result=e.audit(graph,rows,required=required,runs=runs,confirm=confirm,aliases=aliases)
    pending=set(result['missing']+result['review']+result['ambiguous'])
    result['repair']=[(f['id'],Path(f['path']).name,f['location'],f['role'][:90])
                      for f in graph['facts'] if f['id'] in pending][:limit]
    result['action']=('extract_sources' if result['partial'] else 'review_interpretation' if result['review']
                      else 'repair_register' if pending else 'review_scope' if not result['ready']
                      else 'selected_coverage_passed')
    return result
