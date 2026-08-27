---
schema_version: 1
open_count: 5
waived_count: 0
fixed_count: 0
total_count: 5
last_updated: 2026-08-27T16:12:13.620Z
---

# Broken Windows Ledger

> Cross-phase defect register. With `workflow.windows_enforce` enabled, `/gsd-ship` blocks while `open_count > 0`.
> Waive with `gsd-tools windows waive <id> "<reason>"` (reason required).
> Mark fixed with `gsd-tools windows fixed <id>`.

| id | phase | kind | file | line | description | status | reason | recorded_at | resolved_at |
|----|-------|------|------|------|-------------|--------|--------|-------------|-------------|
| 1 | 01 | stub | notify/telegram.py |  | Approval scaffolding (request_approval/poll_updates/answer_callback_query/from_operator) is unconsumed until Phase 7 | open |  | 2026-08-24T19:47:43.869Z |  |
| 2 | 01 | stub | ops/backup.py |  | Backups are written but never restore-tested; manifest records restore_verified: false. Phase 7 owns restore-and-verify. | open |  | 2026-08-24T19:47:44.255Z |  |
| 3 | 02 | stub | ops/submit.py |  | production_defaults() raises ProductionWiringIncomplete instead of returning the real (adapter_for, upload) pair -- intentional per plan 02-01; plan 02-08 wires both, plan 02-04 supplies the adapter | open |  | 2026-08-27T16:12:12.720Z |  |
| 4 | 02 | stub | connectors/fakes/fake_zernio.py |  | PLACEHOLDER response/error envelopes and error_status=None -- Zernio's envelopes were not in the docs fetched 2026-08-27 (RESEARCH Open Question 7); plan 02-03 grounds the full contract | open |  | 2026-08-27T16:12:13.191Z |  |
| 5 | 02 | todo | tests/test_invariants_guard.py |  | reset_gated_tools() in a finally block drops Phase 2's publish_content_item registration for the rest of the pytest session; in-process gate assertions elsewhere would be quietly false rather than red | open |  | 2026-08-27T16:12:13.620Z |  |

````json
[
  {
    "id": 1,
    "kind": "stub",
    "phase": "01",
    "file": "notify/telegram.py",
    "line": null,
    "description": "Approval scaffolding (request_approval/poll_updates/answer_callback_query/from_operator) is unconsumed until Phase 7",
    "status": "open",
    "reason": "",
    "recorded_at": "2026-08-24T19:47:43.869Z",
    "resolved_at": null
  },
  {
    "id": 2,
    "kind": "stub",
    "phase": "01",
    "file": "ops/backup.py",
    "line": null,
    "description": "Backups are written but never restore-tested; manifest records restore_verified: false. Phase 7 owns restore-and-verify.",
    "status": "open",
    "reason": "",
    "recorded_at": "2026-08-24T19:47:44.255Z",
    "resolved_at": null
  },
  {
    "id": 3,
    "kind": "stub",
    "phase": "02",
    "file": "ops/submit.py",
    "line": null,
    "description": "production_defaults() raises ProductionWiringIncomplete instead of returning the real (adapter_for, upload) pair -- intentional per plan 02-01; plan 02-08 wires both, plan 02-04 supplies the adapter",
    "status": "open",
    "reason": "",
    "recorded_at": "2026-08-27T16:12:12.720Z",
    "resolved_at": null
  },
  {
    "id": 4,
    "kind": "stub",
    "phase": "02",
    "file": "connectors/fakes/fake_zernio.py",
    "line": null,
    "description": "PLACEHOLDER response/error envelopes and error_status=None -- Zernio's envelopes were not in the docs fetched 2026-08-27 (RESEARCH Open Question 7); plan 02-03 grounds the full contract",
    "status": "open",
    "reason": "",
    "recorded_at": "2026-08-27T16:12:13.191Z",
    "resolved_at": null
  },
  {
    "id": 5,
    "kind": "todo",
    "phase": "02",
    "file": "tests/test_invariants_guard.py",
    "line": null,
    "description": "reset_gated_tools() in a finally block drops Phase 2's publish_content_item registration for the rest of the pytest session; in-process gate assertions elsewhere would be quietly false rather than red",
    "status": "open",
    "reason": "",
    "recorded_at": "2026-08-27T16:12:13.620Z",
    "resolved_at": null
  }
]
````
