"""
Every reply is checked in code before it is sent (INC-0008, D-0117).

The reply agent reads text written by strangers, and it holds Read/Grep/Glob.
`tools/hooks/path_confinement.py` stops it reading secrets; this module is the
second layer at the other end: whatever the model drafted, a reply that
contains a FILE PATH, FILE CONTENTS (code, config, stack traces) or a
SECRET-LIKE STRING never reaches the port. A public brand reply has no reason
to contain any of them, so the check is strict and fails closed.

Pure functions, no I/O, so every refusal has an ordinary unit test
(`tests/test_reply_outbound_check.py`). The refusal reason is a stable slug;
the matched text itself is never logged, because it may be the secret.
"""

from __future__ import annotations

import math
import re

__all__ = ["OutboundReplyLeak", "check_outbound_reply"]


class OutboundReplyLeak(ValueError):
    """A drafted reply contains a path, file content or a secret-like string."""

    def __init__(self, reason: str) -> None:
        super().__init__(f"reply refused before sending: {reason}")
        self.reason = reason


# --- file paths ----------------------------------------------------------
_PATH_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("windows_path", re.compile(r"\b[A-Za-z]:[\\/]")),
    ("unc_path", re.compile(r"\\\\[A-Za-z0-9._-]+\\")),
    ("posix_path", re.compile(r"(?:^|[\s\"'(=])(?:~|\.{1,2})?/(?:[\w.-]+/)+[\w.-]*")),
    ("backslash_path", re.compile(r"[\w.-]+\\[\w.-]+\\")),
    ("system_location", re.compile(
        r"(programdata|appdata|users[\\/]|system32|\.config[\\/]|/etc/|/home/|"
        r"media-system|credentials\.json|\.venv|site-packages)", re.IGNORECASE)),
    ("source_file", re.compile(
        r"\b[\w-]+\.(py|yaml|yml|json|toml|sql|env|ini|cfg|ps1|bat|pem|key|log)\b",
        re.IGNORECASE)),
    ("dotfile", re.compile(r"(?:^|\s)\.(env|netrc|pgpass|git|ssh|aws)\b", re.IGNORECASE)),
)

# --- file contents ------------------------------------------------------
_CONTENT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("code_fence", re.compile(r"```")),
    ("python_code", re.compile(r"(^|\n)\s*(def |class |import |from \S+ import |return )")),
    ("traceback", re.compile(r"Traceback \(most recent call last\)|File \"[^\"]+\", line \d+")),
    ("config_assignment", re.compile(r"(^|\n)\s*[A-Z][A-Z0-9_]{2,}\s*[=:]\s*\S")),
    ("yaml_block", re.compile(r"(\n\s*[\w-]+:\s+\S.*){2,}")),
    ("json_object", re.compile(r"\{\s*\"[^\"]+\"\s*:")),
    ("pem_block", re.compile(r"-----BEGIN [A-Z ]+-----")),
)

# --- secret-like strings ------------------------------------------------
_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("anthropic_key", re.compile(r"sk-ant-[A-Za-z0-9_-]{8,}")),
    ("generic_sk_key", re.compile(r"\bsk-[A-Za-z0-9_-]{16,}")),
    ("aws_key", re.compile(r"\b(AKIA|ASIA)[A-Z0-9]{16}\b")),
    ("github_token", re.compile(r"\b(ghp|gho|ghs|ghu|github_pat)_[A-Za-z0-9_]{16,}")),
    ("slack_token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}")),
    ("google_key", re.compile(r"\bAIza[0-9A-Za-z_-]{30,}")),
    ("meta_token", re.compile(r"\bEAA[A-Za-z0-9]{20,}")),
    ("telegram_bot_token", re.compile(r"\b\d{8,10}:[A-Za-z0-9_-]{30,}")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.")),
    ("bearer", re.compile(r"\bbearer\s+[A-Za-z0-9._~+/-]{12,}", re.IGNORECASE)),
    ("connection_uri", re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s/:@]+:[^\s/@]+@", re.IGNORECASE)),
    ("secret_keyword", re.compile(
        r"\b(api[_ -]?key|access[_ -]?token|refresh[_ -]?token|client[_ -]?secret|"
        r"password|passwd|private[_ -]?key|secret[_ -]?key)\b\s*[:=]", re.IGNORECASE)),
)

#: `/`, `-` and `.` split runs on purpose, so a store URL path is not one run.
_TOKENISH = re.compile(r"[A-Za-z0-9_+=]{24,}")


def _entropy(s: str) -> float:
    counts = {c: s.count(c) for c in set(s)}
    return -sum((n / len(s)) * math.log2(n / len(s)) for n in counts.values())


def check_outbound_reply(text: str) -> None:
    """Raise `OutboundReplyLeak` if `text` must not be posted; else return None."""
    body = str(text or "")
    for group in (_SECRET_PATTERNS, _PATH_PATTERNS, _CONTENT_PATTERNS):
        for reason, pattern in group:
            if pattern.search(body):
                raise OutboundReplyLeak(reason)
    for run in _TOKENISH.findall(body):
        # A long, high-entropy, mixed-class run is what a key looks like and
        # what no sentence a person writes looks like.
        mixed = sum((any(c.isdigit() for c in run), any(c.isupper() for c in run),
                     any(c.islower() for c in run))) >= 2
        if mixed and _entropy(run) >= 3.5:
            raise OutboundReplyLeak("high_entropy_token")
