# Smater RPLM 2.0.0

## Scope

This is the development build. The solver, campaign, prepared images, pending task and previous submissions stay separate. Promote a reviewed build only after reconciling an interrupted attempt. A green local suite does not establish PLE accuracy.

## Running offline

From the development root, with the provisioned virtual environment available, run

```sh
export PATH="$PWD/.venv/bin:$PATH"
SMATER_TEST_OMPYTHON=1 .venv/bin/python -B -m unittest discover -s tests
.venv/bin/python -B -m examples.v2_acceptance
```

The second command runs a local 100-point candidate study through the persistent kernel with PySpice and ngspice. The optimization uses the worst corner error for a one-pole RC circuit. The nominal cutoff is checked by simulation. The ±1% resistance and ±5% capacitance corners are calculated analytically. Keep the two cells in the same trusted kernel.

Optional binaries are provisioned outside the Git tree. The development environment uses a local Xyce 7.10 install, the existing native engineering prefix for CalculiX, OpenModelica and pyOptSparse, and the Python dependencies OMPython, pyzmq, sqlitedict and mdolab-baseclasses. Native prefix links are machine-specific. A clean clone needs its own engine provision. Set SMATER_SOLVER_PREFIX to an absolute installation prefix with bin/ and expose the matching Python packages. Avoid placing the entire prefix's site-packages ahead of the project environment. Check engine_info() inside the intended worker. Code_Aster and Ansys MAPDL remain separate optional dependencies.

## Controller and SDK usage

The existing MCP entry points remain the boundary for the solver. These examples describe plan jobs or isolated task code. No new host shell is exposed.

1. Read the notebook v2 summary. Use notebook(section="triage",query="template",offset=0) for exact paths, revisions and candidate spreadsheet headers. Use notebook(section="packages",query="scipy") for the task interpreter. Flags are based on names, and sheets with title blocks may need an explicit header row. Text in input files is untrusted evidence.
2. Bind relevant quantities to source references first. For an unambiguous primitive use compute(method="auto", inputs={"kva":100,"volts_ll":400,"pf":0.9}). Use compute(method="list") and compute(method="settlement",describe=true) to discover signatures. A graph-linked calculation looks like the following job.
   
```json
{"op":"compute","method":"stress","inputs":{"axial_N":{"$fact":"load","unit":"N"},"area_m2":0.5},"save_as":"axial_stress"}
```

3. A calculation receipt means the named operation ran. It does not prove that its physical model applies. Confirm dimensions, boundary conditions and controlling references. Use independent checks or another derivation before accepting a design. A manual memo submitted as verified is kept open. Automatic verified results require the engineering graph's existing checks.
4. For general Python, use a top-level facts argument alongside spec to bind values into FACTS. A saved, tested analysis is linked to its bound graph sources. Supply units and do not silently cast dimensioned inputs to raw floats.
5. Submit compatible independent operations in one plan. Use contiguous dependencies with references such as $0.field for an automatic chain. Use pipeline(mode="build",steps=[...],artifacts=[...]) for serial file generation. Keep one root writer.
6. The latest batch receives at least 24 KiB of default MCP capacity when tagged by V2, subject to an explicit operator override. Older rows compact first. Oversized rows retain recall handles. The task interpreter still has a separate stdout limit, as does the model decision channel.

### Python in the task container

```python
from smater import eng, io, verify

flow = eng.convert(75, "gpm", "m^3/s")
head = eng.head_loss(flow, 120, 0.08, darcy=0.022, K=3)
state = io.save({"flow": flow, "head": head})
print(state)
```

The isolated worker receives the packaged SDK in the request when the code or tests refer to smater. This does not change the benchmark image. Libraries such as openpyxl, PyMuPDF, python-docx, ezdxf, Pint, SciPy and NumPy are imported on demand and must be available where used. Check package availability first. The source bundle counts against the remote request limit. Split long cells.

Persistent CPython/IPython retains objects across trusted calls. Isolated task cells are still fresh processes. Within a running task, io.save and io.load share content-addressed JSON values. They cannot restore an erased container or a live interpreter after a crash. io.reusable validates source against supplied examples and returns a local receipt. io.restore_tool explicitly retests and loads that function only in isolated task Python. Review examples and source before reuse. No function is automatically published across tasks.

### Incremental computation

```python
from smater import io
steps = [
    dict(name="fan", method="affinity", inputs={"speed_ratio":{"from":"speed"}}),
    dict(name="other", method="lmtd", inputs={"dt1":50,"dt2":25})
]
a = io.incremental(steps, {"speed":1.1})
b = io.incremental(steps, {"speed":1.2}, previous=a)
assert b["changed"] == ["fan"] and b["reused"] == ["other"]
```

Use receipts only from the same trusted study. Application calls, mutable Python and file writes are never transparently replayed. The controller's per-task SQLite ledger stores versions, dependency links and counts. Unbound operations conservatively depend on the project manifest. Automatic routing uses input signatures, with textual recommendations as hints. Always check model scope. Deep recursion is available but the scheduler reserves calls for delivery and deduplicates repeated conflict branches.

### Verification

```python
from smater import verify
rules = dict(files=["results.json","schedule.xlsx","report.md"], root_only=True,
             id="ID", metrics=["power_kW"], rtol=1e-7)
review = verify.audit(OUT[0], rules)
assert review["ok"], review["errors"]
```

Optional fields include templates keyed by expected XLSX filename and sheet name with row and header, required_columns, citation, resolution, allow_null and forbidden_overlap. For grounding, pass sources mapping filenames to lists of status flags. For text overlap, pass references as an iterable of reference text. A 12-word match is a review signal. Exact filename, interpretation and template rules need the project contract. An automatically inferred numeric mismatch or ambiguous citation is a warning. Explicit contract violations are errors. PDF reference scanning is bounded and may be partial. Review scans with OCR separately.

A separate validation call reads back the generated manifest before final delivery. The reviewer gets checklist labels and the original goal. It should reconstruct governing values independently, investigate exceptions and compare outputs with the original evidence.

## Recovery

An interrupted campaign with an unfinished mailbox is held on the current task. A closed-worker snapshot in recovery-v2 stores database backups, metadata and hashes, without grant files. Keep the original task folder and blob storage. Use smater_ops.checkpoints.inspect(attempt) to verify the snapshot before reconciliation. If an application transaction or output might have succeeded, inspect authoritative state before retry. Never replay pending decisions automatically. The snapshot preserves evidence, not a stopped container's RAM or a guaranteed live session.

## Acceptance criteria

Run the full synthetic suite with the target engines. Validate the actual staged package, test the model handoff in an isolated practice campaign, and compare held-out performance using the same model, budget, grading and task data. Log context bytes separately from provider tokens. No PLE score, time or cost improvement should be inferred from synthetic tests.

## Evidence and feasibility

Use the existing plan channel. No additional MCP permission is needed. The short guide is available via `guide(name="bounds")`. The root owns the task's persistent checklist. Subtasks can inspect and challenge the evidence. Changing input versions invalidates the checklist. Changing the checklist requires a new artifact check and review.

1. Inspect brief IDs with `bounds(action="goals")` and follow `next`. Use search or read to obtain source references, and `notebook(section="cad",query="...")` for drawing annotations. In task Python, `io.dxf_summary(path,offset=0,limit=100)` returns drawing units, annotations, positions and approximate bounding boxes. Inspect overrides, hidden layers and warnings. Dimension measurements use drawing coordinates. Verify units and applicability independently.
2. Submit an isolated root plan. Example for a synthetic thermal limit:

```json
{"action":"plan","jobs":[{"op":"bounds","items":[{"name":"inlet","kind":"range","min":5,"max":32,"unit":"degC","ref":"observed-chunk-reference","quote":"Inlet must remain between 5 and 32 degC."}],"ready":true}]}
```

For one-sided constraints supply min or max under its matching kind. Use fixed with value for exact geometry. Record scope rules or rejected alternatives using rule or excluded and a reason. Quote the current source exactly and include a derivation for calculated or converted limits. Resolve conflicts before marking ready. Each upsert replaces the named entry. Read the active entries with `bounds()`.

3. Filter every case via `verify.bounds(numeric_rows, observations)["ok"]` before comparing objectives. Supply [value, unit] per name. The controller intercepts explicit optimization jobs, recognizable optimizer calls and objective-driven deliveries. A custom Python optimizer can use arbitrary code, so the controller cannot infer every constraint or guarantee the completeness of a model's checklist.
4. Independent delivery review uses `bounds(action="inspect")` and `bounds(action="goals")` with offsets. Follow source anchors to the originals. Reopen all delivered files, independently reconstruct critical results and use `verify.witness({"inlet":[low,high,"degC"]})` in the final tested review cell. Emit numeric evidence once with short stdout. Use [value,unit] for a single observation. The audit field on PASS must include method, checks keyed by all names, and coverage keyed by all brief IDs with deliverable locations. Numeric observations must match the cell. Explain nonnumeric checks in text. Return REVISE with findings if evidence is missing, limits are exceeded or assumptions are unjustified.

This is a task-local evidence check. The reviewer still needs to verify source applicability, calculation independence and whether the full requirements were discovered.

