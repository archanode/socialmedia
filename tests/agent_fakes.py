"""
Fake SDK message streams for the agent-stage tests.

These build REAL `claude_agent_sdk` message objects, not duck-typed stand-ins.
That matters: `run_agent_stage` branches on `isinstance(message, ResultMessage)`
and on `ResultMessage.subtype`, so a hand-rolled stub with the right attribute
names would still pass while proving nothing about whether the production
isinstance checks fire. Building the real dataclasses means a field rename in a
future SDK version breaks these tests loudly instead of silently.

No live model call is made anywhere in this suite. A live agent cannot be made to
emit `error_max_structured_output_retries` on demand, which is precisely the
branch REQ-030 is about -- so injecting the stream is the only way to test the
failure path at all, not a shortcut around testing it.
"""

from __future__ import annotations

from typing import Any, Iterable

from claude_agent_sdk import ResultMessage, SystemMessage
from claude_agent_sdk.types import AssistantMessage, TextBlock

# A realistic session id: the SDK emits UUIDs. The session-boundary test scans
# the database for values of exactly this shape, so it must be shaped like the
# real thing or the scan proves nothing.
SESSION_A = "5f2d1c8a-4b6e-4a91-9c3d-7e0f2a1b8c4d"
SESSION_B = "9a1b3c5d-7e2f-4081-a6b4-c8d0e2f4a6b8"


def init_message(session_id: str) -> SystemMessage:
    """The init SystemMessage the SDK emits first, carrying the session id."""
    return SystemMessage(
        subtype="init",
        data={
            "session_id": session_id,
            "model": "claude-sonnet-4-6",
            "cwd": ".",
            "tools": ["Read", "Grep", "Glob"],
            "permissionMode": "dontAsk",
        },
    )


def assistant_message(text: str = "working on it") -> AssistantMessage:
    return AssistantMessage(content=[TextBlock(text=text)], model="claude-sonnet-4-6")


def result_message(
    *,
    subtype: str = "success",
    structured_output: Any = None,
    session_id: str = SESSION_A,
    is_error: bool | None = None,
    result: str | None = None,
    total_cost_usd: float | None = 0.0123,
) -> ResultMessage:
    return ResultMessage(
        subtype=subtype,
        duration_ms=1234,
        duration_api_ms=1000,
        is_error=(subtype != "success") if is_error is None else is_error,
        num_turns=2,
        session_id=session_id,
        total_cost_usd=total_cost_usd,
        result=result,
        structured_output=structured_output,
    )


class RecordingQuery:
    """
    A stand-in for `claude_agent_sdk.query` that replays a scripted stream.

    Records the options object handed to it on every call, which is how the
    session-boundary test proves each stage got FRESH options rather than a
    reused or resumed configuration.
    """

    def __init__(self, *streams: Iterable[Any]) -> None:
        self._streams = [list(s) for s in streams]
        self.calls: list[dict[str, Any]] = []

    def __call__(self, *, prompt: Any, options: Any = None, **kwargs: Any):
        index = len(self.calls)
        self.calls.append({"prompt": prompt, "options": options, **kwargs})
        stream = self._streams[min(index, len(self._streams) - 1)]

        async def _iter():
            for message in stream:
                yield message

        return _iter()

    @property
    def options_seen(self) -> list[Any]:
        return [c["options"] for c in self.calls]


def success_stream(payload: dict[str, Any], *, session_id: str = SESSION_A):
    return [
        init_message(session_id),
        assistant_message(),
        result_message(structured_output=payload, session_id=session_id),
    ]


def failure_stream(subtype: str, *, session_id: str = SESSION_A, **kwargs):
    return [
        init_message(session_id),
        assistant_message(),
        result_message(subtype=subtype, session_id=session_id, **kwargs),
    ]
