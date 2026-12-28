"""Native extraction with source anchors. Crops use displayed page coordinates."""
import csv
import io
import json
import math
import struct
import zipfile
from pathlib import Path

import openpyxl
import pymupdf
from defusedxml.ElementTree import iterparse
from openpyxl.utils.cell import range_boundaries
from PIL import Image

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff", ".bmp"}
_OFFICE = {".xlsx", ".xlsm", ".docx", ".pptx"}
SUPPORTED = IMAGE_EXTENSIONS | _OFFICE | {
    ".xml", ".svg", ".ply",
    ".txt", ".md", ".rst", ".log", ".csv", ".tsv", ".json", ".jsonl", ".pdf",
    ".py", ".c", ".cpp", ".h", ".hpp", ".m", ".sh",
    ".yaml", ".yml", ".toml", ".ini", ".cfg",
    ".inp", ".sp", ".cir", ".net",
    ".html", ".htm", ".tex", ".bib", ".ipynb",
}
MAX_BYTES = 64 << 20
MAX_PIXELS = 8_000_000
MAX_RECORDS = 50_000
MAX_TEXT = 4 << 20
MAX_PAGES = 2048


class _Rejected(ValueError):
    """Only bounded, reader-authored reasons may be stored in the inventory."""
    @property
    def diagnostic(self):
        return str(self)[:120]


def _check(path):
    ext = path.suffix.lower()
    if ext not in SUPPORTED:
        raise _Rejected(f"unsupported format {ext}")
    if not path.is_file() or path.stat().st_size > MAX_BYTES:
        raise _Rejected("not a regular file or exceeds input limit")
    return ext


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise _Rejected("duplicate JSON field")
    return obj


def _number(token):
    value = float(token)
    if not math.isfinite(value):
        raise _Rejected("nonfinite JSON field")
    return value


def _plain(path, ext):
    if path.stat().st_size > MAX_TEXT:
        raise _Rejected("text exceeds extraction limit")
    with path.open(encoding="utf-8-sig", newline="") as source:
        if ext in (".csv", ".tsv"):
            reader = csv.reader(source, delimiter="," if ext == ".csv" else "\t", strict=True)
            for i, row in enumerate(reader, 1):
                if row:
                    yield dict(anchor=f"row {i}", text=json.dumps(row, ensure_ascii=False))
            return
        if ext == ".json":
            obj = json.load(source, object_pairs_hook=_unique, parse_float=_number,
                            parse_constant=_number)
            if isinstance(obj, dict):
                for key, value in obj.items():
                    yield dict(anchor=f"key {key}", text=json.dumps({key:value}, ensure_ascii=False))
                return
            for i, value in enumerate(obj if isinstance(obj, list) else [obj]):
                yield dict(anchor=f"index {i}", text=json.dumps(value, ensure_ascii=False))
            return
        if ext == ".ipynb":
            obj = json.load(source, object_pairs_hook=_unique, parse_float=_number,
                            parse_constant=_number)
            if not isinstance(obj, dict) or not isinstance(obj.get("cells"), list):
                raise _Rejected("invalid notebook structure")
            for i, cell in enumerate(obj["cells"], 1):
                if not isinstance(cell, dict):
                    raise _Rejected("invalid notebook cell")
                ctype = str(cell.get("cell_type", "unknown"))
                src = cell.get("source", "")
                text = "".join(src) if isinstance(src, list) else str(src)
                if text.strip():
                    yield dict(anchor=f"cell {i} ({ctype})", cell_type=ctype,
                               text=text.rstrip("\r\n"))
            return
        for i, line in enumerate(source, 1):
            if line.strip():
                if ext == ".jsonl":
                    json.loads(line, object_pairs_hook=_unique, parse_float=_number,
                               parse_constant=_number)
                yield dict(anchor=f"line {i}", text=line.rstrip("\r\n"))


def _office(path, ext):
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        if len(names) > 4096 or len(names) != len(set(names)) or sum(x.file_size for x in z.infolist()) > MAX_BYTES:
            raise _Rejected("Office expansion limit exceeded")
        embedded = sum(name.startswith(("word/media/", "xl/media/", "xl/charts/",
                                        "word/charts/", "xl/embeddings/", "word/embeddings/",
                                        "ppt/media/", "ppt/charts/", "ppt/embeddings/"))
                       and not name.endswith("/") for name in names)
        if embedded:
            yield dict(anchor="embedded", embedded=embedded, partial="Office embedded content",
                       text=f"{embedded} unparsed embedded media, chart or object parts")
        if ext == ".pptx":
            if "ppt/presentation.xml" not in names:
                raise _Rejected("missing PPTX presentation")
            slides = sorted(
                name for name in names
                if name.startswith("ppt/slides/slide") and name.endswith(".xml")
            )
            for name in slides:
                slide_name = Path(name).stem
                with z.open(name) as xml:
                    para = 0
                    for _, node in iterparse(xml, forbid_dtd=True):
                        if node.tag.endswith("}p"):
                            para += 1
                            text = "".join(e.text or "" for e in node.iter() if e.tag.endswith("}t"))
                            if text.strip():
                                yield dict(anchor=f"{slide_name}/p{para}", text=text)
                            node.clear()
            return
        if ext == ".docx":
            if "word/document.xml" not in names:
                raise _Rejected("missing DOCX body")
            for name in names:
                if not name.startswith(("word/document.", "word/header", "word/footer",
                                        "word/footnotes.", "word/endnotes.", "word/comments.")):
                    continue
                with z.open(name) as xml:
                    para = 0
                    for _, node in iterparse(xml, forbid_dtd=True):
                        if node.tag.endswith("}p"):
                            para += 1
                            text = "".join(e.text or "" for e in node.iter() if e.tag.endswith("}t"))
                            if text.strip():
                                yield dict(anchor=f"{name}/p{para}", text=text)
                            node.clear()
            return
        # Reject huge sparse merges before the workbook reader expands them in memory.
        count = 0
        for name in names:
            if name.startswith("xl/worksheets/") and name.endswith(".xml"):
                with z.open(name) as xml:
                    for _, node in iterparse(xml, forbid_dtd=True):
                        if node.tag.endswith("}c"):
                            count += 1
                        if node.tag.endswith("}mergeCell"):
                            x,y,u,v = range_boundaries(node.attrib["ref"])
                            if not (1 <= x <= u <= 16384 and 1 <= y <= v <= 1048576):
                                raise _Rejected("invalid workbook merge range")
                            count += (u-x+1)*(v-y+1)
                        if count > MAX_RECORDS:
                            raise _Rejected("workbook cell limit exceeded")
                        node.clear()
    wb = openpyxl.load_workbook(path, keep_links=False)
    cached = openpyxl.load_workbook(path, data_only=True, keep_links=False)
    try:
        for sheet in wb.worksheets:
            # Sparse traversal avoids expanding a sheet just because its last cell is XFD1048576.
            hidden_cols = {i for col in sheet.column_dimensions.values() if col.hidden
                           for i in range(max(1, col.min), min(col.max, 16384)+1)}
            for (row, col), cell in sorted(sheet._cells.items()):
                if cell.value is None:
                    continue
                hidden = (sheet.sheet_state != "visible" or col in hidden_cols or
                          bool(getattr(sheet.row_dimensions.get(row), "hidden", False)))
                anchor = f"{sheet.title}!{cell.coordinate}"
                rec = dict(anchor=anchor, text=str(cell.value), hidden=hidden,
                           sheet_state=sheet.sheet_state,
                           number_format=cell.number_format)
                if cell.data_type == "f":
                    formula = getattr(cell.value, "text", cell.value)
                    value = cached[sheet.title][cell.coordinate].value
                    if not isinstance(value, (int, float, str, bool, type(None))):
                        value = str(value)
                    rec.update(formula=str(formula), cached=value,
                               text=f"{formula} [unverified cache: {value}]")
                if cell.comment:
                    rec["text"] += " [comment: " + cell.comment.text + "]"
                yield rec
    finally:
        wb.close()
        cached.close()


def _pdf(path):
    with pymupdf.open(path, filetype="pdf") as doc:
        if doc.needs_pass:
            raise _Rejected("encrypted PDF")
        if not 0 < len(doc) <= MAX_PAGES:
            raise _Rejected("empty PDF or page limit exceeded")
        for i, page in enumerate(doc, 1):
            counts = [kind for kind, _ in page.get_bboxlog()]
            vectors = counts.count("stroke-path") + counts.count("fill-path")
            images = counts.count("fill-image")
            blocks = [b for b in page.get_text("blocks", sort=True)
                      if b[6] == 0 and b[4].strip()]
            rect = list(page.rect)
            yield dict(anchor=f"p{i}", page=i, bbox=rect, vectors=vectors,
                       images=images, scan=bool(images and not blocks),
                       text=f"Page {i}: {vectors} vector paths, {images} images",
                       needs_vision=bool(images or vectors or not blocks))
            for j, block in enumerate(blocks, 1):
                box = pymupdf.Rect(block[:4]) * page.rotation_matrix
                yield dict(anchor=f"p{i}/block{j}", page=i, bbox=list(box),
                           text=block[4].strip())


def _images(path):
    with Image.open(path) as image:
        if image.n_frames > MAX_PAGES:
            raise _Rejected("too many image frames")
        for page in range(1, image.n_frames+1):
            image.seek(page-1)
            w, h = image.size
            yield dict(anchor=f"image {page}", page=page, bbox=[0,0,w,h],
                       scan=True, needs_vision=True, text=f"Raster image {w}x{h}")


def _xml(path, ext):
    # Validate without loading external resources. Retain exact markup and line numbers.
    if path.stat().st_size > MAX_TEXT:
        raise _Rejected("XML exceeds text limit")
    with path.open("rb") as source:
        nodes = iterparse(source, events=("start", "end"), forbid_dtd=True)
        _, root = next(nodes)
        svg = root.tag.split("}")[-1] == "svg"
        if ext == ".svg" and not svg:
            raise _Rejected("expected SVG root")
        for _, element in nodes:
            element.clear()
    for i, record in enumerate(_plain(path, ext)):
        if svg and i == 0:
            record.update(partial="SVG markup only")
        yield record


_PLY_TYPES = dict(char="b", uchar="B", short="h", ushort="H", int="i", uint="I",
                  float="f", double="d", int8="b", uint8="B", int16="h", uint16="H",
                  int32="i", uint32="I", float32="f", float64="d")


def _ply(path):
    """Summarize fixed-width vertex-first PLY without interpreting faces or scene units."""
    with path.open("rb") as source:
        if source.readline(16).strip() != b"ply":
            raise _Rejected("missing PLY signature")
        encoding = count = None
        properties = {}
        vertex = False
        while True:
            line = source.readline(4097)
            if not line or len(line) > 4096 or source.tell() > 65536:
                raise _Rejected("invalid PLY header")
            fields = line.decode("ascii").split()
            if not fields or fields[0] in {"comment", "obj_info"}:
                continue
            if fields == ["end_header"]:
                break
            if fields[0] == "format" and len(fields) == 3 and fields[2] == "1.0":
                encoding = fields[1]
            elif fields[0] == "element" and len(fields) == 3:
                vertex = fields[1] == "vertex"
                if vertex != (count is None):
                    raise _Rejected("expected one leading vertex element")
                if vertex:
                    count = int(fields[2])
            elif fields[0] == "property" and count is not None:
                if vertex:
                    if (len(fields) != 3 or fields[1] not in _PLY_TYPES or
                            fields[2] in properties or len(properties) >= 64):
                        raise _Rejected("unsupported vertex layout")
                    properties[fields[2]] = _PLY_TYPES[fields[1]]
            else:
                raise _Rejected("unsupported PLY header")
        if count is None or not 0 < count <= 2_000_000:
            raise _Rejected("invalid or excessive vertex count")
        order = [list(properties).index(key) for key in "xyz"]
        if encoding not in {"ascii", "binary_little_endian", "binary_big_endian"}:
            raise _Rejected("unknown PLY encoding")
        layout = struct.Struct((">" if encoding == "binary_big_endian" else "<")
                               + "".join(properties.values()))
        low, high = [math.inf]*3, [-math.inf]*3
        for _ in range(count):
            if encoding == "ascii":
                line = source.readline(4097)
                values = line.split()
                if len(line) > 4096 or len(values) != len(properties):
                    raise _Rejected("invalid vertex row")
            else:
                values = layout.unpack(source.read(layout.size))
            for axis, index in enumerate(order):
                value = float(values[index])
                if not math.isfinite(value):
                    raise _Rejected("nonfinite vertex")
                low[axis] = min(low[axis], value)
                high[axis] = max(high[axis], value)
        yield dict(anchor="vertices", vertices=count, encoding=encoding, bounds_xyz=[low, high],
                   partial="PLY vertex summary",
                   text=f"PLY {encoding}, {count} vertices, XYZ bounds {low} to {high}, "
                        f"units unspecified. Properties: {', '.join(properties)}")


def extract(path: Path) -> list[dict]:
    """Return bounded source regions, or reject rather than silently truncate."""
    path = Path(path)
    ext = _check(path)
    try:
        if ext in _OFFICE:
            records = _office(path, ext)
        elif ext in {".svg", ".xml"}:
            records = _xml(path, ext)
        elif ext == ".ply":
            records = _ply(path)
        elif ext == ".pdf":
            records = _pdf(path)
        elif ext in IMAGE_EXTENSIONS:
            records = _images(path)
        else:
            records = _plain(path, ext)
        result = []
        length = 0
        for item in records:
            length += len(json.dumps(item, allow_nan=False, ensure_ascii=False))
            if len(result) >= MAX_RECORDS or length > MAX_TEXT:
                raise _Rejected("document region limit exceeded")
            result.append(item)
        return result
    except _Rejected:
        raise
    except Exception as e:
        raise ValueError(f"cannot extract {path.name}: {str(e)[:160]}") from e

def _region(bbox, width, height, scale=1):
    box = (0, 0, width, height) if bbox is None else tuple(bbox)
    if len(box) != 4 or not all(math.isfinite(v) for v in box):
        raise ValueError("expected four finite region coordinates")
    x,y,u,v = box
    if not (0 <= x < u <= width and 0 <= y < v <= height):
        raise ValueError("region outside image or empty")
    if (math.ceil((u-x)*scale)+1)*(math.ceil((v-y)*scale)+1) > MAX_PIXELS:
        raise ValueError("crop exceeds pixel budget")
    return box


def crop(path: Path, page: int = 1, bbox=None, dpi: int = 120) -> bytes:
    """Return a PNG. One-based pages, PDF points at display rotation or raster pixels."""
    path = Path(path)
    ext = _check(path)
    if type(page) is not int or not 1 <= page <= MAX_PAGES or type(dpi) is not int or not 1 <= dpi <= 600:
        raise ValueError("page or DPI out of bounds")
    try:
        if ext == ".pdf":
            with pymupdf.open(path, filetype="pdf") as doc:
                sheet = doc[page-1]
                box = _region(bbox, sheet.rect.width, sheet.rect.height, dpi/72)
                return sheet.get_pixmap(dpi=dpi, clip=pymupdf.Rect(box), alpha=False).tobytes("png")
        if ext not in IMAGE_EXTENSIONS:
            raise ValueError("expected PDF or raster")
        with Image.open(path) as image:
            image.seek(page-1)
            if image.width * image.height > 40_000_000:
                raise ValueError("source exceeds raster decode limit")
            x,y,u,v = _region(bbox, image.width, image.height)
            region = image.crop((math.floor(x), math.floor(y), math.ceil(u), math.ceil(v)))
            out = io.BytesIO()
            region.convert("RGB").save(out, format="PNG")
            return out.getvalue()
    except Exception as e:
        raise ValueError(f"cannot crop {path.name}: {str(e)[:160]}") from e
