# Smater 5.2 and RLB 3.2

## Observe before planning

Use the five existing MCP calls. The solver supplies flat jobs inside smater_decide. No new client permissions are needed. Only previously indexed input files with matching hashes can be observed. The local parser accepts a restricted Python expression for row projection and has no model-defined file or network operations. Python builders and unrestricted calculations still require the reviewed plan and checked Studio studies.

```json
{"action":"plan","jobs":[{"op":"extract","path":"measurements.csv","where":{"A":"panel"},"select":{"volts":"float(B.split()[0])"}},{"op":"extract","path":"scope.ifc","where":{"type":"IFCFLOWTERMINAL"}}]}
```

Read the returned count before selecting a zero-based row. Use zoom(handle,offset,limit) and fields for columns. For a wide row, repeat the same offset with char_offset=next_char. Empty matches are not evidence of absence. PDF and DOCX data comes from indexed chunks. The image reader locates tiles for visual review. Check original pages, OCR and scales separately. DXF and STEP rows are literal entities, not resolved geometry. LM-63 tables support TILT=NONE. Inspect other encodings manually. Spreadsheet cached results can be stale.

## Bind observations

In an approved Studio program a case input can be {"$obs":"<handle>","row":0,"field":"volts","unit":"V"}. Check each source unit. Values are converted to the operation's input units. The receipt records location and checksums. References, bounds, applicability, independent reviews and comparisons remain separate. For a literal correction use compute(method=studio,action=update,base=program_handle,changes={"energy":{"time_s":4}}). Submit a replacement declaration to change a measured or derived input. Follow impact.recheck and repeat affected checks. Final verification replays the graph without relying on the experiment cache.

## Keep context small

Use zoom(level=0) for task gaps, 1 for memory, 2 for scoped observations, 3 with requirement for a receipt, 4 with path for a source text page. Use zoom(section=...) to recover stable notebook fields. The compact Studio manual includes a link to its longer paged form. Context budget units are local estimates, not billed provider tokens.

## Isolated Python

```python
from smater import extract52, rlb
rows = extract52.rows("measurements.csv", input_bytes)
values = extract52.query(rows, where={"A":"panel"}, select={"volts":"float(B.split()[0])"})
first = rlb.revise(steps)
branch = rlb.revise(steps, previous=first, changes={"energy":{"time_s":4}})
print(branch["changed"], branch["reused"], branch["impacted"])
```

Receipts for these experiments are local to the Python process. Only Studio publishes to the task graph. Raw tables and results do not move between tasks.
