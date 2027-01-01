# When the totals agree and the design is wrong

[Smater RPLM on GitHub](https://github.com/mkrishna793/PRLM-harnres) · Commit `{{COMMIT_SHA}}`

An electrical takeoff counted every device type correctly. It also got the totals right on all 35 drawing sheets. Yet only **34 of 137 location cells** agreed with the checker. How can a system pass so many checks and still send an installer to the wrong place?

Imagine a drawing with two devices in one bay and seven in another. A schedule assigning four and five gets the same total. If a reviewer sums the columns, the mistake disappears. The reviewer needs a different operation. Join the design and the schedule on the identifiers that the installer will use.

That observation changed how we built Smater, a Python harness for engineering agents. We now ask a question before accepting a calculation. **What mistake could leave this number unchanged?**

## What we measured

This is a development study. We saved outputs, decisions and checks from multiple interactive campaigns. The experiments predate the final Gemini adapter. The model labels below come from the campaign records. The saved programs and results are evidence about those runs. We have no measured Gemini 4 Neon result for the release in this repository.

The study includes 12 sealed attempts by the Sol solver, four by Astra and one separately graded, unsealed electrical package. A seal means the harness accepted the local delivery. It makes no claim about its grade. The two solver campaigns overlap on four tasks, so these counts cannot be added to estimate dev-set coverage.

## Turn an interpretation into a program

![Architecture and review loop](architecture.png)

An engineering task may divide its instructions among a drawing, a dated approval, an equipment table and a specification. A model can remember the right number while losing the condition that made it applicable.

Smater starts by indexing inputs. A model can inspect rows, text and drawing annotations before committing to a calculation. In Recursive Language Building (RLB), a model can define a typed operation with inputs, an expression, units, examples and a deliberately wrong variant. A parent can reuse a checked operation in a larger program. A downstream step can refer to an upstream result or an extracted observation. The kernel retains the dependency graph so the model can reopen the relevant calculation without rereading the conversation.

A source reference and a data dependency answer different questions. A citation tells a reviewer where to look. A direct observation binds a particular file, row, field and declared unit. A replay rechecks the source digest and converted value. A model still has to establish that it chose the governing source. Replaying the wrong edition perfectly is still a failure.

In the current engineering route, the same selected model works on separate investigation and review frames. A reviewed plan and source bounds precede the main build. The solver registers a risk, changes an assumption or operation, and compares the alternatives against an independently specified check. A tie calls for more evidence. A changed program invalidates dependent work. The reviewer can challenge the source and read back the output. Because the reviewer shares the model, the two can still share a blind spot.

## What changed across models

We compared two high-effort solver configurations on the same first four tasks. Points are out of 100. Parentheses give recorded decisions.

| Task | Astra · V4.0 | Sol · V5.0 | Scoring method |
|---|---:|---:|---|
| 01 · Service routing | 0.00 (32) | 91.64 (68) | Programmatic |
| 02 · Fire-test memo | 37.02 (44) | 30.29 (39) | Local estimate |
| 03 · Offset routing | 0.00 (36) | 95.59 (30) | Programmatic |
| 04 · Review corrections | 25.65 (47) | 23.61 (45) | Local estimate with automated checks |

Both earlier routing submissions ran and avoided hard clashes. Both failed the connectivity gate. A route can fit inside a building yet miss its connection. Treating endpoints as explicit acceptance conditions is a stronger test than checking only whether two objects intersect. The two later routing results were much better, including one with six fewer decisions.

The writing tasks went in the opposite direction. On the fire-test memo, identifying when a temperature curve diverges is only half the job. An engineer must also explain which competing cause the pattern rules out. Arithmetic alone cannot supply that judgment.

The recorded Astra runs used Python and recursive review but logged no RLB executions on these four tasks. All four corresponding Sol workspaces contain Studio program events. Both the model and the harness changed. These comparisons show how the configurations behaved together. They cannot establish how much of the difference RLB caused. The next experiment would keep the model, task revision, budget and judge fixed while varying the requirement to construct a program.

## Where the work went

![Score versus recorded decisions](score-vs-decisions.png)

The identified Sol subagents used GPT-6.2 Sol at high effort. The comparison configuration used GPT-6.3 Astra at high effort. Within the 12 sealed Sol attempts, the median was **41 decisions** and the total was **608**. Those workspaces contained 15 program events and 66 active study entries. Entries count stored work, not independent proofs.

Five Sol packages scored by local programmatic graders averaged **69.85**. Six assessed against task rubrics averaged **49.64**. Task 13 was sealed but had no recorded grade. The rubric judgments came from a separate Codex review of saved outputs, sometimes combined with automated checks. We did not use a hosted competition judge. Different task mixes make the two averages unsuitable for measuring a grading-method effect.

Decisions are an observable cost proxy. They omit token prices and earlier attempts. For instance, the selected Task 12 attempt took 109 decisions. An earlier interrupted attempt took another 106. Plotting 109 makes the scored attempt comparable to other points, but **215** better describes the work across those two attempts.

## Three failures that changed the design

![Failure and evidence coverage for all 29 task IDs](coverage.png)

**An invisible allocation error.** Task 16 produced the opening example. Its local checker reported 21 of 23 checks and all 14 hard conditions passing. The final local scoring formula gave 93.18. The basis document also failed to reconcile the basket amount against the attribution rows. The next review step requested 47,175 budget units with 45,154 left. The harness stopped before sealing. We verified that the evaluated archive and the captured output have the same SHA-256. This diagnostic stays outside the scored chart. The client label was Antigravity, and the underlying model was unverified.

We added a reusable row comparator. It rejects duplicate and missing keys, checks unit labels and compares individual values within declared tolerances. We tested the same total-preserving swap on electrical branches, structural columns, catchments and ducts. It still needs an independent expected table. Deriving both sides from the same spreadsheet would defeat the check.

**A feasible-looking plan.** In Task 12, the local score was 40.99 despite seven active studies. The grader found a scaffold arrangement with 3,000 pounds of capacity against a 3,090-pound requirement. It also found a 17-inch opening against a 9.5-inch limit. Verification must cover each configuration used during construction. A test of the final state cannot certify every temporary one.

**Evidence without a binding.** In the unfinished Task 17 investigation the workspace contained extracted drawing and workbook observations, two program events and six active studies. We found no direct observation links in the recorded programs. The new research summary distinguishes directly linked inputs from cited or manually entered values. Missing direct links invite inspection. An upstream computed value may be entirely appropriate.

The failure chart also preserves incomplete work. Citation resolution blocked Task 5. An upload was rejected on Task 11. On Task 15 all five circuits forfeited register credit. These failures need different remedies. Retrying an upload cannot resolve the scope of a specification, and better arithmetic cannot register a missing clause.

## Reproducibility and limitations

The [evidence ledger](observations.csv) separates automated checks, estimates and the diagnostic. Its companion [coverage table](coverage.csv) accounts for all 29 task identifiers. Tasks outside these campaigns are marked explicitly. We report no 29-task mean.

The release selects Google Cloud Gemini 4 Neon at explicit XHIGH reasoning through the PLE gateway. Its engineering session uses RLB 3.2. Archived interactive outputs are kept separately from competition exports. The new checks have regression coverage, but we have yet to measure their effect in an autonomous Neon campaign.

The most valuable engineering question turned out to be small enough to ask at every level of the graph. If this answer were wrong, which independent observation would change?
