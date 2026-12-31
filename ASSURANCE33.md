# Smater 3.3 — Source review and recursive engineering operations

Use the same SDK inside a solver Python cell and in local development via `smater_rplm.sdk.install()`. No extra provider, training, or background agent is needed. Use an isolated campaign for new work. Language snapshots are version-pinned, so retain the previous runner for previous checkpoints.

## Find the missing inputs

```python
from smater import project, requirements as req, workflow as wf, rpl
p = project.discover(paths, goal, entities=["drive", "motor"],
                     interfaces=[("drive", "shaft_power", "motor")],
                     aliases={"head": ["lift"]})
ops = rpl.Program()  # use PROGRAM in a language=True cell to inherit operations
report = wf.understand(p, ops, ["input_power"], {"flow": "L/s"})
items = req.compile(p)
packet = req.focus(p, items, query="lift", limit=3)
ancestors = req.expand(items, [packet["groups"][0]["id"]]) if packet["groups"] else []
```

The graph works backwards from requested quantities. A missing input marked `can_derive` can be read from a source or obtained by resolving more dependencies. Choose the physical method explicitly when several apply. A runnable graph still needs source review. Use `project.search(p,query)` for text and `req.gaps(p,items,rows)` to sample unmatched values across sources. Review originals, including inactive documents and partial scans, separately. Lexical ranking, alias expansion and references help navigation and cannot establish applicability.

## Decide, test, deliver

Use `draft=req.resolve(p,items,context=case)`. For each ID pass a decision with state governing, supporting, excluded, conditional or unresolved, an exact quote and a rationale. Include subject and quantity for governing decisions. Use `context_revision=draft["revision"]` on conditional decisions. For external references, `links` maps the referenced clause number to a governing or supporting item ID. Call `v=req.resolve(p,items,decisions,context=case)` then `wf.next_action(v)`. Missing sources, unresolved rules and conflicts prevent release.

`wf.solve(v,ops,inputs,candidates,cases,objective)` applies every numeric bound, including both sides of a range. Supply independent checks for nonnumeric rules. Use distinct quantity keys for distinct assets. `wf.register(v,path)` writes and reads back a generic CSV or XLSX. For a prescribed project template use its existing writer, then read back the actual rows and map to document, clause, value, applies_to. `req.audit(v,rows,quantities=observed,outputs=links,dependencies=edges,checks=validators)` traces each declared output to quantity names, then to sources and rows. A custom validator receives (rule, observation) and must return True. These checks cover declared evidence and assume trustworthy observations and validators. They cannot prove unseen clauses are absent.

## Reuse only after testing

```python
branch = ops.child()
branch.compose("supply_draw", "dc_power", {"voltage":"V","current":"A"},
               [[{"voltage":12,"current":2},24],[{"voltage":5,"current":0},0]],
               scope="DC across a passive load")
ops.accept(branch.offer("supply_draw"))
ops.challenge("supply_draw", [[{"voltage":24,"current":1.25},30]],
              mutants=["voltage*current*0.5"])
```

In solver mode use `compute(method="rpl",action="decompose",goals=...,inputs=...)`, then a separate compose action, challenge, offer and parent acceptance. Definitions inside an isolated Python cell are local to that cell. Use persistent compute actions between turns. Validate changed dependencies with `changes=[...]` and rerun affected scenarios. Reuse the incumbent only after retesting feasibility. Keep independent review and external grading separate.


A child offer also follows named input ports produced by other local operations. If two local operations can supply the same quantity, select one via `branch.offer("target",methods={"quantity":"producer"})`. The receiver verifies the closure, units and examples. Parent-side method choices remain explicit whenever more than one producer is available.


For an explicit whole-document replacement, call `p=req.precedence(p, decisions)` with the full current list of dictionaries containing path, replacement, proof (authority path), quote, and reason. Confirm scope and source identity yourself. A verbatim quote alone cannot establish which document it supersedes. Recompile and review under the new revision. Use `req.compare(p, items, previous_rows, edited_rows)` before dropping rows. A change in overlapping numbers is a review lead, never permission to skip a source or an independent check.
