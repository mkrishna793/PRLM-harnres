# Four-domain calculations and evaluation

Use Python 3.11+ on a POSIX host. From the repository root run `uv sync --locked`. No model is required for these calculations.

```sh
.venv/bin/smater engineering --examples --out .smater/my-first-package
.venv/bin/smater readback .smater/my-first-package
.venv/bin/smater audit --out .smater/my-first-audit
.venv/bin/smater kernel 'eng.solve(eng.examples()[0]["inputs"])'
```

Use new output directories. [Example inputs](../reports/Smater-Engineering/inputs.json) are a template for a list of cases. Replace the values, case identifiers, sources and governing limits with the actual project data. Use `smater engineering --inputs path/to/cases.json --out path/to/new-release`. The command emits a report, native workbook, CSV, source and result records, five possible schematic types in DXF and a drawing PDF. Use `--no-drawings` if the geometry is unavailable. The combined drawing sheets are not to scale. Readback checks file hashes, reruns the calculations, opens the issued documents and compares drawing identities, labels and linework. Review `engineering_status` separately from file integrity.

| Kind | Calculation | Necessary limitations |
|---|---|---|
| feeder | Balanced three-phase feeder phasors, current limits, loss, voltage drop and catalogue selection | Fixed receiver voltage, lagging power factor and supplied current limits. No full network or code compliance analysis |
| piping | Series pipe losses, head, power, energy and annual cost | Steady flow, supplied fluid properties, efficiency and tariff. No transient or branched network simulation |
| thermal | Sensible heat rate and capacity margin | Constant specific heat and declared temperature difference |
| beam | Linear prismatic beam finite elements, reactions, bending stress and displacement | No shear, buckling, stability or connection design |
| drainage | Rational runoff and steady Manning analysis with channel cost ranking | Supplied catchments and rainfall. No backwater or transient flood modelling |

## Agent actions

In a local `ask` session use `schema` with a named kind to obtain its input structure. Those example values carry no authority. Obtain values from the project. Then use `solve` with `spec` and a list of observed `refs`, and `issue` with `cases` set to an array of the returned case digests. A reasoning child passes the case handles back to its parent. The scheduler rejects references it has not seen. It cannot guarantee that a real reference supports the chosen number. Preserve explicit unknowns. Packages are created under the session's private `packages/` directory.

The visual operations `atlas` and `focus` accept a document path and one-based page. Supply a bounding box to focus. The result includes a locator plus expanded detail. For `register` supply named affine mappings, control points, held-out points, units, datum, tolerance and explicit scale status. See `smater_rplm.vision.example()`. Ambiguous mappings and NTS views do not establish distances.

## PLE development bridge

The [official kit](https://github.com/google-research/ple) is a separate checkout. The local `audit` command reads its public task inventory and runs our regression battery. It never grades PLE. A fresh installation needs a checkout at `.smater/ple-official` or an explicit `--kit`.

The diagnostic server uses the evaluator's local `--url` protocol. Run `.venv/bin/smater ple-serve --workspace .smater/ple-handoff`. It binds loopback port 8765. Each session gets a private directory. For a pending decision read `request.json`. Save one JSON decision object to a temporary file and atomically rename it to `<request-id>.json`. The decision format is the inner answer object in [the engineering guide](engineering.md). For allowed output files, a final decision can include an `exports` map from new explicit task output paths to locally verified package files relative to the private workspace. The bridge checks the path, artifact integrity, engineering status and byte readback.

The bridge is for local development with a host decision maker. It is not an autonomous competition submission. It imports visible regular inputs under /filesystem and /app/files, with a 10 MB per-file and 256 MB aggregate limit. Oversized transfers, truncated inventories and unsupported paths stop the session. The transport includes MCP RPC support. The development bridge does not automatically handle app-specific workflows, submission ZIP composition or arbitrary custom deliverable formats. Some official tasks require those capabilities. Do not distribute project data or attach credentials to an evaluation report.

For an authorized run follow the [official evaluator guide](https://github.com/google-research/ple/blob/main/eval/README.md). Task access, a running compatible Docker environment, Harbor and any required judge configuration are separate prerequisites. Use the official runner's `--tasks-dir` for an already authorized local task bundle. No model API credentials are bundled.
