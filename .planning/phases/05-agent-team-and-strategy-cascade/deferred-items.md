# Deferred items — Phase 5

Out-of-scope discoveries. Logged rather than fixed, per the executor scope boundary: only issues
directly caused by the current task's changes are auto-fixed.

## `.planning/WINDOWS.md` entry 32 has an invalid `kind`

Found during 05-01, while appending this plan's stubs to the broken-windows ledger.

```
$ gsd-tools windows append --kind stub --phase 5 --file strategy/allocator.py ...
Error: Ledger entry 32 has invalid kind: "structural-gap"
```

`.planning/WINDOWS.md:439` carries `"kind": "structural-gap"`, which is not in the ledger's
vocabulary (`stub | todo | fixme | skipped-test | lint-warning | unmet-truth | unrun-verify |
deviation`). The validator reads the whole ledger before appending, so **every** `windows append`
now fails — the ledger has been silently unwritable since entry 32 was added, and nothing surfaces
that except an append attempt.

Consequence worth naming: the ship gate reads this ledger. A ledger that cannot be appended to
still *reads*, so `/gsd:ship` keeps evaluating the entries it already has while every new defect
since entry 32 has gone unrecorded. That is the quiet direction of failure.

Not fixed here: entry 32 predates this phase, and choosing its correct kind (probably `unmet-truth`
or `deviation`) is a judgement about what that entry meant, which belongs to whoever wrote it.

**05-01's own stubs are recorded in `05-01-SUMMARY.md` under `## Known Stubs`** and are not lost —
they are simply not in the ledger, and will need appending once the ledger accepts writes again.
