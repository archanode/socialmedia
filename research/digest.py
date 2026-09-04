"""
The operator-facing research digest: build -> render -> persist -> page.

Criterion 1 asks for a digest "worth reading". That is enforced STRUCTURALLY
here, not by asking a model to write well:

* every rendered claim names a real entity and carries the `trend_signals.id`
  it came from, so any line in the message can be traced back to the row that
  produced it with one query;
* the persisted `research_findings` row carries those same ids in `tags`, so
  the traceability survives the Telegram message scrolling away;
* a section with nothing above threshold renders an explicit "no data" line
  rather than disappearing, because a vanished section and a section with
  nothing in it look identical to a reader and mean opposite things;
* **no LLM is called anywhere in this module.** Not for summarising, not for
  phrasing, not for ranking. Generated prose is the one thing that can make a
  digest look valuable while containing nothing, and a digest whose value
  cannot be checked is worse than no digest -- it manufactures the feeling of
  being informed. Everything below is a deterministic function of rows.

Scope in this plan
------------------
One section: trends. 04-02 adds the competitor and own-performance sections to
the same `DigestModel`, which is why `DigestModel` has a list-of-sections shape
rather than a single hardcoded block.

Escaping
--------
`render_digest` produces PLAIN TEXT and does not escape anything. That is not
an oversight: `notify/telegram.py` owns its own HTML escaping, and pre-escaping
here would double-escape a hashtag containing `&` into visible noise. Trend
identifiers are third-party strings (threat T-04-02) and are stored verbatim,
rendered verbatim, and escaped exactly once, at the transport that needs it.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
from typing import Any

from pydantic import BaseModel, Field

from db.client import log_event

__all__ = [
    "DEFAULT_LOOKBACK_HOURS",
    "DigestModel",
    "TrendEntry",
    "build_digest",
    "deliver_digest",
    "render_digest",
]

logger = logging.getLogger(__name__)

#: How far back `build_digest` looks for staged rows. A daily snapshot cadence
#: plus a slightly-wider-than-daily window means a run that was missed once
#: does not produce an empty digest the following day.
DEFAULT_LOOKBACK_HOURS = 36

SOURCE_TYPE = "digest"

#: Stages worth leading with, most actionable first. Used only for ordering
#: inside the rendered section -- nothing is dropped on the basis of stage,
#: because "saturated" is information an operator wants too.
_STAGE_ORDER = {"rising": 0, "peak": 1, "saturated": 2}


class TrendEntry(BaseModel):
    """
    One trend line in the digest, carrying the row it was read from.

    `row_id` is required and has no default. That is the traceability contract:
    an entry that cannot say which `trend_signals` row it came from cannot be
    constructed at all, so there is no path by which an untraceable claim
    reaches the rendered text.
    """

    row_id: int
    identifier: str
    kind: str
    platform: str
    stage: str
    velocity_ratio: float | None = None
    uses_30d: int | None = None
    detected_at: dt.datetime | None = None


class DigestModel(BaseModel):
    """
    The typed digest. Rendering is a pure function of this object.

    `asset_id` is optional because portfolio-level research is not attributable
    to one asset -- the same nullability `research_findings.asset_id` carries,
    and for the same reason.
    """

    asset_id: int | None = None
    generated_at: dt.datetime
    lookback_hours: int = DEFAULT_LOOKBACK_HOURS
    trends: list[TrendEntry] = Field(default_factory=list)

    @property
    def row_ids(self) -> list[int]:
        """Every source row this digest rests on, for the persisted tag list."""
        return [entry.row_id for entry in self.trends]


def build_digest(
    conn: Any,
    asset_id: int | None = None,
    *,
    lookback_hours: int = DEFAULT_LOOKBACK_HOURS,
    now: dt.datetime | None = None,
) -> DigestModel:
    """
    Read recently staged `trend_signals` rows into a typed digest.

    Reads rows rather than recomputing anything. The staging decision was made
    (and its refusals logged) at ingest time in `research/creative_center.py`;
    re-deriving a stage here would give the operator a number that no stored row
    agrees with, which is the traceability claim quietly becoming false.
    """
    generated_at = now or dt.datetime.now(dt.timezone.utc)
    rows = conn.execute(
        "SELECT id, platform, kind, identifier, uses_30d, velocity_ratio, stage, detected_at "
        "FROM trend_signals "
        "WHERE detected_at >= %s "
        "ORDER BY detected_at DESC, id DESC",
        (generated_at - dt.timedelta(hours=lookback_hours),),
    ).fetchall()

    entries = [
        TrendEntry(
            row_id=r[0],
            platform=r[1],
            kind=r[2],
            identifier=r[3],
            uses_30d=r[4],
            velocity_ratio=r[5],
            stage=r[6],
            detected_at=r[7],
        )
        for r in rows
    ]
    entries.sort(key=lambda e: (_STAGE_ORDER.get(e.stage, 9), -(e.velocity_ratio or 0.0)))

    return DigestModel(
        asset_id=asset_id,
        generated_at=generated_at,
        lookback_hours=lookback_hours,
        trends=entries,
    )


def _format_ratio(value: float | None) -> str:
    return "unmeasured" if value is None else f"{value:.2f}x baseline"


def _format_count(value: int | None) -> str:
    # "no 30d count" rather than "0": the column is NULL when the source did
    # not supply an honest count for the window, and printing 0 would turn an
    # absent measurement into a measured zero -- the exact laundering this
    # phase's velocity refusal exists to prevent, arriving via the renderer.
    return "no 30d count" if value is None else f"{value:,} uses/30d"


def render_digest(model: DigestModel) -> str:
    """
    Deterministic plain text. Same model in, same bytes out, no model call.

    Every trend line ends with `[#<row_id>]`. That suffix is the whole
    traceability mechanism at the text layer: an operator reading a claim on
    their phone can quote the id back, and a test can assert that no identifier
    appears in the body without its row id also appearing.
    """
    stamp = model.generated_at.astimezone(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        f"Research digest — {stamp}",
        f"Window: trailing {model.lookback_hours}h of staged signals",
        "",
        "TRENDS",
    ]

    if not model.trends:
        lines.append(
            f"  No trend signals staged in the last {model.lookback_hours}h. "
            "This is an explicit empty section, not a missing one — if it "
            "repeats, the ingest has stopped rather than the internet."
        )
    else:
        for entry in model.trends:
            lines.append(
                f"  [{entry.stage}] #{entry.identifier} on {entry.platform} — "
                f"{_format_ratio(entry.velocity_ratio)}, {_format_count(entry.uses_30d)} "
                f"[#{entry.row_id}]"
            )

    lines.append("")
    lines.append(
        f"{len(model.trends)} signal(s), every line traceable to a trend_signals row id."
    )
    return "\n".join(lines)


def deliver_digest(
    conn: Any,
    asset_id: int | None,
    notifier: Any,
    *,
    lookback_hours: int = DEFAULT_LOOKBACK_HOURS,
    now: dt.datetime | None = None,
) -> tuple[int, DigestModel]:
    """
    Build, render, persist to `research_findings`, and page. Returns (id, model).

    Persist BEFORE paging, deliberately. If the page fails -- Telegram down, the
    null notifier in a test subprocess -- the digest still exists in the database
    and can be re-read. The other order loses the artefact on any notification
    failure, and a research run whose only output was a message that never
    arrived produced nothing at all.

    `notifier` is a `connectors.ports.NotificationPort`; nothing here knows
    Telegram exists (D-21/D-28). `page` is called exactly once.
    """
    model = build_digest(conn, asset_id, lookback_hours=lookback_hours, now=now)
    body = render_digest(model)

    row = conn.execute(
        "INSERT INTO research_findings (asset_id, source_type, source_url, summary, tags) "
        "VALUES (%s, %s, %s, %s, %s) RETURNING id",
        (
            asset_id,
            SOURCE_TYPE,
            None,
            body,
            json.dumps(model.row_ids),
        ),
    ).fetchone()
    finding_id = row[0]

    log_event(
        conn,
        "research.digest_delivered",
        finding_id=finding_id,
        asset_id=asset_id,
        trend_count=len(model.trends),
        source_row_ids=model.row_ids,
        empty=not model.trends,
    )

    title = f"Research digest ({len(model.trends)} trend signal(s))"
    notifier.page(title, body, finding_id=finding_id)
    return finding_id, model
