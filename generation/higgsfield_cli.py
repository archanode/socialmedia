"""
`GenerationPort` over the vendored Higgsfield CLI binary (CLAUDE.md deviation 5).

The integration is a subprocess, not an SDK, and not by preference. The
operator's purchase is a Studio (consumer) subscription; `higgsfield-client` on
PyPI targets the Cloud API, a different product on a different billing surface
that this account does not have. Building against that SDK would integrate
against an account that does not exist.

Three pieces of local state, three separate failure modes
----------------------------------------------------------
The CLI keeps its state in three places and they fail independently, which is
why this module has three guards rather than one "is it authenticated" check:

  ~/.config/higgsfield/credentials.json   access + refresh token, rewritten IN
                                          PLACE by the CLI, no transaction
  ~/.config/higgsfield/config.json        {"workspace_id": ...}, absent until
                                          `workspace set` has ever been run
  the binary itself                       vendored inside a node_modules tree
                                          that an `npm` operation can restructure

`health_check()` covers the third, `ensure_workspace()` the second, and
`call_with_credential_watch()` the first.

Why the credential watch wraps EVERY call, and why its check is in `finally`
-----------------------------------------------------------------------------
`connectors/tiktok_oauth.py` can use a write-ahead intent marker because OUR
code initiates that refresh -- there is a line before the POST and a line after
it. Here there is no such control point: the CLI decides on its own when to
refresh, and 03-RESEARCH measured a plain read-only `workspace list` silently
rotating the token `[V, 2026-09-03]`. So the adaptation is a before/after
fingerprint of the file around every invocation, not an intent around the ones
we think are risky.

The after-snapshot runs in a `finally` block. This is a deliberate,
load-bearing amendment to 03-RESEARCH Pattern 2, whose example code takes the
after-snapshot on the straight-line success path. That version does not watch
the case worth watching. A crash inside the CLI's rotation window is exactly the
event most likely to ALSO produce a nonzero exit -- the two failures are
correlated, not independent -- so a watch that only inspects successful calls
is decorative precisely where it is supposed to earn its place. `finally` also
means a `KeyboardInterrupt` or a `subprocess.TimeoutExpired` still gets the
file checked.

When the wrapped call ALSO raised, the original exception is chained rather than
replaced: `raise ... from exc`. Losing "the CLI failed with X" to report only
"the credential file is torn" would hide the cause behind the symptom, and the
cause is what an operator needs at 3am.

Never a raw token value, anywhere
----------------------------------
`_fingerprint` is `connectors/tiktok_oauth.py`'s convention, unchanged:
`sha256(value)[:16]`, enough to answer "is this the same token as before" in a
log line and useless to anyone who reads the log. `_scrub` runs over subprocess
stderr before it can reach an exception message, because the exception message
is the thing most likely to be logged verbatim (T-03-02).
"""

from __future__ import annotations

import hashlib
import json
import os
import pathlib
import subprocess
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, TypeVar

# --- Absolute paths, resolved at import, never via PATH ----------------------
#
# 03-RESEARCH Pitfall 1, and it is a production-only failure so it will not
# surface in any interactive test: `npm install -g` puts its shims in
# %APPDATA%\npm, which npm adds to the USER PATH. The service runs as
# LocalSystem, which inherits the MACHINE PATH, and that does not contain the
# directory. A bare `higgsfield` works every time a developer tries it and
# raises FileNotFoundError the first time the scheduler does.
#
# Pointing at vendor/hf.exe rather than the .cmd shim also avoids needing
# shell=True (and with it, the argument-quoting questions that a prompt
# containing quotes would raise).
HF_EXE = pathlib.Path(
    r"C:\Users\dangh\AppData\Roaming\npm\node_modules\@higgsfield\cli\vendor\hf.exe"
)

# 03-RESEARCH Pitfall 2 / SPIKE-001: Go's os.UserHomeDir() reads USERPROFILE,
# which under LocalSystem resolves to C:\WINDOWS\system32\config\systemprofile --
# a directory with no .config\higgsfield at all. This is NOT the DPAPI wall of
# CLAUDE.md deviation 3: the operator's credential file already grants SYSTEM
# FullControl, so pointing the CLI at the right directory is sufficient. Copying
# the file into SYSTEM's profile would create a second copy that drifts from the
# one the interactive CLI keeps rewriting.
OPERATOR_PROFILE = pathlib.Path(r"C:\Users\dangh")

CONFIG_DIR = OPERATOR_PROFILE / ".config" / "higgsfield"
CRED_PATH = CONFIG_DIR / "credentials.json"
WORKSPACE_CONFIG_PATH = CONFIG_DIR / "config.json"

_REDACTION = "[redacted]"

#: Statuses `generate get` has been OBSERVED to return (2026-09-03, live):
#: `queued`, `in_progress`, `completed` -- and `queued` only showed up on the
#: SECOND live run, which is the whole argument for the conservative reading
#: below. Failure and cancellation vocabulary is `[M]`: inferred from the CLI's
#: help text, never witnessed. So the poll loop treats "not in
#: TERMINAL_STATUSES" as still-running and is bounded by a timeout rather than
#: by faith in a status list -- an unrecognised status must not be mistaken for
#: a failure the API never reported. Add to these only from a real observation.
#:
#: `nsfw` IS OBSERVED (2026-11-24, live): job ed3cd4ab-... (generation_job 1289,
#: Nano Banana Pro) was refused by the provider's content filter on 2026-11-19
#: with `status: nsfw` and `result_url: null`. Not being in this set left the row
#: `running` for five days and blocked every safe restart. It is a definite
#: non-success, so it raises `GenerationFailed` like `failed` does.
TERMINAL_STATUSES = frozenset({"completed", "failed", "canceled", "cancelled", "nsfw"})
SUCCESS_STATUS = "completed"

_DEFAULT_TIMEOUT_S = 180

T = TypeVar("T")


class HiggsfieldCLIError(RuntimeError):
    """A CLI invocation failed. Message is scrubbed before it is constructed."""


class CredentialsTorn(RuntimeError):
    """
    `credentials.json` was unreadable immediately after an hf.exe call.

    This is the T-03-01 detection and it is a PAGE, not a retry. The file is
    rewritten in place with no transactional guarantee, so an unparseable read
    right after a call is the signature of a crash inside the rotation window.
    Retrying blindly against a half-written credential is how a recoverable
    incident becomes a lost account.
    """


class WorkspaceNotConfigured(RuntimeError):
    """`workspace list` returned no workspace this account can select."""


class CreditBalanceUnavailable(HiggsfieldCLIError):
    """
    The live credit balance could not be read.

    A distinct type, and the distinction is the whole point. "The vendor says
    120 credits remain" and "we could not ask the vendor" are different facts,
    and only one of them authorises spending. Collapsing them -- returning a
    default, a cached figure, or `None` that a caller compares with `or 0` --
    turns an unreachable vendor into "plenty of credits", which is the exact
    inversion `db/spend_guard.py` refuses to make for the USD cap.
    """


# ---------------------------------------------------------------------------
# Redaction
# ---------------------------------------------------------------------------


def _known_secrets() -> tuple[str, ...]:
    """
    The token values currently on disk, for scrubbing subprocess output.

    Read at scrub time rather than cached: the CLI rotates these underneath us,
    and a cached secret is one that stops being scrubbed the moment it changes.
    Returns empty on any read failure -- scrubbing is best-effort defence and
    must never itself become a reason a call fails.
    """
    try:
        data = json.loads(CRED_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError):
        return ()
    return tuple(
        str(v)
        for k, v in data.items()
        if "token" in k and isinstance(v, str) and len(v) > 8
    )


def _scrub(text: str, *secrets: str | None) -> str:
    """Replace every occurrence of each secret with a redaction marker."""
    for secret in (*secrets, *_known_secrets()):
        if secret:
            text = text.replace(secret, _REDACTION)
    return text


def _fingerprint(value: Any) -> str | None:
    """Truncated SHA-256: correlation without a usable handle."""
    if value is None or value == "":
        return None
    return hashlib.sha256(str(value).encode("utf-8")).hexdigest()[:16]


# ---------------------------------------------------------------------------
# Subprocess
# ---------------------------------------------------------------------------


#: Everything hf.exe is allowed to see, by name. WR-06.
#:
#: An ALLOWLIST, and `research/worker_launch.ALLOWED_ENV`'s argument applies
#: unchanged: a variable nobody thought of is ABSENT from an allowlist and
#: PRESENT in a denylist, so this direction fails towards isolation and the
#: other fails towards leakage. The cost -- a genuinely needed variable has to
#: be added deliberately -- is a reviewable diff instead of invisible
#: inheritance.
#:
#: This was `os.environ.copy()`. The orchestrator process is the one running the
#: Agent SDK, so on the production machine its environment plausibly carries
#: `ANTHROPIC_API_KEY` / `CLAUDE_CODE_OAUTH_TOKEN`, plus whatever NSSM and the
#: operator's profile contribute -- and hf.exe is a third-party binary vendored
#: inside an npm tree that, by this module's own docstring, "an npm operation
#: can restructure". Phase 4 measured exactly this shape: with only a launcher
#: mutated to `env=None`, a child inherited live tokens including
#: `CLAUDE_CODE_MESSAGING_TOKEN` and `MEDIA_DB_SECRET_ENTRY`.
#:
#: `USERPROFILE` is not in this tuple because it is CONSTRUCTED below, never
#: inherited: pointing Go's `os.UserHomeDir()` at the operator's profile is the
#: whole reason `_hf_env` exists (Pitfall 2), and inheriting LocalSystem's would
#: silently undo it.
_HF_ALLOWED_ENV: tuple[str, ...] = (
    "SystemRoot",
    "SystemDrive",
    "windir",
    "COMSPEC",
    "PATHEXT",
    "NUMBER_OF_PROCESSORS",
    "PROCESSOR_ARCHITECTURE",
    "TEMP",
    "TMP",
    "LOCALAPPDATA",
)


def _hf_env() -> dict[str, str]:
    """
    Build hf.exe's environment from the allowlist and refuse a credential leak.

    Constructed, never copied. `assert_no_publishing_token_in_env` is the same
    check REQ-013 runs on the scraper worker, reused rather than reimplemented:
    the value is in there being ONE marker list, so a credential family added
    for one child is covered for the other on the next run.
    """
    from research.identity import assert_no_publishing_token_in_env
    from research.worker_launch import minimal_path

    env = {
        name: value
        for name in _HF_ALLOWED_ENV
        if (value := os.environ.get(name)) is not None
    }
    # Constructed, so these overwrite anything the allowlist brought in.
    env["USERPROFILE"] = str(OPERATOR_PROFILE)
    env["PATH"] = minimal_path()
    assert_no_publishing_token_in_env(
        env,
        child="the Higgsfield CLI subprocess",
        why=(
            "hf.exe is a third-party binary and needs exactly one credential, "
            "the one it keeps in its own credentials.json under USERPROFILE."
        ),
    )
    return env


def _run(args: list[str], *, timeout: int = _DEFAULT_TIMEOUT_S) -> Any:
    """
    Invoke hf.exe with `--json` and return the parsed document.

    `shell=False` (the default, stated here because it is a security property
    and not an accident): prompt text is operator- and agent-authored and lands
    in argv, so a shell in the path would make prompt content executable.

    Raises HiggsfieldCLIError on a nonzero exit or unparseable stdout, with
    stderr scrubbed BEFORE it is interpolated -- the exception message is the
    single most likely thing to be logged verbatim (T-03-02).
    """
    completed = subprocess.run(  # noqa: S603 - absolute path, shell=False, fixed argv
        [str(HF_EXE), *args, "--json"],
        capture_output=True,
        text=True,
        timeout=timeout,
        env=_hf_env(),
        shell=False,
    )
    if completed.returncode != 0:
        raise HiggsfieldCLIError(
            f"hf.exe {' '.join(args[:2])} failed (rc={completed.returncode}): "
            f"{_scrub(completed.stderr.strip())[:800]}"
        )
    if not completed.stdout.strip():
        return None
    try:
        return json.loads(completed.stdout)
    except json.JSONDecodeError as exc:
        raise HiggsfieldCLIError(
            f"hf.exe {' '.join(args[:2])} returned unparseable JSON: "
            f"{_scrub(completed.stdout.strip())[:400]}"
        ) from exc


# ---------------------------------------------------------------------------
# The credential watch
# ---------------------------------------------------------------------------


def _snapshot() -> dict[str, Any]:
    """
    Fingerprint the credential file. Never returns a raw token.

    `unreadable` is a first-class result rather than an exception, because the
    BEFORE snapshot must not be the thing that fails a call: if the file was
    already torn when we started, the useful signal is that it stayed torn
    after, and that comparison needs both halves to exist.
    """
    try:
        data = json.loads(CRED_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"present": False}
    except (OSError, json.JSONDecodeError, ValueError):
        return {"present": True, "unreadable": True}
    return {
        "present": True,
        "access_fp": _fingerprint(data.get("access_token")),
        "refresh_fp": _fingerprint(data.get("refresh_token")),
        "expires_at": data.get("expires_at"),
    }


def credential_snapshot() -> dict[str, Any]:
    """
    The PUBLIC read of the credential file's health. Never returns a raw token.

    A thin wrapper over `_snapshot`, identical in shape and deliberately so
    (T-07-14): `present`, `unreadable`, `access_fp`, `refresh_fp`, `expires_at`
    and nothing more. It exists because `ops/health.py` needs this fact and a
    leading underscore means "not for other modules" -- the same discipline
    `connectors/ports.py::extract_post_id` established when
    `publish/orchestrator.py` stopped reaching for a private post-id helper
    (WINDOWS #21 / WR-09).

    Widening this return value is how the wrapper becomes a leak. If a caller
    needs more, give it a second function with its own name and its own
    argument about why -- do not add a key here.
    """
    return _snapshot()


def _usable(snapshot: dict[str, Any]) -> bool:
    """
    Is this snapshot a credential we could actually authenticate with?

    MISSING and TORN are ONE class and this is where they are unified. They
    were not, and the gap was real: `_snapshot` reports an absent file as
    `{"present": False}` rather than as unreadable, so a credential file that
    VANISHED across a call fell through to the difference branch and got logged
    as `higgsfield.credential_rotated` -- a reassuring name for an account that
    had just become unusable, and one that an alert rule tuned to ignore routine
    rotations would swallow. From the caller's side the two states are
    identical: there is no token here, page a human.
    """
    return bool(snapshot.get("present")) and not snapshot.get("unreadable")


def call_with_credential_watch(
    fn: Callable[..., T],
    *args: Any,
    conn: Any = None,
    context: str | None = None,
    **kwargs: Any,
) -> T:
    """
    Run `fn` with a before/after fingerprint of `credentials.json` around it.

    `conn` is optional so this wrapper is usable from a health check that has no
    database; when present, a detected rotation writes a
    `higgsfield.credential_rotated` event carrying FINGERPRINTS ONLY.

    Raises:
        CredentialsTorn: the file became unparseable across the call. Chained
            from the wrapped call's own exception when there was one.
    """
    before = _snapshot()
    raised: BaseException | None = None
    try:
        return fn(*args, **kwargs)
    except BaseException as exc:  # noqa: BLE001 - re-raised below, never swallowed
        raised = exc
        raise
    finally:
        # EVERYTHING below runs whether fn returned or raised. See the module
        # docstring: the correlated-failure case is the one this exists for.
        after = _snapshot()

        if _usable(before) and not _usable(after):
            torn = CredentialsTorn(
                f"credentials.json became unreadable across an hf.exe call"
                f"{f' ({context})' if context else ''} -- the signature of a "
                f"crash inside the CLI's in-place token rewrite. PAGE THE "
                f"OPERATOR; do not retry, a retry against a half-written "
                f"credential is how this becomes a lost account. Re-run "
                f"`higgsfield auth login` interactively to recover."
            )
            if conn is not None:
                _log(conn, "higgsfield.credential_torn", context=context)
            # `from raised` when fn also failed: the CLI's own error is the
            # cause and an operator needs it. `from None` is never right here.
            raise torn from raised

        # Both snapshots usable, and something moved. Only here can the change
        # be CHARACTERIZED -- a transition out of missing/torn has no "before"
        # token to compare against, and calling it a rotation would report a
        # token that never existed as having changed. (MISSING -> USABLE is
        # `higgsfield auth login` doing its job, not an incident.)
        elif _usable(before) and _usable(after) and before != after:
            # The refresh token surviving is the WHOLE difference. An access
            # token renewed against an unchanged refresh token is the routine
            # event; a changed refresh token is the one that can strand the
            # account if a crash lands in its window (REQ-015). Logging both
            # under one category buries the dangerous event in the noise of the
            # routine one -- and an operator who mutes the noisy category mutes
            # both. Note the evidence boundary: ROTATION is `[V]` (measured
            # 2026-09-03, both fingerprints changed across a live refresh).
            # Whether the predecessor refresh token is INVALIDATED -- true
            # single-use -- is UNCONFIRMED, and nothing here claims it.
            rotated = before.get("refresh_fp") != after.get("refresh_fp")
            if conn is not None:
                _log(
                    conn,
                    "higgsfield.credential_rotated"
                    if rotated
                    else "higgsfield.access_token_refreshed",
                    context=context,
                    call_raised=type(raised).__name__ if raised else None,
                    before=before,
                    after=after,
                )


def _log(conn: Any, category: str, **detail: Any) -> None:
    """
    Write a forensic event, but never let logging break the call it describes.

    The rotation event is diagnostic. A dead pool connection at exactly the
    moment a token rotated would otherwise convert an observation into an
    outage -- and would do it inside a `finally`, where the raised exception
    would REPLACE whatever the wrapped call was already failing with.
    """
    try:
        from db.client import log_event

        log_event(conn, category, **detail)
    except Exception:  # noqa: BLE001 - diagnostics must not mask the real fault
        pass


# ---------------------------------------------------------------------------
# Verbs
# ---------------------------------------------------------------------------


def health_check() -> str:
    """
    Prove the vendored binary is where we think it is. Call at startup.

    03-RESEARCH Assumption A2: the path points inside a `node_modules` tree, and
    any npm operation may restructure it. Failing loudly at startup beats
    failing at 3am inside a stage that has already written a ledger row.
    """
    if not HF_EXE.is_file():
        raise HiggsfieldCLIError(
            f"the vendored Higgsfield binary is not at {HF_EXE}. It lives inside "
            f"a node_modules tree, so an npm install/update/prune can move it. "
            f"Re-run `npm i -g @higgsfield/cli` and update HF_EXE here -- do NOT "
            f"fall back to resolving `higgsfield` on PATH, which works for the "
            f"operator and fails for LocalSystem (03-RESEARCH Pitfall 1)."
        )
    completed = subprocess.run(  # noqa: S603
        [str(HF_EXE), "--version"],
        capture_output=True,
        text=True,
        timeout=30,
        env=_hf_env(),
        shell=False,
    )
    if completed.returncode != 0:
        raise HiggsfieldCLIError(
            f"hf.exe --version failed (rc={completed.returncode}): "
            f"{_scrub(completed.stderr.strip())[:400]}"
        )
    return completed.stdout.strip()


def ensure_workspace(*, conn: Any = None) -> str:
    """
    Idempotent preamble: guarantee a workspace is selected. Returns its id.

    03-RESEARCH Pitfall 3: workspace selection lives in `config.json`, a
    SEPARATE file from the credentials, so a fresh login does not imply a
    selected workspace -- and without one, every `generate`/`model`/`upload`
    call fails identically regardless of how good the token is.

    The id is never invented. When `config.json` is missing or malformed, this
    asks `workspace list` and takes the single workspace the account has; if it
    has several, that is an operator decision (which brand's credits get spent)
    and this refuses rather than picking.
    """
    try:
        existing = json.loads(WORKSPACE_CONFIG_PATH.read_text(encoding="utf-8"))
        workspace_id = existing.get("workspace_id")
        if workspace_id:
            return str(workspace_id)
    except (OSError, json.JSONDecodeError, ValueError, AttributeError):
        pass  # fall through and re-establish it

    listing = call_with_credential_watch(
        _run, ["workspace", "list"], conn=conn, context="workspace list"
    )
    if not isinstance(listing, list) or not listing:
        raise WorkspaceNotConfigured(
            "`hf.exe workspace list` returned no workspaces. Either the account "
            "is not authenticated or it owns none -- run `higgsfield auth login` "
            "interactively on the operator profile."
        )
    if len(listing) > 1:
        selected = [w for w in listing if w.get("is_selected")]
        if len(selected) != 1:
            raise WorkspaceNotConfigured(
                f"{len(listing)} workspaces are available and none is uniquely "
                f"selected. Which workspace's credits an unattended run spends "
                f"is an operator decision, not a default this code may pick. "
                f"Run `higgsfield workspace set <id>` once."
            )
        listing = selected

    workspace_id = str(listing[0]["id"])
    call_with_credential_watch(
        _run, ["workspace", "set", workspace_id], conn=conn, context="workspace set"
    )
    return workspace_id


def _selected_workspace(listing: Any) -> dict[str, Any]:
    """
    Pick the workspace whose credits are the ones an unattended run would spend.

    Preference order, and it is not arbitrary: the id recorded in `config.json`
    is what `ensure_workspace` actually SET, so it is the workspace `generate`
    will bill. `is_selected` from the listing is the vendor's own view of the
    same fact and is used when the local file is missing or unreadable. A single
    workspace is unambiguous. Anything else REFUSES rather than picking, for the
    same reason `ensure_workspace` refuses: reporting one brand's balance while
    another brand's credits are the ones being spent is a guard pointed at the
    wrong number, which is worse than no guard because it reads green.
    """
    if not isinstance(listing, list) or not listing:
        raise CreditBalanceUnavailable(
            "`hf.exe workspace list` returned no workspaces, so there is no "
            "balance to read. This is a refusal, not a zero."
        )
    candidates = [w for w in listing if isinstance(w, dict)]
    if not candidates:
        raise CreditBalanceUnavailable(
            f"`hf.exe workspace list` returned {listing!r}, which contains no "
            f"workspace objects."
        )

    try:
        wanted = json.loads(WORKSPACE_CONFIG_PATH.read_text(encoding="utf-8")).get(
            "workspace_id"
        )
    except (OSError, json.JSONDecodeError, ValueError, AttributeError):
        wanted = None

    if wanted:
        for workspace in candidates:
            if str(workspace.get("id")) == str(wanted):
                return workspace

    selected = [w for w in candidates if w.get("is_selected")]
    if len(selected) == 1:
        return selected[0]
    if len(candidates) == 1:
        return candidates[0]

    raise CreditBalanceUnavailable(
        f"{len(candidates)} workspaces are available and none is uniquely "
        f"selected, so which pool's balance to report is undecidable. Run "
        f"`higgsfield workspace set <id>` once -- the same operator decision "
        f"`ensure_workspace` refuses to make."
    )


def credit_balance(*, conn: Any = None) -> Decimal:
    """
    The LIVE remaining credit balance, in credits. One cheap call, no job.

    Why this exists at all, when `cost_ledger` already records every credit this
    system spends: **the credit pool is shared with the operator's manual Studio
    use** (operator-confirmed 2026-09-03, recorded in
    `config/assets/ginrummysuper.yaml` under `generation_budget.shared_pool`).
    The balance fell 1132.5 -> 912.99 in about a day and Phase 3's plans
    accounted for 0.60 of that; the other ~219 credits were hand generation --
    entirely legitimate, and entirely invisible to a ledger that only ever sees
    calls this system makes. A guard that authorises spend by summing its OWN
    ledger against a cap will therefore approve a generation stage against an
    already-drained pool, REQ-009's graceful refusal never fires, and the run
    dies mid-cycle on a hard vendor error instead -- the ungraceful version of
    exactly what the cap exists to prevent.

    So the ledger keeps its job (ATTRIBUTING spend per asset and agent role) and
    this supplies the one thing it structurally cannot: what is actually left.

    Raises `CreditBalanceUnavailable` on any failure. It never returns a
    fallback, a cached value or `None`, because every one of those becomes
    "plenty of credits" at the comparison site.
    """
    try:
        listing = call_with_credential_watch(
            _run, ["workspace", "list"], conn=conn, context="workspace list"
        )
    except CredentialsTorn:
        # T-03-01 is a page in its own right and must not be flattened into
        # "the balance was unreadable" -- the two need different responses.
        raise
    except Exception as exc:
        raise CreditBalanceUnavailable(
            f"could not read the live credit balance: "
            f"{type(exc).__name__}: {_scrub(str(exc))[:400]}"
        ) from exc

    workspace = _selected_workspace(listing)
    credits = workspace.get("credits")
    if credits is None or isinstance(credits, bool):
        raise CreditBalanceUnavailable(
            f"workspace {workspace.get('id')!r} carries no numeric 'credits' "
            f"key (got {credits!r}). Observed envelope is in "
            f"tests/fixtures/generation/workspace_list.json."
        )
    try:
        # Decimal(str(...)), never Decimal(float): the vendor reports
        # 913.9500122070312 as a JSON float, and this number is compared
        # against an operator-set floor.
        return Decimal(str(credits))
    except (InvalidOperation, ValueError) as exc:
        raise CreditBalanceUnavailable(
            f"workspace {workspace.get('id')!r} reported credits={credits!r}, "
            f"which is not a number."
        ) from exc


def cost_dry_run(job_type: str, prompt: str, *, conn: Any = None, **params: Any) -> Decimal:
    """
    The authoritative pre-flight price, in CREDITS. Creates no job, spends none.

    Returns `Decimal`, and via `Decimal(str(...))` from the JSON float, because
    this number is multiplied by a rate and summed into a money column. The
    plain `float` the parser hands back would carry binary representation error
    straight into `cost_ledger.amount_usd`.

    There is deliberately no static credit table anywhere in this module. The
    published table is not authoritative: 03-RESEARCH measured Kling 3.0's real
    cost varying with `mode`/`sound`/`duration` in ways the table does not
    capture, and a ledger priced from a stale table under-counts -- which makes
    REQ-009's breaker trip late, in the one direction that matters.
    """
    args = ["generate", "cost", job_type, "--prompt", prompt]
    args += _param_args(params)
    payload = call_with_credential_watch(
        _run, args, conn=conn, context=f"generate cost {job_type}"
    )
    if not isinstance(payload, dict) or "credits" not in payload:
        raise HiggsfieldCLIError(
            f"`generate cost {job_type}` returned {payload!r}, which carries no "
            f"'credits' key. Observed envelope is {{'credits': <number>}} "
            f"(tests/fixtures/generation/cost_text2image_soul_v2.json)."
        )
    return Decimal(str(payload["credits"]))


def _param_args(params: dict[str, Any]) -> list[str]:
    """`{"aspect_ratio": "1:1"}` -> `["--aspect-ratio", "1:1"]`, skipping None."""
    args: list[str] = []
    for key, value in params.items():
        if value is None:
            continue
        args += [f"--{key.replace('_', '-')}", str(value)]
    return args


class HiggsfieldCLI:
    """
    `connectors.ports.GenerationPort` implemented over hf.exe.

    submit/poll stay two calls, exactly as `ports.py` defines them, because a
    generation job outlives a pipeline stage (REQ-014). `generate create --wait`
    exists and is never used here: it blocks the calling process for the job's
    full wall-clock time, and a process killed while blocked on it has persisted
    no job id anywhere, so there is nothing to resume from -- the precise
    property REQ-014's design protects everywhere else.
    """

    def __init__(self, *, conn: Any = None, timeout_s: int = _DEFAULT_TIMEOUT_S) -> None:
        self._conn = conn
        self._timeout_s = timeout_s

    def submit(self, request: dict[str, Any]) -> dict[str, Any]:
        """
        Create a job. `request` is a `build_generation_brief` product.

        Returns `{"job_id": ..., "job_ids": [...], "raw": <verbatim stdout doc>}`.

        The normalization is the point. MEASURED 2026-09-03: `generate create
        --json` prints a JSON ARRAY OF BARE ID STRINGS -- `["81d675ea-..."]` --
        not an object with an `id` field. 03-RESEARCH's Pattern 1 example ends
        `return json.loads(result.stdout)  # contains the job id to persist`,
        which reads as a dict and would have produced `TypeError: list indices
        must be integers` at the first live call. The verbatim document is kept
        under `raw` so `generation_jobs.request_json` records what the CLI
        actually said, not this function's interpretation of it.
        """
        params = {k: v for k, v in request.items() if k not in ("job_type", "prompt")}
        args = ["generate", "create", request["job_type"], "--prompt", request["prompt"]]
        args += _param_args(params)

        payload = call_with_credential_watch(
            _run,
            args,
            timeout=self._timeout_s,
            conn=self._conn,
            context=f"generate create {request['job_type']}",
        )
        job_ids = _extract_job_ids(payload)
        if not job_ids:
            raise HiggsfieldCLIError(
                f"`generate create` returned {payload!r}, from which no job id "
                f"could be read. Observed envelope is a JSON array of id "
                f"strings (tests/fixtures/generation/"
                f"submit_text2image_soul_v2.json)."
            )
        return {"job_id": job_ids[0], "job_ids": job_ids, "raw": payload}

    def poll(self, job_id: str) -> dict[str, Any]:
        """
        Read one job's current record. `generate get` returns a single OBJECT.

        Asymmetric with `submit` on purpose -- that is what the CLI does, and
        smoothing it over here would hide a fact plan 03-02's fake needs.
        """
        payload = call_with_credential_watch(
            _run,
            ["generate", "get", str(job_id)],
            timeout=self._timeout_s,
            conn=self._conn,
            context="generate get",
        )
        if isinstance(payload, list):
            # Not observed, but cheap to survive: `generate list` returns an
            # array of exactly this record shape, so a future CLI unifying the
            # two verbs is a plausible change rather than a wild guess.
            payload = payload[0] if payload else {}
        if not isinstance(payload, dict):
            raise HiggsfieldCLIError(
                f"`generate get {job_id}` returned {type(payload).__name__}, "
                f"expected an object."
            )
        return payload


def _extract_job_ids(payload: Any) -> list[str]:
    """
    Pull job ids out of whatever `generate create` printed.

    The observed shape is `["<uuid>"]` and it is handled first. The object
    branches below are defensive rather than speculative: they cost two lines
    and they mean a CLI upgrade that starts returning records instead of ids
    degrades into a clear error somewhere else rather than an AttributeError
    inside a credential-watched subprocess call.
    """
    if isinstance(payload, str):
        return [payload]
    if isinstance(payload, list):
        ids: list[str] = []
        for item in payload:
            if isinstance(item, str):
                ids.append(item)
            elif isinstance(item, dict) and item.get("id"):
                ids.append(str(item["id"]))
        return ids
    if isinstance(payload, dict):
        if payload.get("id"):
            return [str(payload["id"])]
        if isinstance(payload.get("ids"), list):
            return [str(i) for i in payload["ids"]]
    return []
