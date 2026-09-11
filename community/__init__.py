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

The cadence decision, made and then built (2026-09-11)
--------------------------------------------------------
This paragraph used to say no unattended caller existed because the decision
was the operator's and had not been made. The operator has since made it:
fast replies in the first hour matter. `community/ingest.py` is that
decision's body -- it polls comments on OUR publications (48h window, every
tick for the first two hours, hourly after), stores them in
`own_post_comments` (migration 028), and routes qualifying ones through
`replies.reply_to_comment_on_own_post`, which still re-verifies the
publication before any spend. The comment SOURCE fails closed
(`community/ports.py::NoLiveCommentsSource`) until a live transport is wired
-- that wiring, and the scheduler registration of `poll_own_post_comments`,
are the two named go-live steps. REQ-003's boundary is unchanged: every
polled id comes from our own `publications` table, and the FK on
`own_post_comments` means a stranger's post cannot even be represented.
"""

from __future__ import annotations

__all__: list[str] = []
