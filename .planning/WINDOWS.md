---
schema_version: 1
open_count: 2
waived_count: 0
fixed_count: 0
total_count: 2
last_updated: 2026-08-24T19:47:44.255Z
---

# Broken Windows Ledger

> Cross-phase defect register. With `workflow.windows_enforce` enabled, `/gsd-ship` blocks while `open_count > 0`.
> Waive with `gsd-tools windows waive <id> "<reason>"` (reason required).
> Mark fixed with `gsd-tools windows fixed <id>`.

| id | phase | kind | file | line | description | status | reason | recorded_at | resolved_at |
|----|-------|------|------|------|-------------|--------|--------|-------------|-------------|
| 1 | 01 | stub | notify/telegram.py |  | Approval scaffolding (request_approval/poll_updates/answer_callback_query/from_operator) is unconsumed until Phase 7 | open |  | 2026-08-24T19:47:43.869Z |  |
| 2 | 01 | stub | ops/backup.py |  | Backups are written but never restore-tested; manifest records restore_verified: false. Phase 7 owns restore-and-verify. | open |  | 2026-08-24T19:47:44.255Z |  |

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
  }
]
````
