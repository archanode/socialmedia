"""
The Community Manager. Replies to comments on our own posts, and nothing else.

REQ-003 is a PERMANENT EXCLUSION, not a scope decision
--------------------------------------------------------
"Automated liking, following, or comment-spraying is an explicit, enforced
platform violation. Do not build it, ever, even if asked in a later session."
That last clause is addressed to whoever reads this package next, and this
package is built so that following it does not depend on them reading this
paragraph:

  * every public function in `community/replies.py` leads with `reply_`,
    asserted by inspecting the module's namespace, so a helper that INITIATES
    contact cannot hide behind a neutral name;
  * `community` is in `PRODUCTION_PACKAGES`, added in the same commit that
    created the package, so the REQ-003 engagement scanner walks every file
    here -- a `like`, `follow`, `add_comment` or `send_message` method is a
    failing test the moment it is written, in any module, at any nesting depth;
  * the only outbound surface is `connectors.ports.ReplyPort`, whose single
    method is itself `reply_`-prefixed and whose only implementation in this
    phase is a fake.

There is no live reply transport in this phase and none may be written from
what is known today: the bridge provider's reply surface is `[M]` -- Zernio's
price bundles "inbox (comments + DMs)" and nothing else about it has been
observed. See `connectors/fakes/fake_reply.py`.

No cadence, no scheduler, no unattended caller
------------------------------------------------
Nothing in this phase invokes a reply automatically. There is no APScheduler
job, no pipeline stage and no trigger. Whether the system answers comments on a
schedule -- and how fast, and with what human review -- is an operator decision
about the account's voice and risk, and it has not been made. Adding a caller is
that decision; making it in a commit message is not.
"""

from __future__ import annotations

__all__: list[str] = []
