# Smater document tools 2.2

This is a feature update for the V2 protocol. A running campaign keeps its pinned code. Start a newly staged runtime to use these tools. Install the controller dependencies with `uv sync --locked --inexact`. The SDK ships with each new Python worker. A task image with no report libraries can use the controller's `document` tool.

## Read and locate evidence

Ask for `manual(section="documents")` or `document(action="help")`. Use `read(path=...)` for the indexed text. For a custom calculation use the SDK within Smater Python.

```python
from smater import io, docs
page = io.read("spec.pdf", page=2)["text"]
schedule = io.read("loads.xlsx", sheet="Inputs")["text"]
memo = io.read("comments.docx", offset=0, limit=2000)["text"]
```

The task index is built in memory from extracted project chunks. It incorporates successful message reads through the task MCP and restores saved messages for that project version. It does not fetch an inbox. Search suggestions use FTS5 and RapidFuzz. Only an exact source, physical page, clause and value match counts for the citation check. Keep units and capitalization. Use the source path returned by the tool.

```json
{"action":"plan","jobs":[{"op":"document","action":"find","query":"4.1 rated pressure"},{"op":"document","action":"check","path":"spec.pdf","page":2,"clause":"4.1","value":"220 kPa"}]}
```

Write `[spec.pdf | p.2 | 4.1 | 220 kPa]` in prose for dependable checking. Simple references like `spec.pdf, p. 2, §4.1: 220 kPa` also work. Use brackets for paths with spaces, complex units or longer values. Source headings, table extraction and OCR can be ambiguous. Follow up on scans with `spatial` and inspect any unverified assumptions. Free-form paraphrases and unstated requirements need review.

## Register the expected delivery

The root can register one contract per source version in a standalone plan. Read the actual requirements before registering. The harness cannot infer the full list of required IDs from an incomplete schedule. Any schema, citation count or link declared here becomes mandatory during building and final readback. The example filenames are the contents of the ZIP.

```json
{
  "action": "plan",
  "jobs": [{
    "op": "document", "action": "register",
    "contract": {
      "files": ["memo.pdf", "schedule.csv", "register.json"],
      "minimum": {"memo.pdf": 1},
      "schedules": {
        "schedule.csv": {
          "id": "tag", "expected": ["P-01"], "strict": true,
          "columns": {"tag": {"type":"str"}, "kPa": {"type":"number", "min":0}}
        },
        "register.json": {
          "id": "row",
          "columns": {"row":{"type":"str"}, "path":{"type":"str"}, "page":{"type":"int"}, "section":{"type":"str"}, "limit":{"type":"str"}}
        }
      },
      "trace": {"requirements":["R1"], "schedule":"schedule.csv", "register":"register.json", "links":[["R1","P-01","C1"]]},
      "citations": [{"file":"register.json","source":"path","page":"page","clause":"section","value":"limit"}]
    }
  }]
}
```

Use `sheet` and a 1-based `header` for workbooks. Column types are `str`, `int`, `number` and `bool`. Optional rules include `min`, `max`, `unique` and `choices`. Use `links: {"file":"links.csv","columns":["requirement","asset","entry"]}` for a link table read directly from a declared schedule. Every ID in each layer needs a link, and all links must point to existing IDs.

## Build and verify

Use one standalone root job. Replace the example paths, data and source references with those of the project.

```json
{
  "action": "plan",
  "jobs": [{
    "op": "document", "action": "build", "archive": "/app/output/submission.zip",
    "files": [
      {"path":"memo.pdf","data":{
        "title":"Pump duty check","reference":"M-202","revision":"Rev 2",
        "sections":[{"heading":"Operating point","text":"Pressure [spec.pdf | p.2 | 4.1 | 220 kPa]","rows":[{"Tag":"P-01","Flow (L/s)":12}]}],
        "calculations":"p=220000 #Pa\nQ=0.012 #m**3/s\nP=p*Q #W"
      }},
      {"path":"schedule.csv","data":[{"tag":"P-01","kPa":220}]},
      {"path":"register.json","data":[{"row":"C1","path":"spec.pdf","page":2,"section":"4.1","limit":"220 kPa"}]}
    ]
  }]
}
```

Without `archive`, use full permitted output paths. For a DOCX form add `"template":"forms/review.docx"` to the file item and pass its fields in `data`. Templates accept simple fields, conditions and single-level loops over records. Missing variables stop the build. Use `docs.build(path, data, template=...)` for local Python builds, or `docs.validate(dataframe, schema)`, `docs.trace(requirements, schedule, register, links)` and `docs.audit(files, contract, index)` independently. The file map points from submitted names to local paths.

ReportLab PDFs support landscape mode, repeating table headers, page numbers, revisions and calculation tables. DOCX contains editable equations. LaTeX output is source. Calculation input accepts one arithmetic assignment per line and unit comments. Convert to coherent units first. Pint checks dimensions and docal renders the substitutions for Word and LaTeX. Keep loops, imports, simulations and arbitrary Python in the isolated kernel.

The build limit is 32 MiB across up to 32 files. ZIP readback checks up to 256 members and 128 MiB uncompressed. The release check reopens the manifest bytes and checks their SHA-256, recognized citations, unresolved template fields and declared contracts. Independent delivery review still needs to check engineering applicability and calculations.

## Retrieve results and manage investigations

Use an exact job ID, a unique prefix of at least 12 hex characters, or a unique `tool:save_as` for recall within the current frame. Ambiguity is rejected before execution. Generic investigation children receive a budget based on the remaining calls. An exhausted investigation returns incomplete with no evidence. Named work and formal delivery review keep their own limits.

