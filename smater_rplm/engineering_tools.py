"""Scoped extensions to the Session tool registry for the autonomous runner."""
import hashlib
import json

from .db import canonical
from .graph import EngineeringGraph

TOOLS=frozenset({'guide','source_map','candidates','bind','resolve','facts','spatial','independent','feasible','python','mcp'})

GUIDE="""Additional operations are jobs in a plan. Request {"op":"guide","name":"independent"} for exact tool specs.
source_map(offset?,limit?) prioritizes unsupported files and unbound requirements by file. Use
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

def _execute(session,op,args):
    from . import independent, feasible, spatial, isolation
    graph=session.graph
    if op=='mcp':
        if session.mcp is None:
            raise ValueError('no MCP tools available')
        return session.mcp(args['spec'])
    if op=='guide':
        return {'instructions':{'independent':independent,'spatial':spatial,
                       'feasible':feasible,'python':isolation}[args['name']].GUIDE}
    if op in ('source_map','candidates','bind','resolve'):
        return getattr(graph,op)(**args)
    if op=='facts':
        return graph.query(**args)
    if op=='spatial':
        return spatial.inspect(session.project.root,args['spec'])
    if op=='python':
        if session.remote is None:
            raise ValueError('no isolated task runtime')
        spec=args['spec']
        response=(session.remote.review(spec,args['_review'])
                  if '_review' in args else session.remote(spec))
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
    try:
        result=_execute(session,op,args)
        body=canonical(result).encode()
        if len(body)>4300:
            blob=session.rt.memory.put_blob(body)
            result={**{k:result[k] for k in ('status','tests','refs','artifacts','next','cell_digest',
                         'node','incumbent','cost','readback') if k in result},'blob':blob,
                         'truncated':True,'preview':body[:1850].decode(errors='ignore'),
                         'hint':'Use recall(job, offset) or request a smaller page.'}
        response=dict(result,tool=op)
    except (ValueError,KeyError,TypeError,RuntimeError,ArithmeticError,OSError,IndexError) as exc:
        response=dict(tool=op,status='FAIL',error=str(exc)[:260])
    if op=='independent':
        spec=args.get('spec')
        kind=spec.get('kind') if isinstance(spec,dict) else None
        response['scope']=canonical([kind,args.get('case','default')])
    return response
