# RPLM v1 | Recursive execution and subagents

[Architecture](RPLM-Architecture.md) · [Memory and context](RPLM-Memory.md) · Proposed design

One pinned, vision-capable model handles every reasoning role. Ordinary software controls the queue, budgets, permissions, tools and commits. This design describes a first build. It makes no benchmark claims.

## 1. What should recurse?

Start with the question “What must be established before we can deliver this?” A **job** is a question with a checkable answer, a subject, scope, evidence dependencies and a stopping condition. A **subagent** is an isolated call or bounded sequence of calls to the same model for one such question. A job can finish without a model call.

A workflow is assembled from the requested outputs and discovered constraints. For each output, work backward to its required inputs. In parallel, scan forward from project evidence for exceptions and new obligations. Reconcile the two before accepting the output. A recurring checklist of domain names cannot anticipate a newly discovered operating mode.

| Relationship | Meaning | When the parent can proceed |
|---|---|---|
| All required | The schedule needs identity, input power, eligibility and readback | Every mandatory dependency has a current passing result |
| Alternatives | Several designs or solution methods are available | Use a verified feasible candidate for feasibility. Keep the bound or search status for optimization |
| Discovery | A newer instruction or a missing reference can change the required checks | The search scope is recorded and governing ambiguities are resolved or identified as blocking |
| Coupling | Two variables depend on each other physically | A joint solver returns a valid result for the operating regime and independent checks pass |

Use the same structure to determine the applicable voltage limit, to resolve a dimension across views, or to repair a parser that misreads an Excel header. Each domain supplies its own types, calculators, admissibility tests and verification rules.

## 2. Who chooses the next action?

The model proposes an answer, a missing input, a tool request or a smaller question. The coordinator validates that proposal against the available capabilities and current state. Only the coordinator can dispatch work or spend a reservation. A free-form suggestion to “get another opinion” is insufficient.

| Action | Decision rule | Typical work |
|---|---|---|
| REUSE | An accepted result still matches the inputs, scope, method and required precision | Return a current calculation by ID |
| JOIN | A compatible producer is running and joining cannot create a wait cycle | Two consumers share one vendor curve extraction |
| RUN | A trusted operation covers the regime and all required inputs are typed and available | Query a source, run Python, perform a unit conversion, execute tests |
| ASK | Interpretation is needed and the current call can resolve it without an expensive detour | Interpret a header already in view |
| SPAWN | A bounded judgment needs distinct evidence or isolation, and splitting passes the cost and scope tests below | Resolve the authority of a disputed drawing note |
| SOLVE | A physical dependency is genuinely reciprocal and has a supported formulation | Solve a pump and network operating point together |
| HOLD | A necessary source, supported method, budget or permission is missing | Mark the affected claim UNKNOWN and continue independent work |

A missing input first creates a retrieval or discovery job. A wrong or unknown operating regime must be resolved before invoking a calculator. A repeated numerical failure warrants diagnosis of the model, inputs or method. It does not automatically warrant another agent.

### When a separate call earns its cost

Require all of the following before SPAWN.

1. The child has a **specific unresolved question**, declared inputs, and an output the parent can validate. It narrows the unresolved scope or provides a distinct verification method.
2. No valid cache entry, compatible running job or supported deterministic tool already answers it.
3. The child can work from a bounded evidence packet. If it needs the whole parent context, prefer extending the current call or restructuring the problem.
4. Separate work is cheaper at comparable quality, necessary for context fit, or justified by an explicit review requirement. Count parent resumption, output, images, retries and merges. A fresh instance of the same model can share the same error. For important claims, change the evidence or verification method.
5. The full branch fits the remaining global caps, including protected delivery time and cost. If neither path fits, preserve the blocker.

**Illustrative cost decision.** Assume one cost unit per input token and four per output token. Ignore final response costs shared by both paths. Inline inspection adds 4,200 input tokens. A child needs 1,100 input tokens including tools, generates 220, and its parent reads those 220. That costs 2,200 units before any extra resumption overhead. At 2,000 extra input tokens the paths tie. At 2,500 the child costs 4,700 units. Prefer inline on a tie unless separation is required. These figures illustrate accounting, not provider pricing. In a real run use actual rate classes and a conservative upper bound for admission.

## 3. What moves between calls?

A child receives a small **job frame**. It never inherits the transcript automatically. A saved continuation tells the coordinator how to resume after each possible outcome.

```text
job          J42, parent J7, goal g3, evidence snapshot s42
question     Does issued E-11 note 4 limit electrical input for P-17 backup?
read set     register row 12, E-11 notes A and B, linked locator crops
scope        P-17, backup mode, project issue set
write set    proposed rule only, no direct schedule edits
return       applicability, comparator, exact quantity, source anchors or UNKNOWN
check        verify issue authority, quantity type and scope
budget       bounded calls, input, output, image, time and attempt allowance
continuation pass -> recheck eligibility, conflict -> inspect authority, unknown -> hold
```

The child reads scoped, immutable evidence. It returns a proposed patch, source locations, query dependencies, uncertainty and usage. Keep native files, complete logs and arrays in local storage. Actual text or pixels must be supplied when interpretation depends on them. Workers can request adjacent context with a reason, such as tracing a leader, rather than receiving a whole drawing set.

On commit the coordinator checks the current goal, input versions, query membership, write scope and acceptance test. A new amendment can make an old child's proposal stale even if the files it read are unchanged. Store previously rejected attempts and reasons. A successful child result can wake a Python action directly, with no call to the parent model. Close waiting frames and release their execution slots while children run.

## 4. One scheduler, two kinds of graph

**Physical graph.** Cycles can express valid equations. Identify the coupled quantities, boundary conditions and units. Collapse the group into a solve job. Check residuals, physical branch and applicability. If a formulation is missing, request a targeted modelling decision or hold the affected output.

**Wait graph.** A directed edge A → B means A is waiting for B. This graph must remain acyclic. Before adding it, test whether B already reaches A. Perform the test and edge insertion in a single atomic coordinator operation. Checking the parent chain alone misses cycles between siblings.

- **Safe sharing.** A and B both request C. Create one producer and two waiters. Deliver its immutable result to both. A cancellation by A cannot cancel C while B still requires it.
- **Deadlock.** A waits for B and B asks to wait for A. Reject the second edge. Replan the disputed dependency, route a real coupling to a joint solver, or propagate a specific blocked result. Release affected waiters. A scheduler cycle is no proof of engineering infeasibility.
- **Independent verification.** An independent recomputation cannot join the computation it is supposed to challenge. It may reuse the original evidence, with a distinct method or a fresh extraction.

Build the work identity from normalized operation, subject, scenario, evidence and scoped query versions, assumptions, method, tool or code version, required precision, review policy and access boundary. The requesting parent and wording are usually irrelevant. Before work begins, coalesce only when compatibility can be established. For a completed job, validate actual dependencies at reuse time.

## 5. Scheduling, coding and stopping

The first version can run one model call at a time. A paused parent is a database row, so recursion does not require one live process per depth. Deterministic tools can be scheduled independently when resource limits permit. A queue with persisted state is easier to recover than a live chain of calls.

```text
READY → RUNNING → PROPOSED → CHECKING → ACCEPTED or REJECTED
           ↓                      ↓
        WAITING → READY        STALE → re-evaluate affected scope
           ↓
         BLOCKED → READY only when prerequisites change
```

1. Wake jobs when a dependency changes. Mark superseded outputs stale. Prioritize work that blocks release, resolves shared uncertainty or lies on the deadline's critical path. Let independent jobs progress. Reserve the finish budget before optional optimization.
2. Select a valid action from the decision table. Atomically record its identity, dependencies, lease and cost reservation before dispatch. Use one global ledger for all descendants. A child allocation comes from its parent's available envelope. Never count the same reservation twice.
3. On return, reconcile actual usage even for failed or stale work. Validate the result and write scope. Save a small receipt and the continuation before releasing the worker. Read back uncertain side effects before retrying after a timeout.
4. Stop a branch on a valid answer, an explicit blocker or exhausted limits. Always notify its waiters. Reopen only on new evidence, a changed requirement or a genuinely different justified method.

**Coding path.** A missing capability can open a scoped repair job. For example, if a parser ignores a unit in a merged cell header, first preserve the failing sample and expected unit. Supply the same model with that fixture, the parser slice and the permitted files. It proposes a minimal patch. Python runs the regression and existing compatibility tests in isolation. If the patch is accepted, update the code version and invalidate derived facts consumed from that parser. A code repair never gets to change a requirement or disable its verifier.

**Loop guards.** A request fingerprint catches exact repetition. A second, coarser record groups failures by governing rule, candidate and scenario so paraphrasing a request cannot buy unlimited retries. Track the failed predicate, remaining unknowns, covered cases and feasible incumbent. A repeat needs a distinguishing observation, new input or different method. A transient tool failure may receive a bounded retry. Hard limits on cumulative calls, depth, fan-out, time and cost provide a final stop even when every attempted action looks new. Reserve a separate numerical iteration limit and convergence test inside coupled solvers.

## 6. Worked trace for P-17

Assume two eligible motor types, A cheaper than B, fixed shaft duty and a single disputed backup electrical input limit. Treat these figures as a synthetic example.

| Step | Who acts | What moves |
|---|---|---|
| 1 | Model and coordinator | Decompose the schedule row into duty, efficiency, governing input limit, selection and readback |
| 2 | Local reader | Retrieve 8 kW shaft demand and the two efficiencies with duty-point evidence |
| 3 | Python | Compute 10 kW for A at 80% and 80/9 kW for B at 90%. Retain unrounded values |
| 4 | Coordinator | Two jobs need the same scoped note interpretation. One becomes the producer. The other joins |
| 5 | Same model, separate context if justified | Resolve Rev B by inspecting the issued register and relevant crop. Return an anchored 9.5 kW cap or UNKNOWN |
| 6 | Deterministic checker | Recheck eligibility. If the cap is confirmed, A fails and B passes this criterion. Otherwise hold the disputed selection |
| 7 | Writer and fresh reader | Export the accepted row, reopen it, compare ID and value, reject a stale A |

If a machine-readable signed issue table unambiguously supplies the cap, skip step 5's model call. If a revised motor changes shaft duty, step 3's result is no longer reusable. In neither case should the scheduler replay every branch.

## 7. First build and acceptance gate

**Planning decision.** Start a local vertical slice with one coordinator, one pinned model interface, a recorded-response test double, SQLite, an artifact directory, a small set of Python tools and a synthetic workbook, register and drawing. Defer full CAD coverage, multi-provider routing, production concurrency and benchmark claims.

Build in dependency order.

1. Define job, dependency, proposal, receipt and cost records. Support deterministic replay without a live model.
2. Implement the ready queue, scoped reads, state transitions, deduplication, wait graph, cancellation and admission control.
3. Connect one model interface and typed Python actions. Allow the model to propose jobs. Validate them before execution. Add a bounded coding path with a failing parser fixture.
4. Connect spreadsheet and drawing evidence to the P-17 test. Complete the round trip through the actual written workbook.
5. Run the acceptance cases below with recorded responses, then exercise the same cases with the selected live model. Measure accuracy, total billed cost, latency, redundant calls and false approvals against a single-context baseline.

| Acceptance case | Required outcome |
|---|---|
| Clear native evidence | No interpretation child spawned for an unambiguous lookup or arithmetic |
| Shared need and different scope | One producer for two compatible consumers. Distinct normal and backup jobs |
| Concurrent mutual waits | One edge rejected under actual concurrency. Neither waiter is stranded |
| Coupled physical equations | One joint solve with independent residual checks, or an explicit unsupported-model result |
| Amendment arrives during a call | Recheck query membership, reject stale result and invalidate affected descendants |
| Context and kernel cleared after a write | Reconcile the existing file and charges before continuing. No duplicate operation |
| Ambiguous controlling source | UNKNOWN blocks the dependent claim. Independent work survives |
| Repeated paraphrases or expensive children | Finite branch termination and protected verification budget |
| Faulty parser and stale export | Targeted regression repair, invalidated results and independent readback catch the old value |

Before the first paid run choose the precise model version, cost and time caps, and allowed execution environment. These settings can be injected during local development. A working vertical slice is the point to expand into a second domain and measure generalization.

**Design check scope.** A small synthetic graph exercise compared the proposed reachability test against a topological sort for all 720 orders of six possible directed edges between three distinct jobs. All 4,320 serialized edge decisions agreed. Eleven further illustrative checks covered identity, cycle examples, cost and reserves. This exercise did not run a live scheduler, concurrent workers, an engineering solver or a benchmark.
