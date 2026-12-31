"""Backward task decomposition and tested composition over the current branch language."""
if __package__:
    from . import rpl_math as m
else:
    import rpl_math as m


def decompose(program,goals,inputs,*,methods=None,changes=(),depth=16):
    """Show unsatisfied ports even when there is no runnable plan. Never choose an ambiguous method."""
    m.require(type(depth) is int and 1<=depth<=48,"depth must be 1..48")
    plan=program.plan(goals,inputs,methods=methods)
    chosen={**(methods or {}),**plan['methods']}
    nodes={};needs={};errors=[];cycles=[];frontier=set()
    def visit(key,parents):
        if key in parents:
            cycles.append(list(parents[parents.index(key):])+[key])
            return
        if key in inputs or key in nodes:return
        if len(parents)>=depth:
            frontier.add(key)
            return
        options=nodes[key]=[]
        for op in program._ops.values():
            if op.output!=key or chosen.get(key,op.key)!=op.key:continue
            options.append(dict(method=op.key,inputs=list(op.ports),unit=op.spec['unit'],scope=op.spec['scope']))
            for k,u in op.ports.items():
                if k in inputs:
                    arg=inputs[k]
                    try:
                        unit=arg if isinstance(arg,str) else arg['unit'] if isinstance(arg,dict) else arg[1]
                        m.convert(1,unit,u)
                    except (ValueError,KeyError,TypeError,IndexError):
                        errors.append(dict(method=op.key,port=k,expected=u))
                elif k in chosen and k in plan['methods']:
                    output=program._ops[chosen[k]].spec['unit']
                    if m.unit(output)[0]!=m.unit(u)[0]:errors.append(dict(method=op.key,port=k,expected=u))
                needs.setdefault(k,{}).setdefault(u,[]).append(op.key)
                visit(k,parents+(key,))
    for key in plan['goals']:visit(key,())
    frontier.difference_update(nodes)
    affected=set(changes)
    for wave in plan['waves']:
        for k in wave:
            if affected.intersection(program._ops[chosen[k]].ports):affected.add(k)
    action=('correct_units' if errors else 'select_method' if plan['choices'] else
            'expand' if frontier else 'break_cycle' if cycles else 'supply_inputs' if not plan['ready'] else 'run')
    return dict(plan=plan,ready=action=='run',next_action=action,nodes=nodes,cycles=cycles,
                prerequisites={k:v for k,v in needs.items() if k not in inputs and k not in plan["methods"]},
                shared=sorted(k for k,v in needs.items() if sum(map(len,v.values()))>1),
                affected=sorted(affected&nodes.keys()),errors=errors,frontier=sorted(frontier),
                version=program.version)


def compose(program,name,goal,inputs,examples,*,scope,methods=None,output=None):
    """Extract an operation from a complete trace. Installation is atomic and examples are caller-supplied."""
    m.require(name not in program._ops,"choose a new operation name")
    m.require(all(isinstance(u,str) for u in inputs.values()),"map each input to its unit")
    d=decompose(program,goal,inputs,methods=methods,depth=48)
    m.require(d['ready'] and goal in d['plan']['methods'],"resolve the subproblem before composing")
    expr={key:key for key in inputs}
    for wave in d['plan']['waves']:
        for key in wave:
            fn=program._ops[d['plan']['methods'][key]]
            args=','.join(expr[p] for p in fn.ports)
            m.require(len(args)<=1024,"factor large expressions into smaller operations")
            expr[key]=fn.key+'('+args+')'
    return program.define(name,inputs,fn.spec['unit'],expr[goal],examples,scope=scope,output=output)
