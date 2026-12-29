# Delegation Advisor 3.2.0

A session-local planning aid for Hermes Agent 1.1.0 or later. It identifies overlapping writes, missing inputs and observed owners before you send work. It does not dispatch, authorize or prevent anything. No skill or companion plugin is required.

## Installation

Review the source at a trusted revision. Place the repository contents directly in `$HERMES_HOME/plugins/delegation_advisor/` for the intended profile. Enable with `hermes -p NAME plugins enable delegation_advisor`, check `hermes -p NAME plugins list`, then open a fresh session. The profile must allow the relevant tools. To roll back, finish outstanding work, disable with `hermes -p NAME plugins disable delegation_advisor`, move the directory outside `plugins`, restore the previous directory if needed and re-enable.

## Example

Save these items with `todo_list` in the same session. Wait for the result before asking `check_delegation` with `{"ids":["A","B","C"],"explain":true}`.

```json
{"todos":[{"id":"A","content":"DELEGATE w=mod.py\nImplement","status":"pending"},{"id":"B","content":"DELEGATE w=mod.py\nUpdate","status":"pending"},{"id":"C","content":"DELEGATE a=A\nTest","status":"pending"}]}
```

At revision 1, only `DELEGATE 1 A` is ready. B conflicts (`LOCK`) and C depends on A (`INPUT`). Issues use zero-based indices. Write keys must match exactly, not by directory prefix. Use comma-separated IDs after `a=` and keys after `w=`; omit empty fields. A read-only task without prerequisites may use just `DELEGATE`. Copy a fresh ready line to the beginning of the delegated goal and put the brief below it. Recheck after edits. Resolve `UNKNOWN` using the recovery hints; refresh the plan on `NO_PLAN`. A completed child needs verification, not automatic acceptance. Inspect `{"ids":[]}` before reassigning.

For finite Bash processes only, supply `process_slots`. Use the returned marker as the first command line with `background=true, notify=true`. Use `process_manage` poll or wait with the **full** session ID. Only an observed matching exit can lead to verification; inspect the result, then update the same todo with unchanged locks and inputs in a newer revision. Cancel failed attempts explicitly; cancellation never satisfies an input. If events are missing, reconcile manually before reuse.

Use `analyze_plan` with `{"before":"independent"}` to compare a team against direct work, or `{"retest":{"defect":"db","old":"v1","new":"v2","negative":"bad","positive":"good","author":"a","reviewer":"b","prior":"r1","report":"r2"}}` to plan independent verification. Check identities, versions and results yourself. Both tools are advisory.

## Privacy and limits

The public SDK build adds a `delegation.advice` prompt section and observes tool starts/results and child lifecycle events. It processes todo metadata, goal headers, background markers, process and child IDs, and status in memory. There is no file or database access by the plugin, no network, telemetry, credentials, subprocess launch or permission change. Hermes and the model provider may retain tool inputs and outputs. Keep sensitive data out of plans and identifiers.

This edition exposes the guard and the two analysis options above, not legacy modes, cascade forecasts, cross-session calibration, result rewriting or private process/configuration APIs. Supply `max_ready` from known free slots; the plugin cannot discover remaining capacity. Only observed events in this process count. Plan freshness is ten minutes; cache eviction, missing events or a reload can lose context. A fresh plan is not proof that prior work stopped. Verify actual ownership externally. This is not a distributed lock.

## Verification

With the Hermes SDK available, run `python -B -m unittest discover -s tests -v` in the repository root. Run `hermes plugins manifest . --check` and `hermes plugins validate . --require-sdk` before use.

## License

[MIT](LICENSE) © 2026 vonSpok.
