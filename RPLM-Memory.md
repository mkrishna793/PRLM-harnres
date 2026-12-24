# RPLM v1 | How a decision survives an empty chat

[Full architecture](RPLM-Architecture.md) · Design note · One model, multiple isolated calls

Imagine closing every chat and killing the Python kernel halfway through calculating a pump schedule. The next call should still know which pump, which duty, which limits, which rows need updating, what already ran and what work remains. It should need only the evidence for its next decision.

## 1. What we can promise

Treat **preservation**, **discovery** and **use** as separate engineering problems.

| Problem | Proposed contract | Failure that must remain visible |
|---|---|---|
| Preservation | Every accepted fact, assumption, decision, calculation and edit points to durable evidence in a committed snapshot | Uncommitted observations, expired storage or unavailable originals |
| Discovery | Every accessible file gets an inventory entry. References, unreadable regions and unresolved contradictions stay on a work list | A legible note can still be misunderstood or never identified as relevant |
| Use | Every current, applicable hard rule gets a check for each affected candidate and output | A verifier can check an incorrectly translated rule |

The recoverable unit is a committed decision and its supporting records. Conversation summaries can be discarded. No prompt or memory system can guarantee that all real-world constraints were discovered. If an applicable rule cannot be resolved, mark it UNKNOWN and block only the dependent release.

## 2. A small local store with four responsibilities

Keep source bytes and large results in immutable files named by content digest. Keep relationships, task state and event history in a local transactional catalog. The following are logical records. One SQLite database plus a blob directory is enough for a first design.

| Record group | Contents | Example |
|---|---|---|
| Originals and regions | File hash, original paths, page or cell address, coordinate transform, extraction version, access scope | E-11 Rev B, note 4, source rectangle and neighboring leader |
| Facts and requirements | Subject, property, value, original unit, physical meaning, mode, validity, authority, uncertainty, source, exceptions | Limit applies to electrical input for P-17 during backup only |
| Jobs and events | Parent ID, pending children, continuation, versions read, queries issued, budget reservations, tests and operation receipts | Await evidence on the controlling note, then resume selection |
| Results and dependencies | Inputs, transformations, code and environment versions, outputs, checks and downstream consumers | Motor B determines schedule cells D8 and E8 |

Retain equal-looking claims from distinct sources. A duplicate file may still have a different issue path. Preserve the original authority record when a rule is replaced, and add an explicit replacement with its effective scope. A fact can be accepted for one operating scenario and irrelevant to another.

### Three indexes answer different questions

- Exact identifiers and full text locate equipment tags, revision numbers, clauses, quoted phrases and aliases.
- Structural and spatial indexes connect workbook cells to headers, symbols to leaders, viewports to sections and CAD instances to their placement chains.
- Dependency and applicability indexes answer which rules govern a decision and which results expire when a source or rule changes.

An optional semantic index can help find paraphrases. It never determines the complete set of governing rules or overrides an exact revision record. A missing search match means “not found in this scope.” The search scope and any parse gaps are themselves saved evidence.

## 3. Building the smallest useful model call

A context builder is an ordinary program. Before spending model tokens, it asks whether the next action is a lookup, an existing computation, a validation or a genuine interpretation question. Only the last category normally needs a model.

1. Load the active job, goal version, required output and completion test. Check for an existing result valid for exactly these dependencies.
2. Select the mandatory evidence for the **decision the model is allowed to make**. Include original units, quantity kind, scenario, decisive exceptions, authoritative evidence, competing readings and unresolved blockers.
3. Leave unrelated files and machine-evaluated constraints in the store. Pass exact handles to services. If a rule would affect how the model formulates a solution, expose its meaning in the packet as well.
4. Retrieve optional material by its ability to distinguish the remaining choices. Prefer a header and the relevant row over a whole sheet. Prefer a crop plus its locator over a page, unless the wider view determines the answer.
5. Count the actual serialized input, including instructions, tool schemas, images and the response allowance. If necessary, split the decision or run a deterministic batch. Never discard required evidence to make a call fit.
6. Validate the reply against the requested schema. Record its evidence and uncertainties. Reject invented IDs or out-of-scope edits. Commit, then discard the working prompt.

**Illustrative handoff when only a revision is disputed**

```text
Job            Resolve the governing P-17 backup limit
Snapshot       s42, goal g3, parent selection-7
Evidence       issue register row 12, E-11 A and B note 4, linked crops
Conflict       A says 10.5 kW input. B scan may say 9.5 kW.
Question       Is B issued for this mode and what exactly does it limit?
Allowed tools  inspect region, follow reference
Return         rule ID, scope, value with unit, anchors, uncertainty or UNKNOWN
```

The evidence handles in this example must resolve to the actual excerpts or pixels when interpretation requires them. A cryptic identifier by itself does not tell the model what the note says. In this job the model never needs the entire motor catalogue, the optimizer's source code or the parent transcript.

## 4. Recursion without growing conversations

A **frame** is a saved job with enough information to continue later. Its **continuation** records the next permitted action after each possible child result. The scheduler owns the stack. All model calls use the same pinned model and fresh case-specific context.

```text
Issue verified schedule
  ├─ Resolve governing backup rule
  │    ├─ Find applicable issues and amendments          index
  │    └─ Interpret unclear note against issue register  model if needed
  ├─ Compute per-candidate electrical input              Python
  ├─ Apply current limits and rank eligible candidates   checker
  └─ Write and reread schedule                            file adapter
```

A child returns a typed result, evidence references, uncertainty, input versions and actual cost. Its parent receives the result only if a later model call needs it. An ordinary success can resume a program directly. For a conflict, the program requests the smallest observation that distinguishes the competing interpretations. For an unresolved limit, it pauses dependent issuance while independent calculations continue.

**Deep reasoning can have shallow prompts.** A chain of twelve saved jobs might require only two model calls. Reuse compatible child results across parents. Bound depth, total descendant cost, active jobs and retries. Compare normalized goal, scenario, source set, tool version and method to detect repeated questions. Reopen only when something material has changed.

A physical cycle is different from recursion. When the motor changes pump speed and the new operating point changes required motor power, the component interface no longer has a fixed boundary. Group the coupled equations into one solver job. Return the converged operating point and residuals, or a specific convergence failure.

## 5. Compaction and restart

**Before dispatch.** Commit the job ID, parent, goal revision, snapshot, exact input dependencies, search membership, permitted outputs, remaining work and reserved resources. For actions with side effects, persist a unique operation ID and expected result before execution.

**After a result.** Persist the bytes first. Check evidence references and active versions. In one transaction record the outcome, new obligations, artifact digests, budget consumption and next action. Revalidate the snapshot before publication. Only then retire the context. Expensive logs remain queryable by range or error signature.

**On restart.** Load the last valid checkpoint and replay committed events after it. Compare the current source manifest and indexes with recorded dependencies. Reconcile any uncertain writes and charges first. Cancel outdated work. Rebuild the next small packet from current records. Recreate calculations from recipes where needed. A saved model output can be replayed as a record. A fresh model answer may differ.

**If a context disappears unexpectedly.** Restart from the last committed boundary. Any uncommitted interpretation must be repeated from its evidence. Do not invent what the prior call might have concluded. A lost disk requires an independent authorized backup. The conversation is never that backup.

### The amendment that did not exist yesterday

A worker reads A. Its dependency list must include both the digest of A and the query “all issued amendments affecting P-17 backup input.” On the next manifest or extraction update, rerun that query when its scope may have changed. An inserted B can invalidate the worker's selection even when the original file A never changed. Unresolved candidate amendments also block a final answer. If applicability cannot be narrowed safely, conservatively invalidate the wider branch.

In the synthetic example, 8 kW of shaft demand is fixed. At efficiencies of 0.80 and 0.90, electrical input is 10.00 kW for A and about 8.89 kW for B. Assume A is cheaper and that the only disputed criterion is the maximum input.

| Event | Reuse | Reopen |
|---|---|---|
| Chat is cleared, no evidence changed | All committed results | Any unfinished operation |
| The governing cap changes from 10.5 to 9.5 kW | Both input calculations | Eligibility, selection, dependent rows and checks |
| The new cap is unreadable | Both input calculations | Governing limit, selection and release remain UNKNOWN |
| The duty point changes | Source documents and unchanged model definitions | Applicable efficiency, demand, electrical input and all dependents |
| A new export still contains motor A after B was selected | Valid selection of B | Export mapping, write and independent readback |

## 6. Coding with the same memory system

Default to a typed operation such as “write the selected candidate and its calculated input into the schedule template.” The adapter owns file handling, unit formatting, template preservation and readback. Let the model propose code only where the operation is missing or a regression needs repair.

For a coding job retrieve the failing test, exact error, relevant signatures, affected implementation slice, callers and invariants. Expand to the full function or file when those slices omit necessary behavior. Store the full log offline. Return a compact diagnostic and a handle to inspect more. A truncated log never establishes a passing test.

**Edit lifecycle**

1. Save a failing fixture, the target path, `before_hash`, intended change and permitted files.
2. Apply a minimal patch in an isolated copy. Record the patch, runtime, dependencies, proposed `after_hash`, test results and impacted calculations. Rerun accepted code in a clean kernel.
3. Check the read versions and current target hash before publishing. Cancel a stale patch. A patch changing a numerical adapter also invalidates dependent results, even when all source documents are unchanged.
4. On a write timeout, inspect the actual target. A match with `after_hash` means the bytes are present. Revalidate their meaning and record the receipt. A match with `before_hash` allows an idempotent retry if the job is current. A third state requires reconciliation. A correct file hash alone never establishes current engineering validity.

For non-repeatable external operations, a local operation ID alone cannot ensure exactly-once execution. Use a destination-supported idempotency key or a trustworthy readback. Hold uncertain operations when neither exists.

## 7. The cost of another recursive call

Compare the **total additional cost of both paths**. A smaller prompt per worker can still cost more overall.

Suppose the next parent call already needs to happen. Sending a raw attachment adds 6,000 input tokens. Instead, an isolated child receives 800 tokens of evidence and 250 tokens of instructions and schemas. It generates 250 tokens that the parent then reads. The split path adds **1,300 input tokens and 250 output tokens**. If recursion also forces another 5,500-token parent setup, the split path rises to 6,800 input tokens plus the child's output. These are hypothetical counts, not measured savings.

Use current provider prices for uncached input, cached input, generated output and images. Count every retry, follow-up call and tool response. Compare strategies at comparable correctness. Prefer a direct deterministic lookup if it answers the question. Save a stable instruction prefix only where provider caching is available and beneficial. Keep required tools narrowly scoped.

The scheduler reserves a global finish budget for verification and delivery. Every descendant draws from the same ledger. Near the cap, stop optional design improvement before dropping a mandatory check. If a required check remains unresolved, issue only the appropriately qualified result.

## 8. What to demonstrate before expanding

Start with the synthetic pump fixture. Repeat with complete chat and kernel eviction after every committed action. Then inject an unreadable scan, a revised limit, a large tool log, a late worker response, a modified calculation function and an interrupted write. Compare with an uninterrupted reference run.

A successful design should preserve the same governing evidence, correct selection, effect receipts and readback outcome for equivalent inputs. A changed or unreadable controlling source must produce the corresponding changed decision or explicit uncertainty. Measure actual billed tokens, total cost, repeated work, false approvals, blocked valid outcomes and completion time. Compare one persistent transcript, a summary-only baseline and the proposed design on the same model and project fixtures.

This is a specification for future implementation. The worked arithmetic and state transitions can be exercised with synthetic records. They do not demonstrate real CAD interpretation, production crash recovery or benchmark performance.
