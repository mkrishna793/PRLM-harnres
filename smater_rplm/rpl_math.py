"""Small typed arithmetic interpreter. No dynamic Python execution or imports from a plan."""
import ast
from functools import lru_cache
import hashlib
import json
import math
import operator
import re

def require(value, message):
    if not value:
        raise ValueError(message)

def encode(x):
    return json.dumps(x,sort_keys=True,allow_nan=False,separators=(",",":"))

def digest(x):
    return hashlib.sha256(encode(x).encode()).hexdigest()

def name(x):
    require(isinstance(x,str) and re.fullmatch("[A-Za-z][A-Za-z0-9_]{0,47}",x),"invalid operation or port name")
    return x

def number(x):
    require(type(x) in (float,int) and abs(x)<=1e150 and math.isfinite(x),"finite numeric scalar required")
    return float(x)

# m, kg, s, A, K, currency. Absolute temperature needs a separate affine conversion.
U={}
def units(dim, **scales):
    for key,v in scales.items():
        U[key]=(tuple(dim),v)
units([0]*6,**{"1":1,"%":.01,"rad":1})
units([1,0,0,0,0,0],m=1,mm=.001,cm=.01,ft=.3048,inch=.0254,**{"in":.0254})
units([2,0,0,0,0,0],m2=1,mm2=1e-6,ft2=.3048**2,**{"ft²":.3048**2,"m²":1})
units([3,0,0,0,0,0],m3=1,**{"m³":1},L=.001,gal=.003785411784)
units([4,0,0,0,0,0],m4=1,mm4=1e-12)
units([0,1,0,0,0,0],kg=1,g=.001)
units([0,0,1,0,0,0],s=1,day=86400,days=86400,week=604800,weeks=604800, h=3600,min=60)
units([0,0,2,0,0,0],s2=1)
units([0,0,0,1,0,0],A=1,kA=1000,mA=.001)
units([0,0,0,0,1,0],K=1,delta_degC=1,delta_degF=5/9)
units([0,0,0,0,0,1],USD=1)
units([1,1,-2,0,0,0],N=1,kN=1000,kip=4448.2216152605,lbf=4.4482216152605)
units([-1,1,-2,0,0,0],Pa=1,kPa=1000,MPa=1e6,GPa=1e9,bar=1e5,psi=6894.757293168,psf=47.88025898,ksi=6894757.293168,ksf=47880.25898)
units([2,1,-3,0,0,0],W=1,kW=1000,MW=1e6,**{"BTU/h":.29307107017222})
units([2,1,-2,0,0,0],J=1,kJ=1e3,Wh=3600,kWh=3.6e6)
units([2,1,-3,-1,0,0],V=1,kV=1000)
units([2,1,-3,-2,0,0],ohm=1)
units([3,0,-1,0,0,0],**{"L/s":.001,"m³/s":1},gpm=.003785411784/60,cfs=.3048**3)
units([0,0,-1,0,0,0],Hz=1)
ZERO=U['1'][0]

def add(d,e,sign=1):
    return tuple(x+sign*y for x,y in zip(d,e))

def unit(key):
    require(isinstance(key,str) and 0<len(key)<=48,"supply a unit, use 1 for dimensionless")
    return _unit(key)

@lru_cache(maxsize=512)
def _unit(key):
    key=re.sub(r"(?<=[a-zA-Z])\^([234])(?=$|[*/])",r"\1",key)
    if key in U:
        return U[key]
    dim,scale=ZERO,1
    for i,token in enumerate(re.split(r"([*/])",key)):
        if i%2:
            sign=1 if token=="*" else -1
            continue
        require(token in U,"unsupported unit "+token)
        d,k=U[token]
        dim=add(dim,d,sign if i else 1)
        scale*=k**(sign if i else 1)
    require(1e-100<scale<1e100,"unit scale too large")
    return dim,scale

def convert(x,source,target):
    a,k=unit(source)
    b,l=unit(target)
    require(a==b,f"unit mismatch {source} -> {target}")
    return number(number(x)*k/l)

def expression(text,ports,resolve):
    """Compile restricted arithmetic into dimension-checked closures in SI."""
    require(isinstance(text,str) and len(text)<=800,"supply an arithmetic expression up to 800 characters")
    try:
        tree=ast.parse(text,mode="eval")
    except (SyntaxError,RecursionError) as exc:
        raise ValueError("malformed expression") from exc
    used=set()
    require(sum(1 for _ in ast.walk(tree))<=128,"split expression")
    def visit(n):
        if isinstance(n,ast.Constant):
            value=number(n.value)
            return ZERO,lambda x:value
        if isinstance(n,ast.Name):
            require(n.id in ports,"unknown port "+n.id)
            used.add(n.id)
            return unit(ports[n.id])[0],lambda x:x[n.id]
        if isinstance(n,ast.UnaryOp) and isinstance(n.op,ast.USub):
            d,f=visit(n.operand)
            return d,lambda x:-f(x)
        if isinstance(n,ast.BinOp):
            d,f=visit(n.left)
            e,g=visit(n.right)
            if isinstance(n.op,ast.Pow):
                require(isinstance(n.right,ast.Constant) and type(n.right.value) is int and 0<=n.right.value<=6,
                        "use integer powers 0..6")
                return tuple(t*n.right.value for t in d),lambda x:number(f(x)**n.right.value)
            if isinstance(n.op,(ast.Add,ast.Sub)):
                require(d==e,"incompatible sum or difference")
                op=operator.add if isinstance(n.op,ast.Add) else operator.sub
                return d,lambda x:number(op(f(x),g(x)))
            if isinstance(n.op,(ast.Mult,ast.Div)):
                mul=isinstance(n.op,ast.Mult)
                op=operator.mul if mul else operator.truediv
                return add(d,e,1 if mul else -1),lambda x:number(op(f(x),g(x)))
        if isinstance(n,ast.Call) and isinstance(n.func,ast.Name) and not n.keywords:
            key=n.func.id
            if key=="q":
                require(len(n.args)==2 and all(isinstance(a,ast.Constant) for a in n.args),"q(value, 'unit')")
                d,k=unit(n.args[1].value)
                v=number(n.args[0].value)*k
                return d,lambda x:v
            args=[visit(a) for a in n.args]
            if key in ("abs","sqrt","log","exp"):
                require(len(args)==1,"single argument required")
                d,f=args[0]
                if key=="sqrt":
                    require(all(i%2==0 for i in d),"fractional dimensions")
                    return tuple(i//2 for i in d),lambda x:math.sqrt(f(x))
                if key=="abs":
                    return d,lambda x:abs(f(x))
                require(d==ZERO,"dimensionless argument required")
                op=math.log if key=="log" else math.exp
                return ZERO,lambda x:number(op(f(x)))
            if key in ("max","min"):
                require(args and all(d==args[0][0] for d,_ in args),"compare compatible quantities")
                fn=max if key=="max" else min
                return args[0][0],lambda x:fn(f(x) for _,f in args)
            fn=resolve(name(key))
            require([d for d,_ in args]==[unit(u)[0] for u in fn.ports.values()],"wrong arguments to "+key)
            return fn.dim,lambda x:fn.si(dict(zip(fn.ports,(f(x) for _,f in args))))
        raise ValueError("only scalar arithmetic, registered calls and q(value, 'unit') are allowed")
    dim,calculate=visit(tree.body)
    require(used==set(ports),"unreferenced inputs "+str(sorted(set(ports)-used)))
    return dim,calculate
