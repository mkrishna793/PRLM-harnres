"""Scoped extensions to the Session tool registry for the autonomous runner."""
import hashlib
import json

from .db import canonical
from .graph import EngineeringGraph

TOOLS=frozenset({'guide','source_map','candidates','bind','resolve','facts','spatial','independent','feasible','python','mcp'})

GUIDE="""Additional operations are jobs in a plan. Request {"op":"guide","name":"independent"} for exact tool specs.
source_map(offset?,limit?,path?) prioritizes unsupported files and unbound requirements by file. Use
candidates(path?,offset?,limit?) for exact passages. Neither tool clears reviews.
bind(items:[{name,ref,quote,offset?,unit?}]) stores exact observed evidence. Include source offset for repeated
quotes. For a quantity include the whole number and unit as quote and the target unit as unit.
facts(name?,offset?,limit?,history?) retrieves active graph evidence. Scope names by case and quantity.
resolve(name,ref,reason) requires inspection of all alternatives and explicit revision authority.
independent(spec,case?) checks dc_network, pump_line, open_channel, simple_beam or mesh_convergence claims.
Use distinct case labels per asset and load. Failed checks must be corrected under the same label and kind.
feasible(spec) searches constrained designs or compares candidate scenarios. spatial(spec) inspects drawings,
compares explicit dimensions or aligns views. Each accepts guide(name). In independent and feasible use
{"$fact":"name"} to insert a normalized quantity, add "numeric":true for a raw magnitude in its stored unit.
Supply save_as on that job to link the successful result to those inputs in the graph.
python(spec:{code,tests,artifacts?,timeout?}) executes fresh Python in the PLE task only. Use guide(name="python").
Read the exact project paths, use tests, inspect failures, then repair. Include all requested output paths in
one successful tested artifact manifest. Use files under /tmp to split a large implementation into modules.
"""

def _expand(graph,spec):
    refs=set()
    parents=set()
    def walk(x):
        if isinstance(x,list):
            return [walk(v) for v in x]
        if not isinstance(x,dict):
            return x
        if '$fact' not in x:
            return {k:walk(v) for k,v in x.items()}
        if set(x)-{'$fact','numeric'} or type(x.get('numeric',False))!=bool:
            raise ValueError('unexpected field in graph reference')
        node=graph.query(x['$fact'])
        if node['status']!='ACTIVE' or len(node['nodes'])!=1:
            raise ValueError('stale, missing or conflicting field')
        data=node['nodes'][0]
        if data['kind']!='source' or 'unit' not in data:
            raise ValueError('only normalized source quantities can be substituted')
        refs.add(data['ref'])
        parents.add(data['name'])
        return data['value'] if x.get('numeric') else f"{data['value']} {data['unit']}"
    return walk(spec),sorted(parents),sorted(refs)

_GUIDE_SUMMARIES = {
    "read":"Text by exact indexed path (V2) or by source ref.",
    'work': 'Register work including tested analysis. See guide(name=work) for method changes.',
    'cite': 'Bind exact observed evidence via cite(name,id) or bind(items:[{name,ref,quote,offset?,unit?}]).',
    'calc': 'Quick SI dimensional calculation (dc|beam|pump|runoff|heat) with candidate IDs or "@bound_fact".',
    'trade': 'Pareto frontier over finite options (dc|beam|pump|runoff|heat) with limits and min/max objectives.',
    'independent': 'Independent checks for 5 built-in kernels: dc_network, pump_line, open_channel, simple_beam, mesh_convergence.',
    'feasible': 'Search constrained designs or compare candidate scenarios with $fact substitutions.',
    'spatial': 'Inspect drawings, compare explicit dimensions, align views, scan or OCR.',
    'python': 'Run isolated Python with tests, artifacts, patch/prefix reuse, and save_as for analysis work items.',
    'delegate': 'delegate(name) for one registered branch vs reason(question) for ad-hoc subquestions.',
    'notebook': 'Page notebook sections: hits, facts, work, history, or goal.',
    'source_map': 'Prioritize unsupported/unbound files with source_map and candidates.',
    'engines': 'Query/run CAD, circuit, Modelica, FEA, and MDO engines via engine_info and engine.',
    'vision': 'Visual inspection (atlas, focus, crop, view, spatial) with max 2 images/turn and next_views paging.',
    'bounds': 'Source-backed min/max, fixed dimensions, assumptions, independent review.',
    'delivery': 'Root artifact manifest outputs and independent delivery_review PASS/REVISE readback.',
    'memo': 'Save or find shared notes. {"op":"memo","key":"load","kind":"decision","value":"Use governing load case"}',
    'pipeline': '{"op":"pipeline","steps":[{"op":"search","query":"load"},{"op":"read","ref":"$0.hits[0].ref"}]}. For serial Python see mode="build".',
    'manual': 'manual() for full guide and legacy reference; manual(kind) for calc kernel units.',
}

_STATIC_GUIDES = {
    'work': (
        'work(items:[{name,kind,title?,needs?,target?,kernel?,limits?}]) registers obligations with revisable methods '
        '(max 48/call, no deletion after failure). Target defaults to name.\n'
        'Kinds & closing rules:\n'
        '- source: closed by bind(items:...) or cite(name,id) producing an ACTIVE eng_nodes source.\n'
        '- calc / trade: kernel (required for trade, dc|beam|pump|runoff|heat) and limits:[output names]; closed by calc (PASS) or trade (FEASIBLE).\n'
        '- check: closed ONLY by independent(..., save_as=<target>) PASS for the 5 built-in kernels '
        '(dc_network, pump_line, open_channel, simple_beam, mesh_convergence).\n'
        '- analysis: closed by tested python(..., save_as=<target>) with status=PASS and tests=PASS; '
        'use analysis for general numeric/forensic Python verification instead of fake calc/check kernels.\n'
        '- file: target is an absolute task output path; closed by root python artifact manifest.\n'
        '- app: closed by a trusted host readback probe.\n'
        '- group: requires needs:[child names]; closed when all children close.'
    ),
    'cite': (
        'cite(name, id): binds an integer candidate ID currently shown in the notebook hits page into the graph.\n'
        'bind(items:[{name, ref, quote, offset?, unit?}]): binds exact observed text from a previously observed ref. '
        'Include offset for repeated quotes. For a quantity include the full number and unit as quote and target unit as unit.'
    ),
    'calc': (
        'calc(name, kind, inputs, limits?): evaluates a single SI dimensional kernel. '
        'Inputs accept integer candidate IDs from notebook hits or "@bound_fact" references, e.g. '
        '{"op":"calc","kind":"dc","name":"duty","inputs":{"v":1,"r":2},"limits":{"current":["<=",3]}}.\n'
        'Kernels: dc(v,r), beam(load,length,E,I), pump(flow,head,rho,eta), runoff(C,intensity,area), heat(mass_flow,cp,rise). '
        'Call manual(kind) for exact units and output names.'
    ),
    'trade': (
        'trade(name, kind, options, limits, objectives): exact Pareto nondominated set over 1..512 options '
        'using options instead of inputs and objectives e.g. {"power":"min"}. '
        'Kernels: dc, beam, pump, runoff, heat. Call manual(kind) for exact units and outputs.'
    ),
    'delegate': (
        'delegate(name): spawns a child for one registered non-file/non-app work branch (must be the only job in the plan). '
        'reason(question, cases?): spawns a child for an ad-hoc scoped subquestion. '
        'Both run in the same Smater scheduler budget. Never use native/external agents.'
    ),
    'read': (
        'Use read(ref,offset=0,limit=1200) with a search result ref for a citable region. '
        'In V2 read(path,offset=0,limit=1200) accepts indexed UTF-8 text such as /filesystem/data.txt. '
        'Offsets count characters. Follow next_offset. For spreadsheets and drawings use candidates or SDK.'
    ),
    'notebook': (
        'V2 triage and packages take 1..40 rows. Follow next. Goal pages use 100..2200 characters. '
        'notebook(section="hits"|"facts"|"work"|"history"|"goal", query?, offset?): '
        'pages project candidates (hits), bound graph facts (facts), obligation DAG queue (work), '
        'prior child job ids/digests (history), or full task prompt (goal).'
    ),
    'source_map': (
        'source_map(offset?, limit?: 1..40, path?: exact indexed path): prioritizes unsupported files and unbound requirements. '
        'candidates(path?, offset?, limit?: 1..20): returns exact passages from a file.'
    ),
    'engines': (
        'engine_info(): list installed engine availability. engine_info(engine, model?): example syntax. '
        'engine(engine, inputs): execute engine. Supported engines: '
        'build123d, pyspice, xyce, openmodelica, calculix, code_aster, pymapdl, openmdao, pymoto, pyoptsparse. '
        'Missing engines return UNKNOWN.'
    ),
    'vision': (
        'Visual tools: atlas(path,page), focus(path,page,bbox,dpi), crop(path,page,bbox,dpi), '
        'view(path,view:"xy"|"xz"|"yz"), spatial(spec with scan:true or ocr:true). '
        'Max 2 images per turn; extra image jobs auto-page via next_views. '
        'Cite visual pages on finish as visual:<sha256>:<page>.'
    ),
    'bounds': 'See the active engineering controller for the bounds guide.',
    'delivery': (
        'Only the root may write delivery files via python(spec:{code,tests,artifacts:[...]}). '
        'Finish with outputs:[absolute task paths] matching the last tested python manifest. '
        'A separate delivery_review child reopens every file with data = [p.read_bytes() for p in OUT], '
        'runs fresh tests with NO artifact writes, and finishes with verdict PASS or REVISE, refs, and answer.'
    ),
    'manual': (
        'manual(): returns the modern controller guide, available guide names, and legacy tool reference. '
        'manual(kind): returns exact input/output SI units for calc/trade kernel kind (dc|beam|pump|runoff|heat).'
    ),
    'memo': (
        'memo(action:"set"|"batch"|"list"|"search", ...): persists bounded structured notes (<=280 chars) in wm_notes. '
        'set: {key, kind, value, refs?, status?}. batch: {items:[1..16 note dicts]}. '
        'list: {kind?, status?, offset?, limit?}. search: {query, offset?, limit?}. '
        'kinds: requirement, interpretation, assumption, decision, risk, result. '
        'statuses: open, verified, resolved. refs must be observed sources. '
        'Example {"op":"memo","key":"limit","kind":"requirement","value":"Confirm design loads"}. '
        'Non-empty working memory surfaces a compact digest in the notebook packet and checklist in delivery_review.'
    ),
    'pipeline': (
        'pipeline(steps:[1..8 step dicts], on_error?:"stop"|"continue"): executes deterministic sequential tool steps '
        'in one turn (e.g. search -> read -> bind -> memo, or notebook(section="hits") -> cite(name,id:"$0.hits[0].id")). '
        'Use "$0.hits[0].ref" style references to earlier steps. '
        'Optional expect:{status?, tests?, non_empty?, contains?:[path,substr]} supports nested dot/index paths '
        '(e.g. "ocr.text", "hits[0].snippet"). Optional fallback:{op,...} runs once if primary fails. '
        'Clipped outputs are offloaded to a lossless blob (recall(job,offset)). '
        'Disallowed inside pipeline: reason, delegate, subagent, mcp, work, pipeline, next_views, audit, recall, goal, '
        'and python jobs with spec.artifacts. '
        'Example {"op":"pipeline","steps":[{"op":"search","query":"load"},{"op":"read","ref":"$0.hits[0].ref"}]}. '
        'Root only: use mode="build", artifacts:[paths] at pipeline level, steps:[{op:"python",spec:{code,tests or checks}},...]. '
        'Stages share names and OUT in one fail-fast Python cell. Test each step. One write manifest, then independent review.'
    ),
}


def tool_guides():
    """Return the unified TOOL_GUIDES mapping with lazy delegation to module GUIDE constants."""
    from . import independent, feasible, spatial, isolation
    return {
        **_STATIC_GUIDES,
        'independent': independent.GUIDE,
        'spatial': spatial.GUIDE,
        'feasible': feasible.GUIDE,
        'python': (isolation.GUIDE.rstrip() +
                   '\nUse spec.checks for generated tests, e.g. [{"var":"stress","finite":true,"min":0,"max":10,"unit":"MPa"}] '
                   'or [{"out":0,"csv":["id","value"]}]. Supply actual project limits. '
                   'For existing outputs omit artifacts and use spec.recheck=true plus checks or tests reading every OUT path. '
                   'Use memo(action="list") for automatic and explicit notes. python(language=true,spec=...) loads PROGRAM. See manual(section=rpl).'
                   '\nSupply save_as=<target> (or work=<target>) on op="python" to close a '
                   'kind="analysis" work item when status=="PASS" and tests=="PASS".'),
    }


TOOL_GUIDES = sorted(set(_STATIC_GUIDES) | {'independent', 'spatial', 'feasible', 'python'})


def _execute(session,op,args):
    from . import independent, feasible, spatial
    graph=session.graph
    if op=='mcp':
        if session.mcp is None:
            raise ValueError('no MCP tools available')
        return session.mcp(args['spec'])
    if op=='guide':
        guides=tool_guides()
        name=args.get('name')
        if name is None or name in ('index','all',''):
            return {'tool':'guide','available':sorted(guides),'directory':_GUIDE_SUMMARIES}
        if name not in guides:
            return {'tool':'guide','status':'FAIL','error':f"unknown guide '{name}'",
                    'available':sorted(guides)}
        return {'instructions':guides[name],'name':name}
    if op in ('source_map','candidates','bind','resolve'):
        return getattr(graph,op)(**args)
    if op=='facts':
        return graph.query(**args)
    if op=='spatial':
        if "spec" in args and len(args)!=1:
            raise ValueError("Use spatial(spec={...}) or a flat locator, without mixing fields")
        spec=args.get("spec",args)
        if (isinstance(spec,dict) and spec.get("ocr") is True and "bbox" not in spec
                and "compare" not in spec and "align" not in spec):
            # Preserve the crop limit. Offer ranked regions for an explicit second read.
            result=spatial.inspect(session.project.root,dict(spec,ocr=False,scan=True))
            return dict(result,status="REVIEW",ocr_performed=False,
                        hint="OCR needs a bbox. Inspect crops and retry spatial(spec={path,page,bbox,ocr:true}).")
        return spatial.inspect(session.project.root,spec)
    if op=='python':
        if session.remote is None:
            raise ValueError('no isolated task runtime')
        spec=args['spec']
        response=(session.remote.review(spec,args['_review'])
                  if '_review' in args else session.remote(spec))
        if args.get("_recheck"):
            files=args["_review"]
            response=dict(response,manifest_recheck=True)
            if (response.get("status")!="PASS" or response.get("tests")!="PASS" or
                    response.get("readback")!=[item["sha256"] for item in files]):
                response.update(status="FAIL",artifacts=[],error="Manifest recheck failed. Inspect files before rebuilding.")
            else:
                response.update(artifacts=files)
        if '_review' in args and response.get('status')=='PASS':
            receipts=[s[13:] for s in str(response.get("output","")).splitlines() if s.startswith("SMATER_PROOF ")]
            if len(receipts)==1 and len(receipts[0])<=4096:
                try:
                    proof=json.loads(receipts[0])
                    if isinstance(proof,dict):response=dict(response,proof=proof)
                except (ValueError,RecursionError):pass
            records=[s[14:] for s in str(response.get("output","")).splitlines() if s.startswith("SMATER_CLAIMS ")]
            if (len(records)==1 and len(records[0].encode())<=8192 and
                    response.get("proof",{}).get("claims")==hashlib.sha256(records[0].encode()).hexdigest()):
                try:
                    claims=json.loads(records[0])
                    if isinstance(claims,dict):response=dict(response,claim_evidence=claims)
                except (ValueError,RecursionError):pass
            lines=[s[len('SMATER_OBS '):] for s in str(response.get('output','')).splitlines()
                   if s.startswith('SMATER_OBS ')]
            if len(lines)==1:
                try:
                    obs=json.loads(lines[0],parse_constant=lambda _:None)
                    if isinstance(obs,dict):response=dict(response,observations=obs)
                except (ValueError,RecursionError):
                    pass
        return dict(response,cell_digest=hashlib.sha256(canonical(spec).encode()).hexdigest())
    spec,parents,refs=_expand(graph,args['spec'])
    result=(independent.verify if op=='independent' else feasible.optimize)(spec)
    if args.get('save_as') and result.get('status') in ('PASS','FEASIBLE'):
        if not parents:
            raise ValueError('save_as needs at least one $fact source')
        result['node']=graph.derive(args['save_as'],parents,{'op':op,'spec':spec,'response':result})
    return dict(result,refs=refs,bound_inputs=parents)

def dispatch(session,frame):
    args=frame.inputs.copy()
    op=args.pop('op')
    args.pop('_step',None)
    args.pop('_scope',None)
    if op=='python':
        args.pop('save_as',None)
        args.pop('work',None)
    try:
        result=_execute(session,op,args)
        if op=='python' and 'Output unchanged since' in str(result.get('output','')):
            result=dict(result,hint='For the last tested files omit artifacts and use spec.recheck=true with checks or tests.')
        body=canonical(result).encode()
        if len(body)>2800:
            blob=session.rt.memory.put_blob(body)
            result={**{k:result[k] for k in ('status','tests','refs','artifacts','next','cell_digest',
                         'node','incumbent','cost','readback','manifest_recheck','observations','proof','claim_evidence','error','ocr_performed') if k in result},'blob':blob,
                         'truncated':True,'preview':body[:1200].decode(errors='ignore'),
                         'hint':('OCR needs a bbox. Inspect crop hints with recall(job, offset).' if result.get('ocr_performed') is False
                                 else 'Use recall(job, offset) or request a smaller page.')}
        response=dict(result,tool=op)
    except (ValueError,KeyError,TypeError,RuntimeError,ArithmeticError,OSError,IndexError) as exc:
        response=dict(tool=op,status='FAIL',error=str(exc)[:260])
    if op=="python" and args.get("_recheck"):
        response["manifest_recheck"]=True
    if op=='independent':
        spec=args.get('spec')
        kind=spec.get('kind') if isinstance(spec,dict) else None
        response['scope']=canonical([kind,args.get('case','default')])
    return response
