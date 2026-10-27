"""
The constructed environment every child process this system launches gets.

Why this module exists rather than a helper inside `generation/`
-----------------------------------------------------------------
WR-06 fixed `generation/`: `higgsfield_cli._hf_env` and `assembly.ffmpeg_env`
build an allowlisted environment so a third-party binary cannot inherit the
orchestrator's credentials. `tests/test_no_text_render_bypass.py` then made that
structural -- an `env=`-less `subprocess.run` in `generation/` or
`orchestrator/` turns the tripwire red.

The tripwire could not see `ops/`, and `ops/` launches children on the hot path:
`install_ffmpeg._probe_version` runs `ffmpeg.exe -version` and
`ffprobe.exe -version`, and `generation.assembly.assemble` calls
`require_toolchain()` before every render. So every video render launched two
unallowlisted children before it launched an allowlisted one, and `ops/health.py`
did the same on every sweep through `toolchain_status`. `ops/secrets._harden`
launches `icacls` the same way.

The obvious fix -- `ops` importing `generation.assembly.ffmpeg_env` -- inverts
the dependency: `generation/assembly.py` already imports `ops.install_ffmpeg`
for the FFMPEG/FFPROBE constants, so that edge would be a cycle. Hence a module
BELOW both. `generation/assembly.py` re-exports `ffmpeg_env` from here so its
public name (which the tripwire names by hand) survives, and there is exactly
one allowlist per child kind instead of one per caller.

What is deliberately NOT here
------------------------------
`higgsfield_cli._HF_ALLOWED_ENV` stays where it is. It is longer than these two
(the CLI needs `USERPROFILE`/`APPDATA` to find its own credential file) and it
is monkeypatched by name in the test that proves the credential assertion is
live. Sharing the ALLOWLIST would be sharing a decision that differs per child;
what is shared here is the CONSTRUCTION -- allowlist in, credential check
applied, minimal PATH, nothing copied from `os.environ` wholesale.
"""

from __future__ import annotations

import os

__all__ = [
    "FFMPEG_ALLOWED_ENV",
    "OS_UTILITY_ALLOWED_ENV",
    "GIT_ALLOWED_ENV",
    "constructed_env",
    "ffmpeg_env",
    "git_env",
    "os_utility_env",
]


#: Everything ffmpeg/ffprobe is allowed to see.
#:
#: Moved verbatim from `generation/assembly._FFMPEG_ALLOWED_ENV` (WR-06) so the
#: version-probe in `ops/install_ffmpeg.py` and the encode in
#: `generation/assembly.py` cannot disagree about what ffmpeg may read. An
#: allowlist fails towards isolation; a denylist fails towards leakage.
#:
#: No `USERPROFILE` (ffmpeg has no per-user state); `TEMP`/`TMP` only because a
#: filter graph can spill.
FFMPEG_ALLOWED_ENV: tuple[str, ...] = (
    "SystemRoot",
    "SystemDrive",
    "windir",
    "COMSPEC",
    "PATHEXT",
    "NUMBER_OF_PROCESSORS",
    "PROCESSOR_ARCHITECTURE",
    "TEMP",
    "TMP",
)

#: A signed OS utility that only needs to find itself and the path it is given.
#:
#: `icacls` (ops/secrets._harden) is the only user today. It is a Microsoft-signed
#: System32 binary with no network path, which is precisely the argument for
#: giving it an allowlist rather than an exemption: the cost is one tuple, and an
#: exemption is a hole that grows. Shorter than ffmpeg's -- no TEMP, no
#: PROCESSOR_*, because it spills nothing and parallelises nothing.
OS_UTILITY_ALLOWED_ENV: tuple[str, ...] = (
    "SystemRoot",
    "SystemDrive",
    "windir",
    "PATHEXT",
)

#: git, as the maintainer runs it to stage, commit and build proof worktrees.
#:
#: The OS-utility set plus TEMP/TMP (a commit writes temp files) and the profile
#: variables, which are how git finds the global config that names the
#: committer. Without them a commit dies with "Please tell me who you are".
#: None of them is a credential; the Agent SDK's tokens stay in the parent.
GIT_ALLOWED_ENV: tuple[str, ...] = (
    *OS_UTILITY_ALLOWED_ENV,
    "TEMP",
    "TMP",
    "HOME",
    "HOMEDRIVE",
    "HOMEPATH",
    "USERPROFILE",
)


def constructed_env(
    allowed: tuple[str, ...], *, child: str, why: str
) -> dict[str, str]:
    """
    Build a child environment from `allowed` and refuse to return a leaky one.

    Two properties, both load-bearing:

    * CONSTRUCTED, never copied. A name absent from `allowed` is absent from the
      child, whatever the parent holds. The parent here is the orchestrator --
      the process running the Agent SDK under NSSM -- so on the production
      machine `os.environ` plausibly carries `ANTHROPIC_API_KEY`,
      `CLAUDE_CODE_OAUTH_TOKEN`, `CLAUDE_CODE_MESSAGING_TOKEN` and
      `MEDIA_DB_SECRET_ENTRY`. Phase 4 MEASURED a child inheriting exactly those.
    * CHECKED anyway. `assert_no_publishing_token_in_env` is REQ-013's marker
      scan, the same one the scraper worker runs, so an allowlist that quietly
      grew a credential-shaped entry raises instead of shipping it. The check is
      the reason this is a function and not a dict comprehension at each call
      site.

    `PATH` is `research.worker_launch.minimal_path()` rather than inherited: the
    service account does not have the operator's PATH anyway, so inheriting it
    makes the child behave differently at 3am than it did interactively.

    Imported lazily on purpose. `ops/` sits below `research/` in the intended
    direction of travel, and a module-level edge would make `ops.secrets` --
    which `research/` itself imports -- part of an import cycle the first time
    somebody moved a helper.
    """
    from research.identity import assert_no_publishing_token_in_env
    from research.worker_launch import minimal_path

    env = {
        name: value
        for name in allowed
        if (value := os.environ.get(name)) is not None
    }
    env["PATH"] = minimal_path()
    assert_no_publishing_token_in_env(env, child=child, why=why)
    return env


def ffmpeg_env() -> dict[str, str]:
    """
    The environment for every ffmpeg/ffprobe child, wherever it is launched.

    Public rather than `_private` so `tests/test_no_text_render_bypass.py`'s
    subprocess scan can name it as a legal source of an `env=`, instead of
    matching on the shape of a dict literal. Re-exported by
    `generation/assembly.py` under the same name for the same reason.
    """
    return constructed_env(
        FFMPEG_ALLOWED_ENV,
        child="the ffmpeg subprocess",
        why="ffmpeg reads and writes files and needs no credential at all.",
    )


def git_env() -> dict[str, str]:
    """The environment for a git child. Pair it with an ABSOLUTE git path:
    the constructed PATH holds System32 and nothing else."""
    return constructed_env(
        GIT_ALLOWED_ENV,
        child="the git subprocess",
        why="git reads the repository and its own config, and needs no credential.",
    )


def os_utility_env() -> dict[str, str]:
    """
    The environment for a signed OS utility invoked with a fixed argv.

    `icacls` today. Named for the class rather than the binary because the next
    one (`takeown`, `sc`, `certutil`) should reuse this rather than grow a
    second three-line tuple that drifts.
    """
    return constructed_env(
        OS_UTILITY_ALLOWED_ENV,
        child="the icacls subprocess",
        why=(
            "It is handed a directory path in argv and reports on it; it reads "
            "no credential and reaches no network."
        ),
    )
