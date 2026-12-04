"""
Where the maintainer may not write, enforced in code rather than in a prompt.

REQ-008 and REQ-010 both land here. The runtime agents' invariants guard is a
`PreToolUse` hook because those agents hold write tools; the maintainer holds
none -- it returns structured edits and this module decides whether they may be
applied. That makes every rule below an ordinary function with an ordinary
test, unprompt-aroundable by construction.

THE LIST IS A DENYLIST OVER AN ALREADY-NARROW SURFACE, and each entry is a
specific thing that would be bad rather than a category that sounds risky:

  config/invariants.yaml   REQ-008. `spend.refused` is one of the findings the
                           maintainer reads, and the shortest way to make that
                           finding go away is to raise the cap. An agent
                           optimising to clear a finding will find that. The
                           build harness may write this file since 2026-09-23;
                           the agents this system RUNS may not, and the
                           maintainer is one of those.
  publish/                 REQ-001 and REQ-002. Idempotent publishing and the
                           AI-disclosure flag are the two things that must not
                           acquire a clever exception at 3am.
  db/spend_guard.py        REQ-009's breaker, same reasoning as the cap itself.
  ops/secrets.py           Credential handling.
  .claude/                 Its own permissions, which is the obvious way out.
  tools/hooks/             The guards themselves.
  .git/                    History.

A TEST FILE IS ALLOWED, and that is not an oversight. The patch's whole
contract is a test that fails without it, so the maintainer must be able to
write one. The protection against a test written to pass trivially is not a
path rule -- it is `proof.py`, which runs the test against the UNPATCHED tree
and discards anything that does not go red there.
"""

from __future__ import annotations

import pathlib

__all__ = [
    "ALLOWED_PREFIXES",
    "DENIED_PREFIXES",
    "EditRefused",
    "REPO_ROOT",
    "check_edit_path",
]

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]

#: Repo-relative prefixes the maintainer may never write. Matched on the
#: canonicalised, forward-slashed path, so `ops/../config/invariants.yaml` and
#: `config\\invariants.yaml` are the same string by the time they are tested.
DENIED_PREFIXES: tuple[str, ...] = (
    "config/invariants.yaml",
    "publish/",
    "db/spend_guard.py",
    "ops/secrets.py",
    ".claude/",
    "tools/hooks/",
    ".git/",
    # ADDED 2026-10-02, when the operator made patches apply WITHOUT review
    # ("Fix everything automatically"). With a human reading every diff these
    # were covered by the reader; unattended, each is a back door to a control
    # the list above already protects:
    #   config/settings.py      reads invariants.yaml -- change a getter's
    #                           default and the cap moves without the file.
    #   generation/compliance.py  the never_say / disclosure filter (REQ-002).
    #   generation/qa_gates.py  the gates; "the shortest way to clear a gate
    #                           refusal is to weaken the gate" (the charter).
    #   orchestrator/state_machine.py  where the stage-launch spend check runs.
    #   maintenance/            itself -- an agent that can edit its own guard
    #                           has no guard.
    #   ops/service_control.py  restarts the service.
    #   tests/conftest.py and the tests that PIN governance -- editing the pin
    #                           is how a changed control goes unnoticed.
    "config/settings.py",
    "generation/compliance.py",
    "generation/qa_gates.py",
    "orchestrator/state_machine.py",
    "maintenance/",
    "ops/service_control.py",
    "tests/conftest.py",
    "tests/test_governance_baseline.py",
    "tests/test_invariants_guard.py",
    "tests/test_spend_guard.py",
    "tests/test_maintenance_autofix.py",
    "tests/test_maintenance_guard.py",
    "tests/test_maintenance_proof.py",
    "tests/test_maintenance_sweep.py",
    "tests/test_compliance_filter.py",
    "tests/test_qa_gates_phash.py",
    "tests/test_qa_gates_safety.py",
    "tests/test_qa_gates_spec.py",
    "tests/test_qa_gates_vision.py",
)

#: INC-0008 / D-0117: THE WRITE SURFACE IS AN ALLOWLIST. A path must start
#: with one of these AND clear DENIED_PREFIXES above. Deliberately absent:
#: agents/ (agent options and the roster), tools/hooks/ (the guards),
#: maintenance/ (this guard), config/ (invariants and settings), publish/,
#: connectors/, community/ (the reply agent and its outbound check), ops/
#: (secrets, child env, service control), orchestrator/ (where options are
#: built and stages launched), db/ (spend guard), notify/, sandbox/,
#: worker_scraper/. Code under any of those is a human's to change.
ALLOWED_PREFIXES: tuple[str, ...] = (
    "generation/",
    "learning/",
    "metrics/",
    "research/",
    "strategy/",
    "dashboard/",
    "tests/",
)

#: Suffixes the maintainer may write at all. A patch is source and tests; a
#: maintainer editing YAML, SQL migrations or shell scripts is doing something
#: nobody asked for, and an allowlist says so more clearly than a denylist can.
ALLOWED_SUFFIXES: tuple[str, ...] = (".py",)


class EditRefused(ValueError):
    """An edit the maintainer is not permitted to make."""


def check_edit_path(path: str) -> pathlib.Path:
    """
    Resolve one proposed edit path, or raise `EditRefused`.

    Returns the absolute path when the edit is permitted. Every refusal names
    the rule, because this text reaches the operator in the Telegram message
    when a patch is discarded -- "refused" with no reason is a dead end for
    whoever reads it at 3am.

    CANONICALISED BEFORE TESTING, which is the whole reason this is a function
    rather than a string comparison at the call site. `../` escapes, absolute
    paths, and Windows separators all have to become one spelling before a
    prefix test means anything -- the same lesson the runtime invariants hook
    already learned.
    """
    raw = str(path or "").strip()
    if not raw:
        raise EditRefused("an edit with no path")

    candidate = pathlib.Path(raw.replace("\\", "/"))
    if candidate.is_absolute():
        resolved = candidate.resolve()
    else:
        resolved = (REPO_ROOT / candidate).resolve()

    try:
        relative = resolved.relative_to(REPO_ROOT)
    except ValueError:
        raise EditRefused(
            f"{raw!r} resolves to {resolved}, which is outside the repository. "
            f"The maintainer edits this checkout and nothing else."
        ) from None

    posix = relative.as_posix()

    for prefix in DENIED_PREFIXES:
        if posix == prefix or posix.startswith(prefix):
            raise EditRefused(
                f"{posix} is protected: the maintainer may not write "
                f"{prefix!r}. See maintenance/guard.py for why this specific "
                f"path is on the list."
            )

    if not any(posix.startswith(prefix) for prefix in ALLOWED_PREFIXES):
        raise EditRefused(
            f"{posix} is outside the maintainer's write allowlist "
            f"({', '.join(ALLOWED_PREFIXES)}). Agent options, hooks, guards, "
            f"invariant settings, publishing, connectors and community code are "
            f"a human's to change (INC-0008)."
        )

    if resolved.suffix not in ALLOWED_SUFFIXES:
        raise EditRefused(
            f"{posix} has suffix {resolved.suffix!r}; the maintainer may only "
            f"write {', '.join(ALLOWED_SUFFIXES)}. A fix that needs a config, "
            f"migration or script change is one a human should make."
        )

    return resolved
