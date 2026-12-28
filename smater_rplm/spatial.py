"""Bounded model-space locators and source-backed dimensional comparisons.

Display coordinates are for targeting only. A match tests the chosen labels or
spans, not the caller's assumption that they identify the same physical object.
"""
from decimal import Decimal
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import stat
from tempfile import TemporaryDirectory

import pymupdf

from . import cad, vision
from .documents import IMAGE_EXTENSIONS, MAX_BYTES

GUIDE = (
    "spatial spec {path,page?:1,view?:xy|xz|yz,bbox?:[left,top,right,bottom],"
    "query?:text,limit?:1..12,offset?:0} locates PDF text/vector/raster in displayed points "
    "or CAD projections in source units. For a named dimension use {compare:[{path,page?,"
    "query:exact label before number and unit},{path,id:CAD handle,axis:x|y|z}],"
    "tolerance_mm:0}. Use 2..6 independent sources. CAD spans are axis extents, never "
    "scale paper. Verify feature correspondence and tolerances separately. To locate across PDFs "
    "{align:[{path,page},{path,page}],labels:[4..12 exact common anchor texts, last held out],"
    "point:[x,y],tolerance:target points}. STEP solids use mm (optional OCP). "
    "scan:true suggests image/PDF crops; ocr:true requires a bbox and local English data."
)
_FACTORS = {k: Decimal(v) for k, v in zip(
    ("mm", "cm", "m", "km", "in", "ft", "yd"), ("1", "10", "1000", "1000000", "25.4", "304.8", "914.4"))}
_FORMATS = IMAGE_EXTENSIONS | {".pdf", ".dxf", ".ifc", ".obj", ".stl", ".stp", ".step"}
_MAX_ROWS = 50000


def _snapshot(root, name, folder):
    """Prevent traversal, swaps and symlink races during native parser reads."""
    if (not isinstance(name, str) or len(name) > 512 or "\\" in name or "\0" in name
            or any(p in ("", ".", "..") for p in name.split("/"))):
        raise ValueError("expected project-relative path")
    ext = Path(name).suffix.lower()
    if ext not in _FORMATS:
        raise ValueError("expected PDF, image, DXF, IFC, STEP, STL or OBJ")
    parts = name.split("/")
    flags = os.O_RDONLY | os.O_NOFOLLOW
    cap = MAX_BYTES if ext == ".pdf" or ext in IMAGE_EXTENSIONS else cad._MAX_BYTES
    fd = os.open(root, flags | os.O_DIRECTORY)
    try:
        for part in parts[:-1]:
            nxt = os.open(part, flags | os.O_DIRECTORY, dir_fd=fd)
            os.close(fd)
            fd = nxt
        with os.fdopen(os.open(parts[-1], flags | os.O_NONBLOCK, dir_fd=fd), "rb") as f:
            s = os.fstat(f.fileno())
            if not stat.S_ISREG(s.st_mode) or not 0 < s.st_size <= cap:
                raise ValueError("expected bounded regular file")
            data = f.read(cap + 1)
            if len(data) != s.st_size or os.fstat(f.fileno()).st_mtime_ns != s.st_mtime_ns:
                raise ValueError("source changed during inspection")
    finally:
        os.close(fd)
    path = Path(folder) / ("source" + ext)
    path.write_bytes(data)
    return path, hashlib.sha256(data).hexdigest()


def _sheet(path, page):
    meta = vision.atlas(path, page)
    meta.pop("regions")
    meta.pop("truncated")
    if path.suffix != ".pdf":
        return meta, [dict(kind="raster", bbox=meta["extent"], id="image")]
    rows = []
    with pymupdf.open(path) as doc:
        p = doc[page - 1]

        def add(kind, loc, coords, **extra):
            box = pymupdf.Rect(coords) * p.rotation_matrix & p.rect
            if not box.is_empty:
                rows.append(dict(id=loc, kind=kind, bbox=list(box), **extra))
                if len(rows) > _MAX_ROWS:
                    raise ValueError("drawing complexity limit exceeded")

        for block in p.get_text("dict", flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES,
                                sort=True)["blocks"]:
            for i, line in enumerate(block.get("lines", [])):
                label = "".join(span["text"] for span in line["spans"])
                label = " ".join(label.split())
                if label:
                    add("text", f"b{block['number']}:l{i}", line["bbox"],
                        text=label[:240], clipped=len(label) > 240)
        for i, (kind, coords) in enumerate(p.get_bboxlog()):
            if kind in ("stroke-path", "fill-path", "fill-image"):
                add("raster" if kind == "fill-image" else "vector", f"paint:{i}", coords)
    return meta, rows


def _dxf_labels(doc):
    def hidden(entity):
        layer = doc.layers.get(entity.dxf.layer) if entity.dxf.layer in doc.layers else None
        return (layer is None or layer.is_off() or layer.is_frozen() or bool(entity.dxf.invisible))

    for entity in doc.modelspace():
        if entity.dxftype() in ("TEXT", "MTEXT"):
            yield entity, hidden(entity)
        elif entity.dxftype() == "INSERT":
            for attr in entity.attribs:
                yield attr, (hidden(entity) or hidden(attr) or attr.is_invisible
                             or entity.dxf.column_count > 1 or entity.dxf.row_count > 1)


def _step(path, view):
    """Read embedded shapes only. OCCT target unit is millimetres per model unit."""
    meta = dict(view=view, units=None, extent=None, skipped=0, needs_vision=False,
                warnings=["AXIS_ALIGNED_EXTENTS_ONLY", "SOLIDS_ONLY"])
    try:
        from OCP.STEPControl import STEPControl_Reader
        from OCP.Bnd import Bnd_Box
        from OCP.BRepBndLib import BRepBndLib
        from OCP.IFSelect import IFSelect_RetDone
        from OCP.TopAbs import TopAbs_SOLID
        from OCP.TopExp import TopExp_Explorer
        try:
            from OCP.collections import Sequence_TCollection_AsciiString as Strings
        except ImportError:
            from OCP.TColStd import TColStd_SequenceOfAsciiString as Strings
    except (ImportError, OSError):
        meta["warnings"].append("OCP_UNAVAILABLE")
        return meta, []
    raw = path.read_bytes()
    if (not raw.lstrip().startswith(b"ISO-10303-21;") or b"END-ISO-10303-21;" not in raw
            or raw.count(b"#") > 500000 or b"EXTERNAL_SOURCE" in raw.upper()):
        raise ValueError("expected bounded self-contained STEP Part 21")
    reader = STEPControl_Reader()
    if reader.ReadStream("source.step", io.BytesIO(raw)) != IFSelect_RetDone:
        raise ValueError("STEP reader rejected source")
    names = Strings()
    reader.FileUnits(names, Strings(), Strings())
    if names.Length() > 32:
        raise ValueError("excessive unit contexts")
    units = sorted({names.Value(i+1).ToCString()[:64] for i in range(names.Length())})
    meta["source_length_units"] = units
    reader.SetSystemLengthUnit(1.0)
    if not math.isclose(reader.SystemLengthUnit(), 1.0):
        raise ValueError("STEP transfer target unknown")
    if units and all(u.lower() in {"millimetre","metre","centimetre","inch","foot",
                                    "millimeter","meter","centimeter","inches","feet"} for u in units):
        meta.update(units="mm", metres_per_unit=0.001)
    else:
        meta["warnings"].append("UNKNOWN_UNITS")
    roots = reader.NbRootsForTransfer()
    if not 1 <= roots <= 1024 or reader.TransferRoots() != roots:
        raise ValueError("unsupported or incomplete STEP root transfer")
    it = TopExp_Explorer(reader.OneShape(), TopAbs_SOLID)
    ia, ib = ("xyz".index(c) for c in view)
    rows = []
    while it.More():
        if len(rows) >= 4096:
            raise ValueError("STEP solid limit exceeded")
        box = Bnd_Box()
        BRepBndLib.AddOptimal_s(it.Current(), box, False, False)
        if box.IsVoid() or box.IsOpen():
            raise ValueError("unbounded STEP solid")
        lo, hi = list(box.CornerMin().Coord()), list(box.CornerMax().Coord())
        if not all(map(_finite, lo + hi)):
            raise ValueError("invalid STEP coordinates")
        rows.append(dict(id=f"solid:{len(rows)+1}", kind="SOLID", bounds3d=[lo,hi],
                         bbox=[lo[ia], lo[ib], hi[ia], hi[ib]]))
        it.Next()
    if rows:
        x, y, u, v = zip(*(row["bbox"] for row in rows))
        meta["extent"] = [min(x), min(y), max(u), max(v)]
    else:
        meta["warnings"].append("NO_SOLIDS")
    return meta, rows


def _drawing(path, view):
    if path.suffix in (".stp", ".step"):
        return _step(path, view)
    ia, ib = ("xyz".index(c) for c in view)
    rows = []
    labels = 0
    model = cad._load(path)
    for key, kind, box, _ in model.objects:
        lo, hi = box.tolist()
        rows.append(dict(id=key, kind=kind, bounds3d=[lo, hi],
                         bbox=[lo[ia], lo[ib], hi[ia], hi[ib]]))
    warnings = ["AXIS_ALIGNED_EXTENTS_ONLY"]
    if path.suffix == ".dxf":
        import ezdxf
        # Preserve insertion-point locations. Do not guess the rendered glyph bounds.
        doc = ezdxf.read(io.StringIO(path.read_bytes().decode("utf-8-sig", errors="replace")))
        for entity, uncertain in _dxf_labels(doc):
            label = " ".join(entity.plain_text().split())
            point = entity.dxf.insert
            if entity.dxftype() != "MTEXT":
                point = entity.ocs().to_wcs(point)
            x, y = point[ia], point[ib]
            rows.append(dict(id=entity.dxf.handle, kind="text", text=label[:240],
                             clipped=len(label) > 240 or "\ufffd" in label,
                             review_visibility=uncertain,
                             bbox=[x, y, x, y], layer=entity.dxf.layer[:80]))
            if entity.dxftype() == "ATTRIB":
                rows[-1]["tag"] = entity.dxf.tag[:80]
            else:
                labels += 1
            if len(rows) > _MAX_ROWS:
                raise ValueError("too many drawing entities")
        warnings.append("MODELSPACE_ONLY_TEXT_AT_INSERTION")
    if not model.units:
        warnings.append("UNKNOWN_UNITS")
    if model.approximate:
        warnings.append("APPROXIMATE_GEOMETRY")
    skipped = max(0, model.skipped - labels)
    if skipped:
        warnings.append("UNREAD_ENTITIES")
    extent = None
    if rows:
        cols = list(zip(*(r["bbox"] for r in rows)))
        extent = [min(cols[0]), min(cols[1]), max(cols[2]), max(cols[3])]
    return dict(view=view, extent=extent, units=model.units, warnings=warnings,
                skipped=skipped, needs_vision=bool(skipped)), rows


def _finite(v):
    return type(v) in (float, int) and abs(v) <= 1e18 and math.isfinite(v)


def _tiles(path, page, box):
    """Rank overlapping 4x4 coverage tiles by native grayscale contrast."""
    from PIL import Image, ImageStat
    left, top, right, bottom = box
    w, h = right-left, bottom-top
    if path.suffix == ".pdf":
        with pymupdf.open(path) as doc:
            scale = min(2, 1024 / max(w,h))
            pix = doc[page-1].get_pixmap(matrix=pymupdf.Matrix(scale,scale),
                colorspace=pymupdf.csGRAY, alpha=False, clip=pymupdf.Rect(box))
            thumb = Image.frombytes("L", (pix.width,pix.height), pix.samples)
    else:
        with Image.open(path) as im:
            if im.width * im.height > 40_000_000:
                raise ValueError("source exceeds raster decode limit")
            im.seek(page-1)
            thumb = im.crop((math.floor(left),math.floor(top),math.ceil(right),math.ceil(bottom)))
            thumb.thumbnail((1024,1024))
            thumb = thumb.convert("L")
    ranked = []
    for row in range(4):
        for col in range(4):
            l, t = max(0,(col-.12)/4), max(0,(row-.12)/4)
            r, b = min(1,(col+1.12)/4), min(1,(row+1.12)/4)
            tile = thumb.crop((int(l*thumb.width),int(t*thumb.height),
                               math.ceil(r*thumb.width),math.ceil(b*thumb.height)))
            contrast = ImageStat.Stat(tile).stddev[0]
            if contrast > 0:
                ranked.append((-contrast,[left+w*l,top+h*t,left+w*r,top+h*b]))
    return [crop for _,crop in sorted(ranked)[:8]]


_TESSDATA_DIRS = (
    "/opt/homebrew/share/tessdata",
    "/usr/local/share/tessdata",
    "/usr/share/tesseract-ocr/5/tessdata",
    "/usr/share/tesseract-ocr/4.00/tessdata",
    "/usr/share/tessdata",
)


def _tessdata_dir():
    if "TESSDATA_PREFIX" in os.environ:
        folder = os.environ["TESSDATA_PREFIX"]
        return folder if folder and (Path(folder) / "eng.traineddata").is_file() else None
    for candidate in _TESSDATA_DIRS:
        if (Path(candidate) / "eng.traineddata").is_file():
            return candidate
    return None


def _ocr(path, page, box):
    from .documents import crop
    from PIL import Image
    folder = _tessdata_dir()
    if not folder:
        return dict(status="UNAVAILABLE", issue="local English Tesseract data required")
    w, h = box[2]-box[0], box[3]-box[1]
    dpi = min(300, math.floor(72*1400/max(w,h))) if path.suffix == ".pdf" else 72
    if dpi < 72:
        raise ValueError("select a smaller OCR crop")
    data = crop(path,page,box,dpi)
    try:
        with Image.open(io.BytesIO(data)) as image:
            rgb = image.convert("RGB")
            if path.suffix != ".pdf" and max(rgb.width, rgb.height) > 1400:
                scale = 1400 / max(rgb.width, rgb.height)
                new_size = (max(1, round(rgb.width * scale)), max(1, round(rgb.height * scale)))
                rgb = rgb.resize(new_size, Image.Resampling.LANCZOS)
            pix = pymupdf.Pixmap(pymupdf.csRGB,rgb.width,rgb.height,rgb.tobytes(),False)
        pix.set_dpi(dpi,dpi)
        raw = pix.pdfocr_tobytes(language="eng", tessdata=folder)
        with pymupdf.open(stream=raw,filetype="pdf") as doc:
            text = doc[0].get_text().strip()
    except (RuntimeError, ValueError, TypeError, AttributeError):
        return dict(status="UNAVAILABLE", issue="local OCR backend failed")
    return dict(status="REVIEW", text=text[:1024], clipped=len(text)>1024, dpi=dpi)


def _locate(root, spec):
    name = spec.get("path")
    page, view = spec.get("page", 1), spec.get("view", "xy")
    query = spec.get("query", "")
    if not isinstance(query, str) or len(query) > 160 or ("query" in spec and not query.strip()):
        raise ValueError("invalid query")
    if type(page) is not int or page < 1 or view not in ("xy", "xz", "yz"):
        raise ValueError("invalid page or projection")
    if any(type(spec.get(k,False)) is not bool for k in ("scan","ocr")):
        raise ValueError("scan and ocr must be booleans")
    region = spec.get("bbox")
    if "bbox" in spec and (not isinstance(region, list) or len(region) != 4
            or not all(map(_finite, region)) or region[0] >= region[2] or region[1] >= region[3]):
        raise ValueError("invalid bounding box")
    if spec.get("ocr") and not region:
        raise ValueError("explicit OCR crop required")
    with TemporaryDirectory() as tmp:
        path, digest = _snapshot(root, name, tmp)
        sheet = path.suffix == ".pdf" or path.suffix in IMAGE_EXTENSIONS
        if (sheet and "view" in spec) or (not sheet and "page" in spec):
            raise ValueError("page applies to sheets, view to CAD")
        meta, rows = _sheet(path, page) if sheet else _drawing(path, view)
        if region and sheet and not pymupdf.Rect(meta["extent"]).contains(pymupdf.Rect(region)):
            raise ValueError("outside page")
        if region:
            meta["region"] = region
        if not sheet and (spec.get("scan") or spec.get("ocr")):
            raise ValueError("scan and OCR require PDF or image")
        if spec.get("scan"):
            meta["crops"] = _tiles(path,page,region or meta["extent"])
            meta["warnings"].append("CONTRAST_RANKED_HINTS_ONLY")
        if spec.get("ocr"):
            meta["ocr"] = _ocr(path,page,region)
    meta.update(path=name, sha256=digest)
    key = " ".join(query.casefold().split())

    def hit(r):
        l, t, x, y = r["bbox"]
        if not all(map(_finite, (l, t, x, y))):
            raise ValueError("non-finite geometry")
        if region and (x < region[0] or l > region[2] or y < region[1] or t > region[3]):
            return False
        if "id" in spec:
            return r["id"] == spec["id"]
        return key in " ".join(str(r.get(k, "")) for k in ("text", "id", "kind", "layer", "tag")).casefold()

    return meta, [r for r in rows if hit(r)]


def _observe(root, source):
    fields = {"path", "id", "axis"} if isinstance(source, dict) and "id" in source else {"path", "query", "page", "bbox"}
    if not isinstance(source, dict) or set(source) - fields or not ("id" in source or "query" in source):
        raise ValueError("use explicit CAD id and axis or a uniquely labelled dimension")
    if "id" in source and (source.get("axis") not in ("x", "y", "z") or
                           not isinstance(source["id"], str) or not 1 <= len(source["id"]) <= 120):
        raise ValueError("expected a CAD identifier and axis")
    meta, rows = _locate(root, source)
    record = dict(meta, matches=len(rows))
    if "query" in source:
        record["query"] = source["query"]
    if len(rows) != 1:
        return dict(record, issue="missing or ambiguous feature")
    row, = rows
    record["item"] = row
    if row.get("review_visibility"):
        return dict(record, issue="hidden or repeated CAD label")
    if "id" in source:
        record["axis"] = source["axis"]
        unit = meta["units"]
        if "bounds3d" not in row or unit not in _FACTORS or "APPROXIMATE_GEOMETRY" in meta["warnings"]:
            return dict(record, issue="CAD geometry missing, approximate or unscaled")
        axis = "xyz".index(source["axis"])
        lo, hi = row["bounds3d"]
        value = Decimal(str(hi[axis])) - Decimal(str(lo[axis]))
        if value <= 0:
            return dict(record, issue="zero span")
    else:
        label = re.escape(" ".join(source["query"].split()))
        pattern = label + r"(?:\s*[:=]\s*|\s+)(\d{1,12}(?:\.\d{1,9})?)\s*(mm|cm|m|km|in|ft|yd)"
        match = re.fullmatch(pattern, row.get("text", ""), flags=re.I | re.ASCII)
        if not match or row.get("clipped"):
            return dict(record, issue="require exact label, one length and explicit supported unit")
        value, unit = Decimal(match[1]), match[2].lower()
    return dict(record, mm=str(value * _FACTORS[unit]))


def _compare(root, spec):
    sources = spec["compare"]
    tol = spec.get("tolerance_mm", 0)
    if (set(spec) - {"compare", "tolerance_mm"} or not isinstance(sources, list)
            or not 2 <= len(sources) <= 6 or not _finite(tol) or tol < 0):
        raise ValueError("expected 2..6 sources and nonnegative tolerance_mm")
    observations = [_observe(root, source) for source in sources]
    result = dict(status="REVIEW", observations=observations, tolerance_mm=tol,
                  scope="Selected lengths only. Verify correspondence, revision and allowable tolerance.")
    if any("issue" in r for r in observations):
        return result
    identities = {(r["sha256"], r.get("page"), r["item"]["id"]) for r in observations}
    if len(identities) != len(sources):
        return dict(result, issue="same source feature reused")
    lengths = [Decimal(r["mm"]) for r in observations]
    spread = max(lengths) - min(lengths)
    status = "CONSISTENT" if spread <= Decimal(str(tol)) else "CONFLICT"
    return dict(result, status=status, spread_mm=float(spread))


def _align(root, spec):
    """Transfer a locator between two drawings, never infer a physical scale."""
    import numpy as np
    from scipy.spatial import ConvexHull, QhullError

    pair = spec["align"]
    labels, point, tol = spec.get("labels"), spec.get("point"), spec.get("tolerance")
    if (set(spec) - {"align", "labels", "point", "tolerance"}
            or not isinstance(pair, list) or len(pair) != 2
            or not isinstance(labels, list) or not 4 <= len(labels) <= 12
            or any(not isinstance(s, str) or not 1 <= len(s.strip()) <= 80 for s in labels)
            or not isinstance(point, list) or len(point) != 2 or not all(map(_finite, point))
            or not _finite(tol) or tol < 0):
        raise ValueError("expected two PDF views, labels, point and target tolerance")
    labels = [" ".join(s.split()) for s in labels]
    if len(set(labels)) != len(labels):
        raise ValueError("duplicate alignment anchors")
    result = dict(status="REVIEW", scope="2D visual locator only", views=[], point=point,
                  held_out=labels[-1], labels=labels, tolerance_pt=tol)
    anchors = []
    for source in pair:
        if (not isinstance(source, dict) or set(source) - {"path", "page", "bbox"}
                or not str(source.get("path")).lower().endswith(".pdf")):
            raise ValueError("alignment requires two PDF views")
        meta, rows = _locate(root, source)
        result["views"].append(meta)
        if "NTS" in meta["warnings"] or meta["scan"]:
            return dict(result, issue="NTS or scan requires visual inspection")
        positions = []
        meta["anchors"] = []
        index = {name: [] for name in labels}
        for row in rows:
            if row.get("text") in index and not row.get("clipped"):
                index[row["text"]].append(row)
        for name, hits in index.items():
            if len(hits) != 1:
                return dict(result, issue=f"missing or repeated anchor: {name}")
            row, = hits
            meta["anchors"].append(row["id"])
            x, y, u, v = row["bbox"]
            positions.append([(x+u)/2, (y+v)/2])
        anchors.append(np.asarray(positions))
    a, b = anchors
    try:
        hull = ConvexHull(a).equations
    except QhullError:
        return dict(result, issue="degenerate anchor set")
    if np.any(hull[:, :2] @ point + hull[:, 2] > 1e-6):
        return dict(result, issue="point outside anchor hull")
    x = np.column_stack((a[:-1], np.ones(len(a)-1)))
    matrix, _, rank, _ = np.linalg.lstsq(x, b[:-1], rcond=None)
    if rank < 3 or np.linalg.cond(matrix[:2]) > 1e4:
        return dict(result, issue="ill-conditioned transform")
    fit = vision.register(dict(
        unit="pt", datum="target display", tolerance=tol, nts=False, point=point,
        controls=[dict(view=p.tolist(), world=q.tolist(), held_out=i==len(labels)-1)
                  for i, (p,q) in enumerate(zip(a, b))],
        candidates=[dict(id="labels", datum="target display", matrix=matrix.T.tolist())]))
    result["residuals"] = fit.get("residuals")
    if fit["status"] != "PASS":
        return dict(result, status="CONFLICT" if fit["status"] == "FAIL" else "REVIEW",
                    issue=fit.get("reason", "anchor residual exceeds target tolerance"))
    target = fit["world"]
    if not pymupdf.Rect(meta.get("region", meta["extent"])).contains(pymupdf.Point(*target)):
        return dict(result, issue="mapped point outside target")
    return dict(result, status="LOCATED", target=target, matrix=matrix.T.tolist())


def _inspect(root, spec):
    if not isinstance(spec, dict):
        raise ValueError("expected JSON object")
    if "compare" in spec:
        return _compare(root, spec)
    if "align" in spec:
        return _align(root, spec)
    if set(spec) - {"path", "page", "view", "bbox", "query", "offset", "limit", "scan", "ocr"}:
        raise ValueError("unexpected locator fields")
    offset, limit = spec.get("offset", 0), spec.get("limit", 8)
    if type(offset) is not int or not 0 <= offset <= _MAX_ROWS or type(limit) is not int or not 1 <= limit <= 12:
        raise ValueError("invalid paging")
    meta, rows = _locate(root, spec)
    end = offset + limit
    review = (not rows or meta.get("scan") or meta.get("mixed") or meta.get("skipped") or "ocr" in meta
              or not meta["units"] or any(r.get("clipped") or r.get("review_visibility") for r in rows))
    return dict(meta, status="REVIEW" if review else "INDEXED",
                matches=len(rows), items=rows[offset:end],
                next_offset=end if end < len(rows) else None)


def inspect(root: Path, spec: dict) -> dict:
    """Read-only spatial index or cross-view dimension comparison."""
    try:
        result = _inspect(root, spec)
        json.dumps(result, allow_nan=False)
        return result
    except (ValueError, MemoryError):
        raise
    except Exception as exc:
        raise ValueError("unreadable project source or malformed geometry") from exc
