"""Vector screening sheets in PDF and DXF. Schematic coordinates, never model scale."""
import hashlib
import json
import math
from pathlib import Path

import ezdxf
import pymupdf as pdf


# All primitives use a top-left origin. DXF converts to sheet mm and bottom-left.
W, H = 840, 560
_COLORS = dict(BORDER=(.15,.21,.28), GEOMETRY=(.06,.30,.48), LOAD=(.03,.49,.45))
_TITLES = {
    "beam": ("Beam elevation", "max_moment_Nm", "max_deflection_m"),
    "drainage": ("Drainage section", "design_flow_m3_s", "normal_depth_m"),
    "feeder": ("Feeder single-line", "current", "drop_pct"),
    "piping": ("Pipe chainage", "pressure", "power"),
    "thermal": ("Thermal duty", "duty", "capacity_margin"),
}


def _sheet(case, index, count):
    tag, p, r = case["id"],case["inputs"],case["result"]
    kind = p["kind"]
    title, metric, other = _TITLES[kind]
    if r["kind"] != kind or r["status"] not in ("PASS","FAIL"):
        raise ValueError("Case needs corresponding solved quantities")
    if not isinstance(tag,str) or len(tag)>48 or not tag.isascii() or not tag.isprintable() or not tag.strip():
        raise ValueError("Expected a short printable case id")
    digest = hashlib.sha256(json.dumps(case,sort_keys=True,allow_nan=False).encode()).hexdigest()[:16]
    lines, labels = [], []

    def path(*pts, layer="GEOMETRY"):
        for a,b in zip(pts,pts[1:]):
            if a!=b:
                lines.append((layer,a,b))

    def label(x,y,text,size=12,limit=815):
        text = str(text)
        if not text.isascii() or not text.isprintable() or x+pdf.get_text_length(text,fontsize=size)>limit:
            raise ValueError("Label outside supported sheet extent")
        labels.append((x,y,text,size))

    def value(key):
        q = r["values"][key]
        return f"{q['value']:.6g} {q['unit']}"

    def arrow(x,y,w=28):
        path((x,y),(x+w,y),(x+w-7,y-4),(x+w,y),(x+w-7,y+4),layer="LOAD")

    path((20,20),(820,20),(820,540),(20,540),(20,20),layer="BORDER")
    for y in (91,362,428,502):
        path((20,y),(820,y),layer="BORDER")
    label(38,45,f"SMATER    /    {r['domain'].upper()}    /    {index:02d} OF {count:02d}",11)
    label(38,75,title,22)
    label(405,72,tag,12)
    label(620,44,"SCREENING ONLY   /   NTS",12)
    label(38,117,"01     SCHEMATIC",10)
    if kind=="beam":
        L,w = p["length_m"],p["uniform_N_m"]
        xx=lambda x: 88+660*x/L
        path((88,239),(748,239),(748,247),(88,247),(88,239))
        for support in p["supports"]:
            x=xx(support["x_m"])
            if support["type"]=="fixed":
                path((x,214),(x,268))
                for y in range(215,268,10):
                    path((x,y),(x-7,y+6))
            else:
                path((x,247),(x-11,266),(x+11,266),(x,247))
        for point in p["points"]:
            x=xx(point["x_m"])
            path((x,153),(x,236),(x-6,225),(x,236),(x+6,225),layer="LOAD")
        if w:
            path((88,195),(748,195),layer="LOAD")
            for x in range(88,749,33):
                path((x,195),(x,219),(x-3,213),layer="LOAD")
        path((88,287),(88,308),(88,298),(748,298),(748,287),(748,308))
        label(350,328,f"SPAN   {L:g} m")
        label(88,145,f"{len(p['points'])} point loads, total {sum(q['force_N'] for q in p['points']):g} N   /   Full UDL {w:g} N/m")
        note=f"Elastic modulus {p['E_Pa']:g} Pa   /   Inertia {p['I_m4']:g} m^4   /   {len(p['supports'])} supports"
    elif kind=="drainage":
        opt=next(row for row in p["sections"] if row["id"]==r["selected"])
        b,z,h=opt["bottom_m"],opt["side_hv"],opt["depth_m"]
        y=r["values"]["normal_depth_m"]["value"]
        scale=min(470/(b+2*z*h),165/h)
        def xy(d,side):
            return (355+side*(b/2+z*d)*scale,322-d*scale)
        path(xy(h,-1),xy(0,-1),xy(0,1),xy(h,1))
        path(xy(y,-1),xy(y,1),layer="LOAD")
        label(270,346,f"Bottom {b:g} m")
        label(615,186,f"Depth   {h:g} m")
        label(615,215,f"Water   {y:.4g} m")
        label(615,244,f"Freeboard   {h-y:.4g} m")
        note=f"Option {r['selected']}   /   Side slope {z:g} H:1 V   /   Bed gradient {opt['slope']:g}   /   Manning n {opt['manning_n']:g}"
    elif kind=="piping":
        segments=p["segments"]
        length=sum(row["length_m"] for row in segments)
        x=85.
        for seg in segments:
            end=x+655*seg["length_m"]/length
            width=23*seg["diameter_m"]/max(s["diameter_m"] for s in segments)
            path((x,235-width),(end,235-width),(end,235+width),(x,235+width),(x,235-width))
            if end-x>145:
                label(x+8,188,f"L {seg['length_m']:.5g} m, D {seg['diameter_m']:.4g} m",10)
            x=end
        arrow(755,235)
        label(85,307,f"Length {length:g} m   /   {len(segments)} segments   /   Linear chainage only")
        note=f"Flow {p['flow_m3_s']:g} m^3/s   /   Lift {p['lift_m']:g} m   /   Efficiency {p['wire_to_water_efficiency']:g}"
    else:
        for x in (78,590):
            path((x,196),(x+165,196),(x+165,278),(x,278),(x,196))
        path((243,237),(590,237))
        arrow(536,237,45)
        if kind=="feeder":
            label(102,242,"Supply")
            label(611,242,f"Load {p['load_W']:g} W")
            label(353,213,f"Length {p['length_m']:g} m")
            note=f"Receiver {p['receiver_V']:g} V   /   Power factor {p['power_factor']:g}   /   Drop limit {p['max_drop_pct']:g} %"
        else:
            label(97,242,"Fluid inlet")
            label(607,242,"Fluid outlet")
            label(345,213,f"Delta T {p['temperature_difference_K']:g} K")
            note=f"Flow {p['mass_flow_kg_s']:g} kg/s   /   Specific heat {p['specific_heat_J_kg_K']:g} J/(kg K)   /   Capacity {p['capacity_W']:g} W"
    label(38,388,"02     INPUTS",10)
    label(38,411,note,13)
    for x,key in ((38,metric),(343,other)):
        label(x,450,key.replace("_"," ").upper(),10)
        label(x,482,value(key),19)
    label(665,450,"SOLVER CHECKS",10)
    label(665,482,r["status"],19)
    label(38,525,f"Case fingerprint {digest}   /   {len(case['sources'])} source references",10)
    label(508,525,"Do not scale   /   Not for construction or fabrication",11)
    return lines, labels


def _catalog(cases):
    if not 1<=len(cases)<=40 or len({c["id"] for c in cases})!=len(cases):
        raise ValueError("Expected 1–40 distinct case ids")
    return [(f"{i:02d}-{c['inputs']['kind']}.dxf", *_sheet(c,i,len(cases)))
            for i,c in enumerate(cases,1)]


def _mm(x,y):
    return x*25.4/72,(H-y)*25.4/72


def draw(directory: Path, cases: list) -> dict:
    """Write one paginated PDF and a numbered editable DXF per case."""
    try:
        spec = _catalog(cases)
        directory = Path(directory)
        directory.mkdir(parents=True,exist_ok=True)
        if directory.is_symlink() or any(directory.iterdir()):
            raise ValueError("Drawing output requires a new or empty directory")
        with pdf.open() as document:
            for filename, lines, labels in spec:
                page=document.new_page(width=W,height=H)
                doc=ezdxf.new("R2010",units=ezdxf.units.MM)
                ms=doc.modelspace()
                for layer,color in zip(_COLORS,(7,5,3)):
                    doc.layers.add(layer,color=color)
                for layer,a,b in lines:
                    page.draw_line(a,b,color=_COLORS[layer],width=1 if layer=="BORDER" else 1.6)
                    ms.add_line(_mm(*a),_mm(*b),dxfattribs={"layer":layer})
                for x,y,text,size in labels:
                    page.insert_text((x,y),text,fontsize=size,color=_COLORS["BORDER"])
                    ms.add_text(text,height=.7*size*25.4/72).set_placement(_mm(x,y))
                doc.saveas(directory/filename)
            document.save(directory/"sheets.pdf",deflate=True)
        return inspect_drawings(directory,cases)
    except Exception as exc:
        return dict(status="FAIL",errors=[f"{type(exc).__name__}: {str(exc)[:200]}"],files=[])


def _close(pt,expected,tolerance):
    if not math.dist(tuple(pt),tuple(expected)) <= tolerance:
        raise ValueError("Changed or unreadable coordinate")


def inspect_drawings(directory: Path, cases: list) -> dict:
    """Read both formats and compare geometry, labels, units and case binding."""
    files=[]
    try:
        directory=Path(directory)
        spec=_catalog(cases)
        files=["sheets.pdf"]+[row[0] for row in spec]
        if any((directory/name).is_symlink() for name in files):
            raise ValueError("Expected regular files")
        with pdf.open(directory/files[0]) as document:
            if len(document)!=len(spec):
                raise ValueError("Wrong sheet count")
            for i,(filename,lines,labels) in enumerate(spec):
                page=document[i]
                _close(page.rect,(0,0,W,H),.001)
                strokes=[item for d in page.get_drawings() for item in d["items"]]
                doc=ezdxf.readfile(directory/filename)
                objects=list(doc.modelspace())
                if doc.units!=ezdxf.units.MM or len(strokes)!=len(lines) or len(objects)!=len(lines)+len(labels):
                    raise ValueError(f"{filename} units or geometry count changed")
                for (layer,a,b),item,entity in zip(lines,strokes,objects):
                    if item[0]!="l" or entity.dxftype()!="LINE" or layer!=entity.dxf.layer:
                        raise ValueError(f"{filename} unexpected entity")
                    _close(item[1],a,.001)
                    _close(item[2],b,.001)
                    _close(entity.dxf.start,(*_mm(*a),0),1e-6)
                    _close(entity.dxf.end,(*_mm(*b),0),1e-6)
                words=page.get_text().splitlines()
                for (x,y,text,_),entity in zip(labels,objects[len(lines):]):
                    if text not in words or entity.dxftype()!="TEXT" or text!=entity.dxf.text:
                        raise ValueError(f"{filename} changed label {text!r}")
                    _close(entity.dxf.insert,(*_mm(x,y),0),1e-6)
        return dict(status="PASS",errors=[],files=files)
    except Exception as exc:
        return dict(status="FAIL",errors=[f"{type(exc).__name__}: {str(exc)[:200]}"],files=files)
