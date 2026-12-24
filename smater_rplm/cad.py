"""Read-only model-space inspection, orthographic previews and broad-phase screening.

All numeric results use reported source units. IFC geometry is converted to metres.
Never infer a physical clearance from pixels or an unscaled mesh.
"""
import io
import math
from pathlib import Path

import numpy as np

_MAX_BYTES = 24 * 1024**2
_MAX_OBJECTS, _MAX_EDGES, _MAX_RESULTS = 10_000, 300_000, 64


class _Model:
    def __init__(self, fmt):
        self.fmt = fmt
        self.units = None
        self.objects = []
        self.ids = set()
        self.skipped = self.edges = 0
        self.approximate = False

    def add(self, key, kind, segments, vertices=None):
        lines = np.asarray(segments, dtype=float).reshape(-1, 2, 3)
        if not lines.size or not np.isfinite(lines).all() or np.abs(lines).max() > 1e15:
            raise ValueError("Invalid geometry")
        self.edges += len(lines)
        if len(self.objects) >= _MAX_OBJECTS or self.edges > _MAX_EDGES:
            raise ValueError("CAD geometry limit exceeded")
        points = lines.reshape(-1, 3) if vertices is None else vertices
        if vertices is not None and not np.isfinite(vertices).all():
            raise ValueError("Invalid vertex")
        box = np.array([points.min(0), points.max(0)])
        key = str(key)[:120]
        if key in self.ids:
            suffix = len(self.objects) + 1
            while f"{key}#{suffix}" in self.ids:
                suffix += 1
            key = f"{key}#{suffix}"
        self.ids.add(key)
        self.objects.append((key, kind, box, lines))

    def bounds(self):
        if not self.objects:
            return None
        boxes = np.stack([o[2] for o in self.objects])
        return np.array([boxes[:,0].min(0), boxes[:,1].max(0)])


def _read_obj(model, raw):
    # Parse geometry only. Ignore material libraries, textures and external references.
    vertices, segments = [], []
    name = "default"
    for line in raw.decode("utf-8-sig").splitlines():
        fields = line.partition("#")[0].split()
        if not fields:
            continue
        op, args = fields[0], fields[1:]
        if op in ("o", "g"):
            if segments:
                model.add(name, "mesh", segments)
                segments = []
            name = " ".join(args)[:80] or str(len(model.objects))
        elif op == "v":
            if len(vertices) >= _MAX_EDGES or len(args) < 3:
                raise ValueError("Invalid vertex count")
            vertices.append(tuple(map(float, args[:3])))
        elif op in ("f", "l"):
            if len(args) < (3 if op == "f" else 2) or len(args)+len(segments) > _MAX_EDGES:
                raise ValueError("Invalid face or edge count")
            points = []
            for token in args:
                i = int(token.split("/",1)[0])
                if i == 0 or abs(i) > len(vertices):
                    raise ValueError("Invalid vertex index")
                points.append(vertices[i-1 if i > 0 else i])
            if op == "f":
                points.append(points[0])
            segments.extend(zip(points, points[1:]))
        elif op not in ("vn","vt","usemtl","mtllib","s"):
            model.skipped += 1
    if segments:
        model.add(name, "mesh", segments)


def _read_stl(model, raw):
    import trimesh
    mesh = trimesh.load_mesh(io.BytesIO(raw), file_type="stl", process=False)
    if len(mesh.faces)*3 > _MAX_EDGES:
        raise ValueError("STL face limit exceeded")
    model.add("stl", "mesh", mesh.vertices[mesh.edges])


def _read_dxf(model, raw):
    import ezdxf
    from ezdxf.path import make_path
    doc = ezdxf.read(io.StringIO(raw.decode("utf-8-sig", errors="replace")))
    model.units = {1:"in",2:"ft",4:"mm",5:"cm",6:"m",7:"km",10:"yd"}.get(doc.units)
    for entity in doc.modelspace():
        kind = entity.dxftype()
        if kind not in ("LINE","ARC","CIRCLE","ELLIPSE","LWPOLYLINE","POLYLINE"):
            model.skipped += 1
            continue
        try:
            path = make_path(entity)
            model.approximate |= path.has_curves
            if kind == "LINE":
                points = [entity.dxf.start, entity.dxf.end]
            else:
                from itertools import islice
                points = list(islice(path.flattening(0.01), _MAX_EDGES+2))
        except (ValueError, TypeError, ArithmeticError):
            model.skipped += 1
            continue
        if len(points) < 2:
            model.skipped += 1
            continue
        model.add(entity.dxf.handle, kind, list(zip(points, points[1:])))


def _read_ifc(model, raw):
    import ifcopenshell
    import ifcopenshell.geom
    data = ifcopenshell.file.from_string(raw.decode("utf-8-sig"))
    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", True)
    settings.set("convert-back-units", False)
    model.units = "m"
    model.approximate = True
    for item in data.by_type("IfcProduct"):
        if not item.Representation:
            if item.is_a("IfcElement"):
                model.skipped += 1
            continue
        try:
            shape = ifcopenshell.geom.create_shape(settings, item)
            vertices = np.array(shape.geometry.verts).reshape(-1,3)
            edges = np.asarray(shape.geometry.edges, dtype=int).reshape(-1,2)
        except (RuntimeError, AttributeError, ValueError):
            model.skipped += 1
            continue
        if not len(edges):
            model.skipped += 1
            continue
        if len(edges) > _MAX_EDGES:
            raise ValueError("IFC edge limit exceeded")
        model.add(item.GlobalId, item.is_a(), vertices[edges], vertices)


def _load(path):
    path = Path(path)
    readers = {".ifc":_read_ifc, ".obj":_read_obj, ".stl":_read_stl, ".dxf":_read_dxf}
    if path.suffix.lower() not in readers or path.is_symlink() or not path.is_file():
        raise ValueError("Expected regular DXF, IFC, OBJ or STL file")
    with path.open("rb") as stream:
        raw = stream.read(_MAX_BYTES+1)
    if not 0 < len(raw) <= _MAX_BYTES:
        raise ValueError("Empty or oversized CAD input")
    model = _Model(path.suffix.lower()[1:])
    try:
        readers[path.suffix.lower()](model, raw)
    except (RuntimeError, IndexError, TypeError, KeyError, AttributeError) as exc:
        raise ValueError(f"Invalid {model.fmt} data") from exc
    return model

def inspect_cad(path: Path) -> dict:
    """Model geometry summary. DXF covers model-space linework only."""
    model = _load(path)
    bounds = model.bounds()
    objects = [{"id": key, "type": kind, "bounds": box.tolist()}
               for key,kind,box,_ in model.objects[:_MAX_RESULTS]]
    return {"format": model.fmt, "units": model.units, "count": len(model.objects),
            "objects": objects, "bounds": None if bounds is None else bounds.tolist(),
            "skipped": model.skipped, "truncated": len(objects)<len(model.objects),
            "approximate": model.approximate,
            "status": "UNKNOWN" if model.skipped or not objects else "EXTRACTED"}


def project_cad(path: Path, view: str="xy") -> bytes:
    """PNG wireframe of extracted entities. No hidden-surface removal."""
    from PIL import Image, ImageDraw
    if view not in ("xy","xz","yz"):
        raise ValueError("Expected xy, xz or yz")
    model = _load(path)
    bounds = model.bounds()
    if bounds is None:
        raise ValueError("No projectable geometry")
    axes = ["xyz".index(a) for a in view]
    lo, hi = bounds[:, axes]
    scale = 920 / max(float((hi-lo).max()),1e-15)
    center = (lo+hi)/2
    image = Image.new("RGB", (960,960), "white")
    draw = ImageDraw.Draw(image)
    for k, (_,_,_,lines) in enumerate(model.objects):
        pixels = (lines[:,:,axes]-center)*[scale,-scale]+480
        color = ("#104476","#22694c","#8e4125","#653a90")[k%4]
        for edge in pixels.reshape(-1,4):
            draw.line(tuple(edge), fill=color, width=2)
    label = f"{view}  units {model.units or 'unknown'}  skipped {model.skipped}  wireframe only"
    draw.text((6,4),label,fill="#444444")
    stream = io.BytesIO()
    image.save(stream, format="PNG")
    return stream.getvalue()


def clashes(path: Path, clearance: float=0) -> dict:
    """Sweep object envelopes. A candidate is not proof of intersection."""
    if not math.isfinite(clearance) or clearance < 0:
        raise ValueError("Invalid clearance")
    model = _load(path)
    objects = sorted(model.objects,key=lambda o:o[2][0,0])
    found = []
    checks = 0
    truncated = False
    for i,(a,_,box,_) in enumerate(objects):
        for j in range(i+1,len(objects)):
            b,_,other,_ = objects[j]
            if other[0,0] - box[1,0] > clearance:
                break
            checks += 1
            if checks > 50_000 or len(found) >= _MAX_RESULTS:
                truncated = True
                break
            gaps = np.maximum(0,np.maximum(box[0]-other[1],other[0]-box[1]))
            distance = math.hypot(*gaps)
            if distance <= clearance:
                found.append({"ids":[a,b],"gap":distance})
        if truncated:
            break
    status = "CANDIDATES" if found else "NO_CANDIDATES"
    if (model.skipped or truncated or len(objects)<2 or model.units is None
            or (model.approximate and not found)):
        status = "UNKNOWN"
    return {"candidates":found,"units":model.units,"clearance":clearance,
            "status":status,"skipped":model.skipped,"truncated":truncated,
            "method":"axis-aligned object boxes only, no solid or self-intersection check",
            "approximate":model.approximate}
