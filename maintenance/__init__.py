"""
The maintainer: a finding becomes a REVIEWED patch, never an applied one.

Operator, 2026-09-23: "i want us to add one more agent, we can call it the
maintainer, that is responsible to make sure the system operates correctly,
prevent these mistakes and bugs and run status reports on the system to look
for possible problems and fix them automatically".

WHAT IT DOES

    ops.health findings  ->  diagnose  ->  structured edits  ->  branch
                                                              ->  RED/GREEN PROOF
                                                              ->  Telegram

WHAT IT DOES NOT DO, and the operator chose this after seeing the argument:
it does not commit to `main` and it does not restart the service. The patch and
its evidence go to a human, who taps approve.

THE ARGUMENT, which is measured rather than cautious. On 2026-09-23 four
defects in this repo were fixed by exactly this loop -- read logs, hypothesise,
patch, test, commit -- with a careful reader at every step, and the DIAGNOSIS
WAS WRONG ON THREE OF THEM at first pass:

  * the dead-letter storm was blamed on `_stochastic_retry_plan`'s attempt
    counting; the counting was correct and the real cause was a null
    `asset_path` written by the previous fix;
  * the blank screens were called a clickbid-only problem caused by a charter
    written for the card games; word-match IS one of those games and had the
    same defect;
  * `3d09c11`'s own commit message claimed a refused item is re-briefed on a
    later tick. It is not -- `STATUS_UNDIRECTED` is excluded from
    `GENERATION_INPUT_STATUSES` -- so the refusal silently parked work forever.

One of those wrong fixes SHIPPED (`3edb21f`) and benched an asset until
`7d2b173` undid it. Nothing caught any of them but a red test or production.

So the design follows the evidence rather than the ambition: the thing that
reliably caught mistakes was never the reasoning, it was THE PROOF -- a test
that fails without the patch and passes with it. That is mechanical, and a
machine can do it every single time. `maintenance/proof.py` is therefore the
load-bearing module here, not the agent call: a patch that cannot produce a
failing test without itself is never sent, however confident its diagnosis.

WHY THE AGENT HAS NO FILE-WRITE TOOLS. It returns STRUCTURED EDITS -- path,
old_string, new_string -- and this package applies them. The alternative, an
agent with Write/Edit in a working tree, puts the path restrictions inside the
model's permission set where REQ-008's runtime guard already has to live. Here
they are ordinary code in `maintenance/guard.py`, testable without a model and
impossible to prompt around.
"""
