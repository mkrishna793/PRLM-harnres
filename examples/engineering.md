# Smater RPLM | Working with projects

Run commands from the repository root after `uv sync --locked`. Keep project inputs separate from the private output workspace. Use only an authorized project folder. Files, raw output and decisions may contain sensitive engineering data.

## Local handoff without a key

```sh
.venv/bin/python examples/create_project.py .smater/example-input
.venv/bin/smater ask .smater/example-input 'Select the least-cost compliant DC-4 unit' --workspace .smater/example-work
```

The first command creates a synthetic four-file project once. The second prints a pending decision, its ID, a bounded context and any image paths. The model for this mode is the person or assistant operating the CLI. There is no hidden service listening for replies. Supply a decision using exactly the same goal, paths and returned ID.

```sh
.venv/bin/smater ask .smater/example-input 'Select the least-cost compliant DC-4 unit' --workspace .smater/example-work --reply - <<'JSON'
{"id":"PASTE_THE_PENDING_ID","answer":{"action":"plan","jobs":[{"op":"search","query":"superseded"},{"op":"files","limit":5}]}}
JSON
```

For each subsequent ID use one of these answer objects. The runtime executes permitted jobs, commits results, and asks for the next decision. A child question starts with a separate context. A successful child returns to its waiting parent. Repeating a completed goal reuses current results.

```json
{"action":"plan","jobs":[{"op":"reason","question":"Resolve the issued DC-4 backup input limit."}]}
{"action":"plan","jobs":[{"op":"crop","path":"scan.pdf","page":1,"bbox":[10,10,420,170],"dpi":130}]}
{"action":"finish","answer":"State the conclusion and assumptions here.","refs":["observed reference"]}
{"action":"hold","reason":"The applicable revision is illegible."}
```

Inspect the actual image before interpreting a note. Every finish in a nonempty project requires observed references. A real reference only establishes that the cited material was retrieved. It does not prove the interpretation. A finished model conclusion is labelled PROPOSED.

## Available jobs

| Operation | Inputs and behavior |
|---|---|
| `files`, `search`, `read` | Page inventory with offset and limit, query exact/related terms, then request a region by ref with an optional offset. Anchors identify pages, cells or rows. |
| `shell` | The command is list, read or search inside the project. Optional path, query and offset. There is no arbitrary shell string. |
| `crop` | Project path, one-based page, optional bounding box and DPI. PDF coordinates are displayed page points. Raster coordinates are pixels. |
| `cad`, `view`, `clearance` | Project path, plane xy/xz/yz for view, or a numerical clearance. Supports IFC, DXF, STL and OBJ within reader limits. |
| `code`, `apply` | Test a restricted numeric function. Run a passing recipe on new rows by its digest. |
| `optimize` | A catalogue with candidates, costs and bounds, or a linear model with c, constraints, bounds and integrality. Normalize units first. |
| `verify` | Quantities with units, optional uncertainty, scenario and kind. Give each rule an id, observed source ref, left and right expressions, and comparator. |
| `graph`, `graph_png` | Directed nodes, edges with source, target and flow, and signed external injections. Supply one common flow unit. |
| `recall` | Direct child job ID and optional offset. Reopens a compacted result or image. |
| `reason` | A smaller question, optionally with fixed coding cases inherited by its descendants. |

The index uses native text, tables and workbook formulas before image rendering. It supports text, CSV/TSV, JSON, DOCX, XLSX/XLSM, PDF and common raster images. Hidden cells and formula caches need review. Macros are never run. No OCR engine or spreadsheet recalculation engine is bundled. Scans require visual interpretation. Missing readers and extraction errors remain visible in inventory.

Image previews are sent on their originating step, up to two per turn. The workspace retains PNG files under `visuals/`. Large results get bounded previews. The model can recover omitted observations through `recall`. The current agent conservatively invalidates the whole goal on a changed project manifest. The lower-level runtime also supports dependency-specific tags.

## Example of a repair

Send a numeric function with a test. If the reported result fails, propose corrected source against the same tests. A coding subagent with fixed cases cannot replace them in a nested call.

```json
{"action":"plan","jobs":[{"op":"code","source":"def solve(x, gap): return x + 2*gap","cases":[{"inputs":{"x":10,"gap":2},"expected":14}]}]}
{"action":"plan","jobs":[{"op":"apply","recipe":"REPLACE_WITH_PASSING_DIGEST","rows":[{"x":82,"gap":2}]}]}
```

The model path interprets a restricted Python syntax tree. It supports scalar arithmetic, assignments and allowlisted math operations. Passing candidates are saved under `recipes/`. Tests show agreement on supplied cases. They do not authorize arbitrary code, operating system access or production release.

## Trusted IPython workbench

The dedicated IPython worker preloads `eng` alongside NumPy, SciPy, SymPy and Pint. Try

```sh
.venv/bin/smater kernel 'eng.optimize({"c":[1,2],"constraints":[{"a":[1,1],"min":3}],"bounds":[[0,4],[0,4]],"integrality":[1,1]})'
.venv/bin/smater kernel 'eng.graph({"nodes":["A","B"],"edges":[{"source":"A","target":"B","flow":5}],"injections":{"A":5,"B":-5}})'
```

Other Python operations include `eng.extract(path)`, `eng.project(input_dir, work_dir)` followed by `.scan()`, `eng.cad(path)`, `eng.view(path,"xz")`, `eng.crop(path)`, `eng.graph_png(spec)` and `eng.verify(spec)`. Renderers return PNG bytes. Keep trusted notebook work separate from the controlled agent path. The worker runs with local user privileges.

## Optional model endpoint

Only supply `--endpoint` when sending the project excerpts and requested images to that endpoint is authorized. Use a full Chat Completions compatible URL accepting JSON object mode, image URLs, max_completion_tokens and usage metadata. Also specify `--model`. Authentication uses the optional `SMATER_API_KEY` environment variable. Remote traffic requires HTTPS. Loopback HTTP is allowed for local inference.

Use `--input-rate` and `--output-rate` in integer microdollars per token, conservatively rounded up, and `--budget-micros` for the project cap. Use a fresh workspace for a new budget or provider. The coordinator reserves up to 28,000 times the higher rate before one call. One provider and model serve the entire tree. The default ceiling is 30 calls and 300,000 context accounting units. Local handoffs use byte estimates and an image allowance, not measured provider tokens. Remote usage depends on the endpoint's meter. Review outstanding leases after network failures. This release tests the transport with mocked requests only.

## Limits of interpretation

Wireframe projections and axis-aligned bounding boxes help locate potential interference. They cannot establish exact solid clearance. DXF coverage is limited to supported model-space entities. Unitless mesh coordinates need an external unit declaration. The solver checks the supplied numerical model. Physical checks cover represented quantities, declared scenarios, unit rules and a supported linear symbolic subset. Ambiguous or unsupported physics may remain UNKNOWN. Full PLE benchmarking, regulatory validation and arbitrary CAD editing are outside this release.
