"""Evidence locators and independent validation of supplied 2-D drawing transforms."""
from io import BytesIO
import json
import math
from pathlib import Path
import re

import numpy as np
import pymupdf
from PIL import Image, ImageDraw, PngImagePlugin

from .documents import _check, _region, crop, IMAGE_EXTENSIONS, MAX_PAGES


def atlas(path: Path, page: int = 1) -> dict:
    """Use displayed PDF points or native raster pixels. Hints are not measurements."""
    path = Path(path)
    fmt = _check(path)
    if type(page) is not int or not 1 <= page <= MAX_PAGES:
        raise ValueError("invalid page number")
    if fmt in IMAGE_EXTENSIONS:
        with Image.open(path) as im:
            if page > im.n_frames:
                raise ValueError("invalid raster page")
            im.seek(page - 1)
            extent = [0, 0, *im.size]
        return dict(page=page, extent=extent, rotation=0, units="pixels", scan=True,
                    mixed=False, warnings=["NO_SCALE"], needs_vision=True, truncated=False,
                    regions=[dict(kind="raster", bbox=extent)])
    if fmt != ".pdf":
        raise ValueError("expected PDF or image")
    with pymupdf.open(path, filetype="pdf") as doc:
        if doc.needs_pass or not page <= len(doc) <= MAX_PAGES:
            raise ValueError("invalid page or encrypted PDF")
        sheet = doc[page - 1]
        rect = sheet.rect
        if rect.is_empty or max(rect.width, rect.height)>100000:
            raise ValueError("invalid page extent")
        def bounds(coords):
            box = pymupdf.Rect(coords) * sheet.rotation_matrix & rect
            return list(box) if not box.is_empty else None

        images, vectors, labels = [], [], []
        for kind, coords in sheet.get_bboxlog():
            if kind not in ("stroke-path", "fill-path", "fill-image"):
                continue
            box = bounds(coords)
            if box is not None:
                group = images if kind == "fill-image" else vectors
                group.append(dict(kind="raster" if group is images else "vector", bbox=box))
        nts = False
        for block in sheet.get_text("blocks", sort=True):
            if block[6] == 0 and block[4].strip():
                text = " ".join(block[4].split())
                nts |= bool(re.search(r"\b(?:N\.?\s*T\.?\s*S|NOT TO SCALE)\b", text, re.I))
                box = bounds(block[:4])
                if box:
                    labels.append(dict(kind="text", bbox=box, hint=text[:48]))
        scan = bool(images) and (not labels or any(
            pymupdf.Rect(r["bbox"]).get_area() > .75 * rect.get_area() for r in images))
        warnings = ["NO_SCALE"]
        if nts:
            warnings.append("NTS")
        mixed = bool(images and (vectors or labels))
        if mixed:
            warnings.append("MIXED_CONTENT")
        if not labels:
            warnings.append("NO_NATIVE_TEXT")
        # Preserve at least one representative of each modality before filling spare slots.
        groups = [images, labels, vectors]
        hints = [g[i] for i in range(12) for g in groups if i < len(g)][:12]
        for item in hints:
            item["bbox"] = [round(x,3) for x in item["bbox"]]
        return dict(page=page, extent=list(rect), rotation=sheet.rotation, units="pt",
                    scan=scan, mixed=mixed, warnings=warnings, images=len(images),
                    vectors=len(vectors), text_blocks=len(labels), regions=hints,
                    truncated=sum(map(len, groups))>len(hints),
                    needs_vision=bool(images or vectors or not labels))


def focus(path: Path, page: int, bbox: list, dpi: int = 160) -> bytes:
    """Render source-linked locator and expanded context. Never scale a dimension from it."""
    info = atlas(path, page)
    _,_,w,h = info["extent"]
    if not isinstance(bbox, (list,tuple)) or any(type(v) not in (int,float) for v in bbox):
        raise ValueError("expected numerical bbox")
    x,y,u,v = _region(bbox,w,h)
    dx,dy = max(6,.35*(u-x)), max(6,.35*(v-y))
    outer = [max(0,x-dx),max(0,y-dy),min(w,u+dx),min(h,v+dy)]
    if info["units"]=="pt":
        low = max(1, int(72*320/max(w,h)))
        loc = Image.open(BytesIO(crop(path,page,dpi=low))).convert("RGB")
    else:
        with Image.open(path) as im:
            im.seek(page-1)
            if w*h>40_000_000:
                raise ValueError("raster decode budget exceeded")
            im.thumbnail((320,320))
            loc = im.convert("RGB")
    loc.thumbnail((320,320))
    detail = Image.open(BytesIO(crop(path,page,outer,dpi))).convert("RGB")
    scale = min(1480/detail.width, 1480/detail.height, 3)
    detail = detail.resize((max(1,round(detail.width*scale)),max(1,round(detail.height*scale))))
    ImageDraw.Draw(loc).rectangle((x*loc.width/w,y*loc.height/h,u*loc.width/w,v*loc.height/h),
                                  outline="#d30010",width=2)
    warning = ("PARTIAL: follow cropped leaders   " if outer != [0,0,w,h] else "") + " ".join(info["warnings"])
    result = Image.new("RGB",(max(660,loc.width+detail.width+48),
                              max(loc.height,detail.height)+90),"white")
    result.paste(loc,(12,64))
    result.paste(detail,(loc.width+28,64))
    draw = ImageDraw.Draw(result)
    draw.text((10,6),f"Page {page}  |  Locator in red  |  Expanded detail {bbox} {info['units']}",fill="#163047")
    draw.text((10,28),warning,fill="#9d2300")
    meta = PngImagePlugin.PngInfo()
    for name,data in (("target",bbox),("context",outer),("page",page)):
        meta.add_text(name,json.dumps(data))
    meta.add_text("warning",warning)
    data = BytesIO()
    result.save(data, format="PNG",pnginfo=meta)
    return data.getvalue()


def example() -> dict:
    return {"unit":"mm","tolerance":0.1,"datum":"D1","nts":False,"point":[2,3],
            "controls":[{"view":[x,y],"world":[100+2*x,200+2*y],"held_out":i==3}
                        for i,(x,y) in enumerate(((0,0),(1,0),(0,1),(3,4)))],
            "candidates":[{"id":"direct","datum":"D1","matrix":[[2,0,100],[0,2,200]]},
                          {"id":"mirror","datum":"D1","matrix":[[-2,0,100],[0,2,200]]}]}


def _numbers(values,shape):
    data = np.asarray(values)
    if data.shape != shape or data.dtype.kind not in "fiu" or not np.isfinite(data).all():
        raise ValueError("expected finite coordinates")
    return data.astype(float)


def register(spec: dict) -> dict:
    """Check 2-D affine candidates, not a reconstruction of unconstrained axes."""
    unknown = lambda msg: {"status":"UNKNOWN","reason":msg}
    try:
        if spec.get("nts") is not False:
            return unknown("unconfirmed scale or NTS")
        unit,datum = spec["unit"],spec["datum"]
        if not all(isinstance(s,str) and s.strip() for s in (unit,datum)):
            return unknown("missing common unit or datum")
        tol = float(_numbers(spec["tolerance"], ()))
        views, candidates = spec["controls"], spec["candidates"]
        if tol < 0 or not 4 <= len(views) <= 256 or not 1 <= len(candidates) <= 32:
            return unknown("invalid tolerance or control/candidate count")
        pixel = _numbers([v["view"] for v in views],(len(views),2))
        target = _numbers([v["world"] for v in views],pixel.shape)
        if any(type(v.get("held_out", False)) is not bool for v in views):
            return unknown("invalid control flags")
        hold = np.array([v.get("held_out",False) for v in views])
        x = np.column_stack((pixel,np.ones(len(views))))
        if (not hold.any() or (~hold).sum()<3 or np.linalg.matrix_rank(x[~hold])<3
                or len(np.unique(pixel,axis=0))!=len(pixel)):
            return unknown("need independent held-out controls and noncollinear anchors")
        point = np.append(_numbers(spec["point"],(2,)), 1.)
        seen, matches, residuals = set(), [], {}
        for cand in candidates:
            name = cand["id"]
            if not isinstance(name,str) or not name.strip() or name in seen:
                return unknown("ambiguous transform id")
            seen.add(name)
            if cand["datum"] != datum or cand.get("unit",unit)!=unit:
                return unknown("reconcile datum and unit first")
            matrix = _numbers(cand["matrix"], (2,3))
            if np.linalg.matrix_rank(matrix[:,:2])<2:
                return unknown("degenerate transform")
            with np.errstate(over="raise",invalid="raise"):
                residual = np.linalg.norm(x@matrix.T-target,axis=1)
                mapped = matrix@point
            if not np.isfinite(residual).all() or not np.isfinite(mapped).all():
                return unknown("nonfinite transform")
            residuals[name] = dict(fit=float(max(residual[~hold])),holdout=float(max(residual[hold])))
            if max(residual)<=tol:
                matches.append((name,mapped.tolist()))
        if len(matches)>1:
            return unknown("competing mappings need another independent control")
        if not matches:
            return {"status":"FAIL","residuals":residuals,"unit":unit}
        match,world = matches[0]
        return {"status":"PASS","selected":match,"world":world,"unit":unit,"datum":datum,
                "residuals":residuals,"scope":"2-D control agreement only"}
    except (AttributeError,KeyError,IndexError,TypeError,ValueError,ArithmeticError,np.linalg.LinAlgError):
        return unknown("invalid or incomplete control specification")
