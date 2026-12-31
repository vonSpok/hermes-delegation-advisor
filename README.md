# Delegation Advisor 3.5.0

Copy each ready header **alone on the first line** of the goal. Start the brief on the next line. Appending prose (including a dash and the brief) invalidates the header. In `check_delegation` with `ids: []`, recent warnings can include `HEADER` alongside `UNKNOWN` for a malformed first line starting with `DELEGATE ` or `L4 `. This diagnostic stores no goal text and does not repair the request, reserve its resources or prove the worker did not start. Reconcile actual ownership before retrying. The warning history is bounded to 32 entries.

The shorter discovery text prioritizes sequential model turns through acceptance, not the number of tools. Parallel calls can share one turn. No extra analysis call is required; all admission, ownership and QA checks are unchanged.

A session-local planning aid for Hermes Agent. It adds ready goal headers, ownership and input conflicts, and an execution suggestion to the same successful `todo_list` response. It is advisory: it does not dispatch, authorize, reserve or block work. No companion plugin or skill is required.

## Installation

Use Hermes Agent 1.1.0 or later with the public SDK's `tool.transform_result` hook delivered for inline `todo_list` calls. Review the source at a trusted revision, place the repository contents in `$HERMES_HOME/plugins/delegation_advisor/`, and run `hermes -p NAME plugins enable delegation_advisor`. Check with `hermes -p NAME plugins list`, then open a fresh session. The profile must allow the relevant tools. To roll back, finish outstanding work, disable with `hermes -p NAME plugins disable delegation_advisor`, and move the directory outside `plugins` before restoring a prior version.

## Choose a strategy before splitting

- **Direct** for quick or tightly coupled work.
- **Batch** equivalent mechanical tool calls instead of briefing separate workers.
- **Team** for independent work with clear ownership and acceptance checks.
- **Waves** when dependencies or shared resources require an order. Reassess after each relevant change.

Compare time to an accepted result, including briefing, coordination, integration and QA. Preserve required independent QA and permissions. The plugin teaches this rule in its session prompt; calling `analyze_plan` is optional. The result's `strategy` is a structural hint, not an estimate of capacity, duration or benefit. Multiple compatible items explicitly marked `type=mechanical` suggest `batch`; otherwise multiple compatible items suggest `team`. Blocked or deferred items suggest `waves`, while no or one compatible candidate normally suggests `direct`.

## Example

Save the following with `todo_list`:

```json
{"todos":[{"id":"A","content":"DELEGATE w=mod.py\nImplement","status":"pending"},{"id":"B","content":"DELEGATE w=mod.py\nUpdate","status":"pending"},{"id":"C","content":"DELEGATE a=A\nTest","status":"pending"}]}
```

At revision `1`, the same response includes this top-level `delegation_advice` object alongside the unchanged `todos`, `revision` and `summary`:

```json
{
  "ready": ["DELEGATE 1 A"],
  "issues": [{"id":"B","code":"LOCK"}, {"id":"C","code":"INPUT"}],
  "deferred": 0,
  "strategy": {"choice":"waves", "reason":"Resolve blocked work, then reassess only the next wave."},
  "locks": [{"id":"B","owner":"A","source":"batch"}]
}
```

`LOCK` identifies an overlapping resource; `source: batch` names an earlier recommendation in this response, not a running owner. `INPUT` means a prerequisite is not satisfied. `UNKNOWN` calls for correcting the plan or reconciling ownership. Ready lines are evaluated for up to 64 pending marked items in todo order; `deferred` counts items beyond that window. A read of a current marked plan can also return advice. Unmarked or failed responses are unchanged. The plugin omits advice if it cannot match the result to the current observed snapshot.

Put the `DELEGATE` marker on line one. Use comma-separated exact resource keys after `w=` (not directory prefixes) and prerequisite todo IDs after `a=`. Omit unused fields; a read-only task without prerequisites may use just `DELEGATE`. Before dispatch, copy only current ready headers into goal line one, put the brief below, and stay within known free slots. A todo edit, owner change, or dispatch can make a previous wave stale. Observe completed work and verify the result before marking its todo complete.

## Manual checks

Use `check_delegation` when automatic advice is absent or stale, when you need to select specific IDs, or for diagnostics and explicit retries. For example, `{"ids":["A","B","C"],"explain":true}` returns the manual format with zero-based issue indices. Use `{"ids":[]}` for owner/reconciliation information before reassigning. Resolve recovery hints on `UNKNOWN` and refresh the plan on `NO_PLAN`. An automatic preview never acknowledges a failed attempt for retry; inspect the failure and request a manual check before retrying. A successful child result still needs verification (`VERIFY`).

For finite Bash processes only, supply `process_slots`. Use the returned marker as command line one with `background=true, notify=true`. Use `process_manage` poll or wait with the **full** session ID. Only an observed matching exit can lead to verification. Inspect the result, then update the same todo in a newer revision without changing its locks or inputs. Cancel failed background attempts explicitly; cancellation never satisfies a prerequisite. Reconcile missing events before reuse.

`analyze_plan` remains available for optional work-shape comparisons and independent retest planning. For example, `{"retest":{"defect":"db","old":"v1","new":"v2","negative":"bad","positive":"good","author":"a","reviewer":"b","prior":"r1","report":"r2"}}` produces a checklist, not clearance.

## Privacy and limits

The plugin declares one static `delegation.advice` prompt section and observes tool starts, completions and child lifecycle events. The SDK transform enriches only the current tool response, after the `tool.finished` observation; the native todo store, earlier messages, permissions and core code are untouched. Todo metadata, goal headers, process and child IDs, and status are processed in memory. The plugin does not read files or databases, send network requests or telemetry, access credentials, or launch processes. Hermes and the model provider may retain tool inputs and outputs. Keep sensitive data out of plans and identifiers.

This is not a distributed lock. Only observed events within a registration count; snapshots expire after ten minutes and size limits, eviction, missing events or reloads can make advice unavailable. A fresh plan does not prove an old worker stopped. Other result transforms may take precedence on hosts that apply only the first replacement. The fallback is the manual check, not a core modification.

## Verification

With the Hermes SDK available, run `python -B -m unittest discover -s tests -v` in this repository. Generate or verify declarations with `hermes plugins manifest .` and `hermes plugins manifest . --check`, then run `hermes plugins validate . --require-sdk` (no dependency installation is needed).

## License

[MIT](LICENSE) © 2026 vonSpok.