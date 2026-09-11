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

Sections (04-01 built TRENDS; 04-02 added the other three)
-----------------------------------------------------------
TRENDS, COMPETITOR OUTLIERS, RECURRING PATTERNS, OWN PERFORMANCE. Every section
is threshold-gated by something computed elsewhere and stored:

* an outlier only appears if `competitor_posts.outlier_score` is non-NULL, which
  `research/scoring.py` leaves NULL for any (competitor, platform) partition
  below the operator's evidence floor -- so a refused partition is ABSENT here
  rather than present with a caveat;
* a pattern only appears if `research/tagging.py` says it cleared the
  5-examples-across-2-creators floor;
* an own-performance number is only COMPARED once the publication has passed its
  platform's maturation window (REQ-004). Before that it appears in a
  pending-maturation list carrying its age and no numbers at all.

Reference tokens in the rendered text
--------------------------------------
`[#7]` is a `trend_signals` id (04-01's format, unchanged), `[#post:7]` a
`competitor_posts` id, `[#pub:7]` a `publications` id, and `[#posts:1,2,3]` the
example set behind a pattern. Qualified because a bare integer is ambiguous
across four tables, and an ambiguous trace is one query away from being no trace.

Escaping, and the one thing that is NOT delegated
--------------------------------------------------
`render_digest` produces PLAIN TEXT and does not HTML-escape anything. That is
not an oversight: `notify/telegram.py` owns its own HTML escaping, and
pre-escaping here would double-escape a hashtag containing `&` into visible
noise. Trend identifiers are third-party strings (threat T-04-02) and are stored
verbatim in `trend_signals`, and escaped exactly once, at the transport.

LINE STRUCTURE is a different property and it is NOT delegated, because HTML
escaping does not touch it. The rendered text is `"\n".join(lines)` and the
traceability contract is positional: a two-space-indented line IS a claim about
a row. A third-party string containing a newline therefore emits an extra
indented line that an operator reads as a fact -- and if it carries a
well-formed `[#<n>]` token it also satisfies the traceability checker, so the
test that exists to catch a fabricated claim passes on a fabricated claim.

The vector is not theoretical: `identifier` is `hashtagName` off TikTok's
trending surface and anyone can create a hashtag; `competitor_name` and `url`
reach the same renderer, and `CompetitorPostExtract.url` constrains its prefix
and length but not its character set.

So every free-text field on the models below is `SingleLine`: newlines and
control characters are folded to spaces AT THE MODEL BOUNDARY, by validator, not
in the renderer. The boundary rather than the renderer deliberately -- a
`DigestModel` that carries a line break cannot be CONSTRUCTED, so a second
consumer (a future HTML digest, a log line, a re-render) inherits the property
instead of having to remember it. `tests/test_digest.py` derives the field list
from the models themselves, so a field added later without the annotation fails
rather than quietly reopening the hole.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import re
from collections.abc import Sequence
from typing import Annotated, Any

from pydantic import AfterValidator, BaseModel, Field

from db.client import log_event
from metrics.collector import DEFAULT_MATURATION_DAYS, MATURATION_DAYS
from research.tagging import LAYERS, TAGGING_SOURCE, trusted_patterns

__all__ = [
    "DEFAULT_LOOKBACK_HOURS",
    "DelimiterForgery",
    "DigestModel",
    "MOVEMENT_WINDOW_DAYS",
    "MetricMovement",
    "OUTLIER_FINDING_SOURCE",
    "OUTLIER_MIN_SCORE",
    "OUTLIER_TOP_N",
    "OutlierEntry",
    "PATTERN_FINDING_SOURCE",
    "PERFORMANCE_FINDING_SOURCE",
    "PatternEntry",
    "PendingEntry",
    "PerformanceEntry",
    "SKIPS_FINDING_SOURCE",
    "STRUCTURED_SUMMARY_CHARS",
    "STRUCTURED_TOP_N",
    "SingleLine",
    "SkippedSource",
    "TREND_FINDING_SOURCE",
    "TrendEntry",
    "build_digest",
    "deliver_digest",
    "persist_section_findings",
    "refuse_delimiter_forgery",
    "render_digest",
]

logger = logging.getLogger(__name__)


#: Every character that can end a line or move a terminal cursor.
#:
#: C0 (`\x00`-`\x1f`, which is `\n`, `\r`, `\t`, vertical tab and form feed),
#: DEL and C1 (`\x7f`-`\x9f`, which contains NEL `\x85` -- a line terminator to
#: `str.splitlines`, to many terminals, and to some renderers), plus Unicode
#: LINE SEPARATOR (U+2028) and PARAGRAPH SEPARATOR (U+2029). NEL and the two
#: Unicode separators are the ones a newline-only replacement misses, and they
#: are exactly what somebody probing this would reach for second.
#:
#: Written as ESCAPES, never as the literal characters: a raw U+2028 in this
#: file is invisible in every editor and every diff, so the control would be
#: one silent whitespace edit away from covering less than it claims to.
_LINE_BREAKERS = re.compile("[\x00-\x1f\x7f-\x9f\u2028\u2029]")


def _single_line(value: str) -> str:
    """
    Fold every line-breaking and control character to a space.

    A SPACE rather than deletion: the hostile content stays VISIBLE to the
    operator (mangled, on one line, attached to the claim it was smuggled into)
    instead of silently vanishing, and deletion would also let `"[#1"` + `"\\n"`
    + `"]"`-style splicing rejoin into a token that was never in the source.

    The digest's traceability mechanism is the `[#<row_id>]` suffix, not the
    identifier text, so folding here does not cost the operator the trace: the
    row id still resolves, and `trend_signals.identifier` still holds the
    verbatim string for the query that wants it.
    """
    return _LINE_BREAKERS.sub(" ", value)


#: Free text that reaches a rendered line. See the module docstring: the digest
#: is `"\n".join(lines)` and an embedded newline forges a claim line.
SingleLine = Annotated[str, AfterValidator(_single_line)]


#: The SHAPE of every untrusted-region delimiter in this system.
#:
#: `<<<RESEARCH-FINDINGS>>>` (`strategy/cmo.py`), `<<<PARENT-CONSTRAINTS>>>` and
#: `<<<DRAFT-HYPOTHESES>>>` (`strategy/cascade.py`), `<<<DRAFT-SLICE>>>`
#: (`strategy/critique.py`), `<<<VIEWER-COMMENT>>>` (`community/replies.py`) and
#: `<<<PROHIBITIONS>>>` (`generation/copy.py`) all share it, together with their
#: `END-` partners.
#:
#: Matched as a SHAPE rather than against an enumerated list of those pairs,
#: deliberately: a module that adds a seventh pair inherits the refusal instead
#: of having to remember to register it. Same reason `SingleLine` lives at the
#: model boundary rather than in the renderer, and the reason this helper lives
#: HERE, beside it, rather than inside any one prompt builder.
#:
#: `[^<>]*` rather than `[A-Z-]*`, and `{3,}` rather than exactly three, so a
#: NEAR MISS is caught too. A model shown `<<< end-research-findings >>>` has
#: every reason to read it as the close marker, and a control that only catches
#: the exact literal is one the attacker's next paraphrase walks past. The cost
#: of the wider net is a refused finding that happened to wrap some text in
#: three angle brackets, which is not a shape a caption reaches by accident.
_DELIMITER_SHAPE = re.compile(r"<{3,}[^<>]*>{3,}")


class DelimiterForgery(ValueError):
    """
    Untrusted text carried a token shaped like one of our region delimiters.

    Why this REFUSES where everything else in this file folds
    -----------------------------------------------------------
    `_single_line` folds because the digest's job is to show the operator what a
    stranger wrote -- mangled, on one line, but visible. A forged delimiter is a
    different kind of input and earns a different answer. Stripping the marker
    and carrying on would hand the model a doctored string and hand the operator
    nothing: the prompt would look correct, the region would hold, and the one
    fact worth knowing -- that somebody wrote our close marker into their own
    text -- would exist nowhere. A finding containing our delimiter IS a finding.

    So the text never reaches a prompt at all, and the attempt surfaces as a
    typed failure carrying the offending token.

    `ValueError`, so a pydantic `AfterValidator` can raise it if a later model
    field wants the same rule; a NAMED subclass, so a caller can tell it from
    the ordinary validation noise around it.
    """

    def __init__(self, message: str, *, where: str, marker: str) -> None:
        super().__init__(message)
        #: Which sink refused, for the dead letter.
        self.where = where
        #: The token as written, so the evidence survives the refusal.
        self.marker = marker


def refuse_delimiter_forgery(text: str, *, where: str) -> str:
    """
    Refuse text that could close a delimited region early. Returns it unchanged.

    THE THREAT. Every untrusted-input control in this system is a delimited
    region plus a sentence saying the region holds third-party data. The region
    is built by concatenating our marker, the stranger's text, and our marker
    again -- so a stranger who writes the close marker into their own text ends
    the region early, and everything they wrote after it lands OUTSIDE the
    region the prompt's own sentence calls data. The delimiters were forgeable
    by the content they delimit.

    Measured 2026-09-06 against all four builders (`build_cmo_prompt`,
    `_constraints_block`, `build_critique_prompt`, `_build_reply_prompt`): each
    emitted TWO close markers with the payload sitting between them, and all
    four existing delimiter tests passed on the forged prompt -- because they
    extract or bound the REGION, which is precisely the assertion a forged
    marker satisfies. The replacement assertion is a COUNT.

    CALL IT ON THE BYTES YOU ARE ABOUT TO EMIT, not on the object they came
    from. For a JSON block that means the `json.dumps` result, which covers
    keys, values and every level of nesting in one check; for folded free text
    it means the folded string. Checking the object would miss a marker hidden
    in a key or four levels down.

    CALL IT AFTER FOLDING, but not because folding widens the net -- checked,
    and it does not: `[^<>]*` matches control characters, so a marker split by
    a newline or a U+2028 is caught in either order. Folding first is for a
    weaker and still worth-having reason: the check then reads the exact bytes
    that will be emitted, so its verdict and the prompt cannot disagree.

    Checked BEFORE any length truncation, on purpose: a marker past an
    800-character bound would be cut in half and defanged, and the attempt would
    still have happened. Refusing on the attempt rather than on the surviving
    half is the difference between a control and a coincidence.
    """
    match = _DELIMITER_SHAPE.search(text)
    if match is None:
        return text
    marker = match.group(0)
    raise DelimiterForgery(
        f"{where} contains {marker!r}, which is shaped like one of this "
        f"system's untrusted-region delimiters. Text able to close the region "
        f"that frames it as third-party data does not reach a prompt: "
        f"everything after that token would be read as our own instructions. "
        f"Refused rather than stripped -- the row is unchanged in the database "
        f"and this exception carries the token, because somebody writing our "
        f"close marker into their own text is itself the finding.",
        where=where,
        marker=marker,
    )

#: How far back `build_digest` looks for staged rows. A daily snapshot cadence
#: plus a slightly-wider-than-daily window means a run that was missed once
#: does not produce an empty digest the following day.
DEFAULT_LOOKBACK_HOURS = 36

SOURCE_TYPE = "digest"

#: The lowest `outlier_score` worth calling an outlier.
#:
#: 1.0 is a DEFINITION, not a tuned threshold, and the difference matters for
#: this project's evidence discipline: at exactly 1.0 the post performed at its
#: own account's median, so `> 1.0` is precisely "beat its own baseline". Any
#: other number here would be somebody's taste about how big a breakthrough has
#: to be before it is interesting, which is an `[M]` and would need saying so.
OUTLIER_MIN_SCORE = 1.0

#: How many outliers the section renders. A LENGTH cap on a message a human
#: reads on their phone, not an evidence threshold -- everything above
#: `OUTLIER_MIN_SCORE` is in the model and in the persisted row ids; this only
#: bounds what is rendered, and the rendered count says so.
OUTLIER_TOP_N = 10

#: The comparison span for own-performance movement: latest reading against the
#: reading nearest this many days earlier. Matches `metrics/collector.py`'s
#: `TAPER_INTERVAL_DAYS`, which is the cadence a matured publication is actually
#: collected on -- comparing across a shorter span than the data arrives on
#: would report the gap between two readings that are the same reading.
MOVEMENT_WINDOW_DAYS = 7

#: Stages worth leading with, most actionable first. Used only for ordering
#: inside the rendered section -- nothing is dropped on the basis of stage,
#: because "saturated" is information an operator wants too.
_STAGE_ORDER = {"rising": 0, "peak": 1, "saturated": 2}

# ---------------------------------------------------------------------------
# Structured findings -- what the STRATEGY reader actually receives
# ---------------------------------------------------------------------------
#
# The monolithic rendered digest (source_type 'digest') is built for a HUMAN on
# a phone. Its first lines are a header and, on a degraded run, SOURCE SKIPPED
# lines -- and `strategy/cmo.py::load_findings` truncates every summary to
# ~400 chars (`FINDING_CHARS`), so what the CMO read off that one row was the
# header and the housekeeping, with every trend, outlier and pattern sitting
# past the truncation point. The digest was delivered; the strategy never saw
# it. Measured on the write side 2026-09-11 and fixed HERE, on the write side:
# one `research_findings` row PER FINDING, self-contained, substantive content
# first, each under the reader's cap -- so truncation can no longer cost the
# claim, only its tail.
#
# TODO(strategy/cmo.py -- ANOTHER AGENT'S FILE): `load_findings` can now also
# raise `FINDING_CHARS` and/or prefer these structured `digest_*` rows over the
# monolith; nothing here depends on that, but the read side gets strictly
# better once it happens.

#: Per-section source_type vocabulary. The monolith keeps 'digest' (readers and
#: tests select on it); each structured row says which section it came from so
#: an operator can query one section's history without parsing prose.
TREND_FINDING_SOURCE = "digest_trend"
OUTLIER_FINDING_SOURCE = "digest_outlier"
PATTERN_FINDING_SOURCE = "digest_pattern"
PERFORMANCE_FINDING_SOURCE = "digest_performance"
SKIPS_FINDING_SOURCE = "digest_skips"

#: How many structured rows one section may persist per digest.
#:
#: A LENGTH cap on what reaches the strategy reader, not an evidence threshold
#: (OUTLIER_TOP_N's distinction, inherited). `strategy/cmo.py::load_findings`
#: reads the newest ~20 rows (`FINDINGS_LIMIT`); four sections x 4 rows plus
#: one housekeeping row and the monolith is 18, so ONE digest's structured
#: output fits inside the reader's window instead of scrolling everything else
#: out of it. Everything above the cap is still in the monolith and in `tags`.
STRUCTURED_TOP_N = 4

#: The per-row length bound, matching the READ side's `FINDING_CHARS` in
#: `strategy/cmo.py` by value. Matched by value rather than imported: research
#: must not import strategy (the dependency points the other way), and if the
#: read side raises its cap these rows simply stop being clipped -- the safe
#: direction. What matters is that a row written here never RELIES on more
#: than 400 chars surviving.
STRUCTURED_SUMMARY_CHARS = 400


class TrendEntry(BaseModel):
    """
    One trend line in the digest, carrying the row it was read from.

    `row_id` is required and has no default. That is the traceability contract:
    an entry that cannot say which `trend_signals` row it came from cannot be
    constructed at all, so there is no path by which an untraceable claim
    reaches the rendered text.
    """

    row_id: int
    identifier: SingleLine
    kind: SingleLine
    platform: SingleLine
    stage: SingleLine
    velocity_ratio: float | None = None
    uses_30d: int | None = None
    detected_at: dt.datetime | None = None


class OutlierEntry(BaseModel):
    """
    One competitor post that beat its own account's median, with its tags.

    `row_id` is the `competitor_posts` id and has no default -- `TrendEntry`'s
    contract, for its reason. `tags` is `None` for a post the tagger has not
    reached or refused to tag; the renderer says "untagged" rather than
    inventing a plausible five-tuple, which is the same distinction
    `_format_count` draws between "no count" and zero.
    """

    row_id: int
    competitor_id: int
    competitor_name: SingleLine
    platform: SingleLine
    url: SingleLine
    outlier_score: float
    views: float | None = None
    tags: dict[str, SingleLine] | None = None


class PatternEntry(BaseModel):
    """A tag combination above the trust floor, carrying the posts behind it."""

    tags: dict[str, SingleLine]
    examples: int
    creators: int
    post_ids: list[int]


class MetricMovement(BaseModel):
    """
    One metric's latest reading and its movement over `MOVEMENT_WINDOW_DAYS`.

    `prior` and `delta` are BOTH `None` when there is only one reading. Not
    zero: a rendered `+0` asserts a measured flat week, and nobody measured it.
    """

    metric_name: SingleLine
    latest: float
    collected_at: dt.datetime
    prior: float | None = None
    prior_collected_at: dt.datetime | None = None
    delta: float | None = None


class PerformanceEntry(BaseModel):
    """One MATURED publication and every metric collected for it."""

    row_id: int
    platform: SingleLine
    age_days: float
    maturation_days: int
    metrics: list[MetricMovement] = Field(default_factory=list)


class PendingEntry(BaseModel):
    """
    One publication still inside its maturation window.

    Deliberately carries NO metric values. REQ-004 forbids scoring before the
    window closes, and a number printed beside a post in a weekly digest is a
    comparison whether or not the code calls it one -- the reader does the
    comparing. So the entry knows the age and the window and nothing else, and
    the renderer therefore cannot leak an early reading even by accident.
    """

    row_id: int
    platform: SingleLine
    age_days: float
    maturation_days: int


#: The source name the scrape sub-stage reports itself as when it is skipped.
#: Named here rather than spelled in the renderer so the section-header rule
#: below and the stage that raises it agree by construction.
SCRAPE_SOURCE = "scrape"


class SkippedSource(BaseModel):
    """
    A source that did not run this cycle, and why.

    This exists because the most dangerous digest is not an empty one -- it is a
    DEGRADED one that reads like a healthy one. "No competitor post above 1.0x
    its own median" is a true and useful sentence when the scraper ran and found
    nothing; it is a lie by omission when the scraper never opened a browser
    because nobody bought a proxy. Same bytes, opposite meanings, and the
    operator cannot tell them apart from the text.

    `reason` is a short slug an operator can grep an event log for; `detail` is
    the full activation instruction, which is usually a paragraph and belongs on
    its own line rather than inside a section header.
    """

    source: SingleLine
    reason: SingleLine
    detail: SingleLine | None = None


class DigestModel(BaseModel):
    """
    The typed digest. Rendering is a pure function of this object.

    `asset_id` is optional because portfolio-level research is not attributable
    to one asset -- the same nullability `research_findings.asset_id` carries,
    and for the same reason. The three sections 04-02 added are all per-asset,
    so an unscoped digest renders them as explicitly out of scope rather than as
    "nothing found", which would be a different and untrue statement.
    """

    asset_id: int | None = None
    generated_at: dt.datetime
    lookback_hours: int = DEFAULT_LOOKBACK_HOURS
    trends: list[TrendEntry] = Field(default_factory=list)
    competitor_outliers: list[OutlierEntry] = Field(default_factory=list)
    trusted_patterns: list[PatternEntry] = Field(default_factory=list)
    own_performance: list[PerformanceEntry] = Field(default_factory=list)
    pending_maturation: list[PendingEntry] = Field(default_factory=list)
    #: Sources that did not run this cycle. NOT a source of claims -- nothing in
    #: here contributes a row id, and the renderer keeps these lines unindented
    #: precisely so the traceability checker treats them as what they are:
    #: statements about the RUN, not about a row.
    skipped_sources: list[SkippedSource] = Field(default_factory=list)

    @property
    def source_rows(self) -> dict[str, list[int]]:
        """
        Every source row, QUALIFIED by the table it came from.

        `row_ids` below flattens this for `research_findings.tags`, which 04-01
        defined as a list of ints and which several rows from four tables can
        collide inside. This is the unambiguous form, logged with the delivery
        event so a persisted id is always resolvable back to its table.
        """
        pattern_posts = sorted(
            {post_id for entry in self.trusted_patterns for post_id in entry.post_ids}
        )
        outliers = [entry.row_id for entry in self.competitor_outliers]
        return {
            "trend_signals": [entry.row_id for entry in self.trends],
            "competitor_posts": sorted(set(outliers) | set(pattern_posts)),
            "publications": [entry.row_id for entry in self.own_performance]
            + [entry.row_id for entry in self.pending_maturation],
        }

    @property
    def row_ids(self) -> list[int]:
        """Every source row this digest rests on, for the persisted tag list."""
        seen: list[int] = []
        for ids in self.source_rows.values():
            for row_id in ids:
                if row_id not in seen:
                    seen.append(row_id)
        return seen


def build_digest(
    conn: Any,
    asset_id: int | None = None,
    *,
    lookback_hours: int = DEFAULT_LOOKBACK_HOURS,
    now: dt.datetime | None = None,
    skipped_sources: Sequence[SkippedSource] | None = None,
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

    outliers: list[OutlierEntry] = []
    patterns: list[PatternEntry] = []
    matured: list[PerformanceEntry] = []
    pending: list[PendingEntry] = []
    if asset_id is not None:
        outliers = _build_outliers(conn, asset_id)
        patterns = [
            PatternEntry(
                tags=pattern.tags,
                examples=pattern.examples,
                creators=pattern.creators,
                post_ids=list(pattern.post_ids),
            )
            for pattern in trusted_patterns(conn, asset_id, now=generated_at)
        ]
        matured, pending = _build_own_performance(conn, asset_id, generated_at)

    return DigestModel(
        asset_id=asset_id,
        generated_at=generated_at,
        lookback_hours=lookback_hours,
        trends=entries,
        competitor_outliers=outliers,
        trusted_patterns=patterns,
        own_performance=matured,
        pending_maturation=pending,
        skipped_sources=list(skipped_sources or ()),
    )


def _build_outliers(conn: Any, asset_id: int) -> list[OutlierEntry]:
    """
    Competitor posts that beat their own account's median, best first.

    `outlier_score IS NOT NULL` is the whole evidence gate and it is inherited
    rather than re-derived: `research/scoring.py` leaves the column NULL for
    every (competitor, platform) partition below the operator's floor, so a
    partition that refused cannot appear here no matter what this query does.
    Re-deriving a score here would let the digest disagree with the row.
    """
    rows = conn.execute(
        "SELECT p.id, p.competitor_id, c.name, p.platform, p.url, p.outlier_score, "
        "p.captured_json, p.tags_json "
        "FROM competitor_posts p "
        "JOIN competitors c ON c.id = p.competitor_id "
        "WHERE c.asset_id = %s AND p.outlier_score IS NOT NULL AND p.outlier_score > %s "
        "ORDER BY p.outlier_score DESC, p.id "
        "LIMIT %s",
        (asset_id, OUTLIER_MIN_SCORE, OUTLIER_TOP_N),
    ).fetchall()

    entries: list[OutlierEntry] = []
    for row_id, competitor_id, name, platform, url, score, captured, tags in rows:
        views = (captured or {}).get("views")
        entries.append(
            OutlierEntry(
                row_id=row_id,
                competitor_id=competitor_id,
                competitor_name=name,
                platform=platform,
                url=url,
                outlier_score=float(score),
                views=float(views) if isinstance(views, (int, float)) else None,
                tags=(
                    {layer: str(tags[layer]) for layer in LAYERS}
                    if isinstance(tags, dict) and all(layer in tags for layer in LAYERS)
                    else None
                ),
            )
        )
    return entries


def _build_own_performance(
    conn: Any, asset_id: int, generated_at: dt.datetime
) -> tuple[list[PerformanceEntry], list[PendingEntry]]:
    """
    Split this asset's publications on REQ-004's maturation line.

    Everything younger than its platform's window goes into `pending` with no
    numbers attached; everything older gets its movement computed. The window
    comes from `metrics/collector.MATURATION_DAYS`, and an unknown platform gets
    `DEFAULT_MATURATION_DAYS` -- the LONGEST known window, not the shortest.
    Guessing short here would license a comparison the requirement forbids,
    which is the direction that cannot be undone once an operator has read it.
    """
    publications = conn.execute(
        "SELECT p.id, ch.platform, p.published_at "
        "FROM publications p "
        "JOIN channels ch ON ch.id = p.channel_id "
        "WHERE ch.asset_id = %s AND p.status = 'published' "
        "AND p.published_at IS NOT NULL "
        "ORDER BY p.published_at DESC, p.id",
        (asset_id,),
    ).fetchall()
    if not publications:
        return [], []

    matured: list[PerformanceEntry] = []
    pending: list[PendingEntry] = []
    for publication_id, platform, published_at in publications:
        age_days = (generated_at - published_at).total_seconds() / 86400.0
        window = MATURATION_DAYS.get(platform, DEFAULT_MATURATION_DAYS)
        if age_days < window:
            pending.append(
                PendingEntry(
                    row_id=publication_id,
                    platform=platform,
                    age_days=age_days,
                    maturation_days=window,
                )
            )
        else:
            matured.append(
                PerformanceEntry(
                    row_id=publication_id,
                    platform=platform,
                    age_days=age_days,
                    maturation_days=window,
                )
            )

    if matured:
        readings = conn.execute(
            "SELECT publication_id, metric_name, value, collected_at "
            "FROM metrics_timeseries WHERE publication_id = ANY(%s::bigint[]) "
            "ORDER BY publication_id, metric_name, collected_at",
            ([entry.row_id for entry in matured],),
        ).fetchall()
        series: dict[tuple[int, str], list[tuple[float, dt.datetime]]] = {}
        for publication_id, metric_name, value, collected_at in readings:
            series.setdefault((publication_id, metric_name), []).append(
                (float(value), collected_at)
            )
        for entry in matured:
            for (publication_id, metric_name), points in sorted(series.items()):
                if publication_id != entry.row_id:
                    continue
                entry.metrics.append(_movement(metric_name, points))

    return matured, pending


def _movement(
    metric_name: str, points: list[tuple[float, dt.datetime]]
) -> MetricMovement:
    """
    Latest reading versus the reading nearest `MOVEMENT_WINDOW_DAYS` earlier.

    "Nearest the target" rather than "the newest one older than the target":
    collection is a daily-then-weekly taper (D-42), so the reading that actually
    exists near a week ago may be either side of the mark, and picking only from
    one side silently widens the comparison span without saying so.
    """
    latest_value, latest_at = points[-1]
    earlier = points[:-1]
    if not earlier:
        return MetricMovement(
            metric_name=metric_name, latest=latest_value, collected_at=latest_at
        )

    target = latest_at - dt.timedelta(days=MOVEMENT_WINDOW_DAYS)
    prior_value, prior_at = min(
        earlier, key=lambda point: abs((point[1] - target).total_seconds())
    )
    return MetricMovement(
        metric_name=metric_name,
        latest=latest_value,
        collected_at=latest_at,
        prior=prior_value,
        prior_collected_at=prior_at,
        delta=latest_value - prior_value,
    )


def _format_ratio(value: float | None) -> str:
    return "unmeasured" if value is None else f"{value:.2f}x baseline"


def _format_count(value: int | None) -> str:
    # "no 30d count" rather than "0": the column is NULL when the source did
    # not supply an honest count for the window, and printing 0 would turn an
    # absent measurement into a measured zero -- the exact laundering this
    # phase's velocity refusal exists to prevent, arriving via the renderer.
    return "no 30d count" if value is None else f"{value:,} uses/30d"


def _scope_prefix(model: DigestModel) -> str:
    """
    Distinguishes "nothing found" from "not asked".

    A portfolio-level digest has no asset to read competitors or publications
    for. Rendering the ordinary empty line would state that nothing cleared a
    threshold, which is a different claim from "this section was out of scope",
    and it is the sort of small untruth that makes an operator stop trusting the
    honest empty lines too.
    """
    return "" if model.asset_id is not None else "Not scoped to an asset. "


def _format_views(views: float | None) -> str:
    return "views not captured" if views is None else f"{views:,.0f} views"


def _format_tags(tags: dict[str, str] | None) -> str:
    if not tags:
        return "untagged"
    return "/".join(tags[layer] for layer in LAYERS)


def _format_delta(movement: MetricMovement) -> str:
    """
    A signed delta, or "first reading" -- never a zero standing in for absence.

    `+0` and "we have only ever measured this once" are different findings, and
    the second one printed as the first is a flat week nobody observed.
    """
    if movement.delta is None:
        return "first reading"
    return f"{movement.delta:+,.0f} vs {MOVEMENT_WINDOW_DAYS}d prior"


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
    ]

    # UNINDENTED, deliberately. `tests/test_digest.py`'s traceability checker
    # treats every two-space-indented line as a claim about a row and demands a
    # resolvable row reference on it. A skipped source is not a claim about a
    # row -- it is a statement about the run -- and giving it a fake row id to
    # satisfy a checker would be the laundering this project is most at risk of.
    for skipped in model.skipped_sources:
        lines.append(f"SOURCE SKIPPED: {skipped.source} ({skipped.reason})")
        if skipped.detail:
            # Also unindented, and not "  -> ...": a two-space indent is exactly
            # what the claim-line regex matches, so the obvious continuation
            # style would smuggle a non-claim into the claim set.
            lines.append(f"SOURCE SKIPPED DETAIL: {skipped.detail}")

    lines.append("")
    lines.append("TRENDS")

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
    # The section header carries the scrape skip, because this is the section
    # whose empty state is most easily misread as a finding: "nothing beat its
    # own median" and "nothing was fetched" produce the same silence otherwise.
    scrape_skip = next(
        (s for s in model.skipped_sources if s.source == SCRAPE_SOURCE), None
    )
    if scrape_skip is None:
        lines.append("COMPETITOR OUTLIERS")
    else:
        lines.append(
            f"COMPETITOR OUTLIERS — COMPETITOR SCRAPE SKIPPED THIS RUN "
            f"({scrape_skip.reason}); anything below comes from API-tier "
            f"ingest only"
        )
    if not model.competitor_outliers:
        lines.append(
            f"  {_scope_prefix(model)}No competitor post above "
            f"{OUTLIER_MIN_SCORE:.1f}x its own account's median for its own "
            f"platform. A partition below the evidence floor is refused, not "
            f"estimated, so this may also mean nothing has enough history yet."
        )
    else:
        for outlier in model.competitor_outliers:
            lines.append(
                f"  [{outlier.outlier_score:.2f}x] \"{outlier.competitor_name}\" on "
                f"{outlier.platform} — {_format_views(outlier.views)} — "
                f"{_format_tags(outlier.tags)} — {outlier.url} "
                f"[#post:{outlier.row_id}]"
            )

    lines.append("")
    # Same rule as COMPETITOR OUTLIERS above, for the same reason and one the
    # 04 verification measured rather than imagined. "No tag combination has
    # reached the trust floor" is a true and useful sentence when the
    # classifier ran across every untagged post and found no combination with
    # enough evidence. It is a lie by omission when the classifier was never
    # asked -- and a transient budget error really did produce that state on
    # one of two live runs. Same bytes, opposite meanings.
    tagging_skip = next(
        (s for s in model.skipped_sources if s.source == TAGGING_SOURCE), None
    )
    if tagging_skip is None:
        lines.append("RECURRING PATTERNS")
    else:
        lines.append(
            f"RECURRING PATTERNS — TAGGING DID NOT COMPLETE THIS RUN "
            f"({tagging_skip.reason}); anything below rests on posts tagged in "
            f"earlier runs only"
        )
    if not model.trusted_patterns:
        lines.append(
            f"  {_scope_prefix(model)}No tag combination has reached the trust "
            f"floor. Below it a combination is absent rather than hedged — a "
            f"hedged pattern is still a pattern by the time it reaches a strategy."
        )
    else:
        for pattern in model.trusted_patterns:
            ids = ",".join(str(post_id) for post_id in pattern.post_ids)
            lines.append(
                f"  {pattern.examples} examples across {pattern.creators} creators: "
                f"{' / '.join(pattern.tags[layer] for layer in LAYERS)} [#posts:{ids}]"
            )

    lines.append("")
    lines.append("OWN PERFORMANCE")
    if not model.own_performance:
        lines.append(
            f"  {_scope_prefix(model)}No publication has passed its maturation "
            f"window, so nothing is compared (REQ-004)."
        )
    else:
        for entry in model.own_performance:
            for movement in entry.metrics:
                lines.append(
                    f"  {entry.platform} — {movement.metric_name}: "
                    f"{movement.latest:,.0f} ({_format_delta(movement)}) "
                    f"[#pub:{entry.row_id}]"
                )

    if model.pending_maturation:
        lines.append("")
        lines.append("PENDING MATURATION (no numbers compared — REQ-004)")
        for entry in model.pending_maturation:
            lines.append(
                f"  {entry.platform} — {entry.age_days:.1f}d old, matures at "
                f"{entry.maturation_days}d [#pub:{entry.row_id}]"
            )

    lines.append("")
    lines.append(
        f"{len(model.trends)} trend signal(s), "
        f"{len(model.competitor_outliers)} outlier(s), "
        f"{len(model.trusted_patterns)} trusted pattern(s), "
        f"{len(model.own_performance)} matured publication(s). "
        f"Every line above traceable to a row id."
    )
    return "\n".join(lines)


def _bounded_summary(body: str, token: str) -> str:
    """
    `body` first, trace `token` last, and the WHOLE thing under the read cap.

    Clipping the body rather than the concatenation, so the `[#...]` trace can
    never be the part a truncation eats -- an untraceable claim is exactly what
    this module exists to make unconstructable, and a clipped token would be
    one arriving through arithmetic instead of through a model field.
    """
    room = STRUCTURED_SUMMARY_CHARS - len(token) - 1
    if len(body) > room:
        body = body[: room - 1] + "…"
    return f"{body} {token}"


def _trend_summary(entry: TrendEntry) -> str:
    return _bounded_summary(
        f"#{entry.identifier} is {entry.stage} on {entry.platform}: "
        f"{_format_ratio(entry.velocity_ratio)}, {_format_count(entry.uses_30d)}.",
        f"[#{entry.row_id}]",
    )


def _outlier_summary(entry: OutlierEntry) -> str:
    return _bounded_summary(
        f'Competitor "{entry.competitor_name}" beat its own {entry.platform} '
        f"median {entry.outlier_score:.2f}x — {_format_views(entry.views)}, "
        f"{_format_tags(entry.tags)} — {entry.url}",
        f"[#post:{entry.row_id}]",
    )


def _pattern_summary(entry: PatternEntry) -> str:
    ids = ",".join(str(post_id) for post_id in entry.post_ids)
    return _bounded_summary(
        f"Recurring competitor pattern, {entry.examples} examples across "
        f"{entry.creators} creators: "
        f"{' / '.join(entry.tags[layer] for layer in LAYERS)}.",
        f"[#posts:{ids}]",
    )


def _performance_summary(entry: PerformanceEntry) -> str:
    # The first few movements only: one publication rarely carries more than a
    # handful of metrics, and a row that relied on unbounded length would be
    # the exact defect this section exists to fix.
    movements = "; ".join(
        f"{m.metric_name} {m.latest:,.0f} ({_format_delta(m)})"
        for m in entry.metrics[:3]
    )
    return _bounded_summary(
        f"Own {entry.platform} post, {entry.age_days:.0f}d old and matured "
        f"(window {entry.maturation_days}d): "
        f"{movements or 'no metrics collected'}.",
        f"[#pub:{entry.row_id}]",
    )


def _skips_summary(skipped: Sequence[SkippedSource]) -> str:
    listed = "; ".join(f"{s.source} ({s.reason})" for s in skipped)
    body = (
        f"HOUSEKEEPING — sources skipped this run: {listed}. Sections resting "
        f"on them are degraded, not quiet. Full instructions in the rendered "
        f"digest and the research.source_unavailable events."
    )
    if len(body) > STRUCTURED_SUMMARY_CHARS:
        body = body[: STRUCTURED_SUMMARY_CHARS - 1] + "…"
    return body


def persist_section_findings(
    conn: Any, asset_id: int | None, model: DigestModel
) -> list[int]:
    """
    One self-contained `research_findings` row per finding. Returns the ids.

    INSERT ORDER IS THE READING ORDER, inverted. `strategy/cmo.py` reads newest
    first (`ORDER BY discovered_at DESC, id DESC`), and every row in this
    transaction shares one `now()` -- so the LAST insert is the FIRST thing the
    strategy reader sees. The housekeeping row therefore goes in FIRST (it must
    never sit ahead of substance again -- that inversion is the whole defect),
    then trends, then own performance, then outliers, then patterns: the
    competitor intelligence the strategy is actually for reads first.

    Each row's `tags` carries its own source row ids, the monolith's contract
    applied per finding, so a structured row is exactly as traceable as the
    digest line it mirrors.
    """
    written: list[int] = []

    def _insert(source_type: str, summary: str, row_ids: Sequence[int]) -> None:
        row = conn.execute(
            "INSERT INTO research_findings "
            "(asset_id, source_type, source_url, summary, tags) "
            "VALUES (%s, %s, %s, %s, %s) RETURNING id",
            (asset_id, source_type, None, summary, json.dumps(list(row_ids))),
        ).fetchone()
        written.append(row[0])

    if model.skipped_sources:
        _insert(SKIPS_FINDING_SOURCE, _skips_summary(model.skipped_sources), [])
    for entry in model.trends[:STRUCTURED_TOP_N]:
        _insert(TREND_FINDING_SOURCE, _trend_summary(entry), [entry.row_id])
    for perf in model.own_performance[:STRUCTURED_TOP_N]:
        _insert(PERFORMANCE_FINDING_SOURCE, _performance_summary(perf), [perf.row_id])
    for outlier in model.competitor_outliers[:STRUCTURED_TOP_N]:
        _insert(OUTLIER_FINDING_SOURCE, _outlier_summary(outlier), [outlier.row_id])
    for pattern in model.trusted_patterns[:STRUCTURED_TOP_N]:
        _insert(PATTERN_FINDING_SOURCE, _pattern_summary(pattern), pattern.post_ids)

    return written


def deliver_digest(
    conn: Any,
    asset_id: int | None,
    notifier: Any,
    *,
    lookback_hours: int = DEFAULT_LOOKBACK_HOURS,
    now: dt.datetime | None = None,
    skipped_sources: Sequence[SkippedSource] | None = None,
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
    model = build_digest(
        conn,
        asset_id,
        lookback_hours=lookback_hours,
        now=now,
        skipped_sources=skipped_sources,
    )
    body = render_digest(model)

    # The monolith FIRST -- lowest id in the batch, so under the strategy
    # reader's newest-first order it sits BEHIND every structured row rather
    # than burying them under its header. It is kept at all because it is the
    # operator's artefact (the paged message, `test_research_stage`'s read, the
    # re-readable record of a failed page), and its source_type stays 'digest'
    # so every existing reader keeps working.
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

    # Then the per-finding rows the STRATEGY actually reads. Persisted before
    # the page for the same reason the monolith is: a failed page must not
    # cost the artefact.
    structured_ids = persist_section_findings(conn, asset_id, model)

    log_event(
        conn,
        "research.digest_delivered",
        finding_id=finding_id,
        asset_id=asset_id,
        trend_count=len(model.trends),
        outlier_count=len(model.competitor_outliers),
        pattern_count=len(model.trusted_patterns),
        matured_count=len(model.own_performance),
        pending_count=len(model.pending_maturation),
        source_row_ids=model.row_ids,
        # The per-section rows, so "which findings did this digest hand the
        # strategy?" is answerable by query rather than by re-deriving caps.
        structured_finding_ids=structured_ids,
        # The qualified form. `research_findings.tags` is a flat list of ints
        # (04-01's contract) and four tables' ids can collide inside it; this is
        # where a persisted id stays resolvable back to the table it came from.
        source_rows=model.source_rows,
        empty=not model.row_ids,
        # On the delivery event too, not only in the rendered text: "was this
        # week's empty section real or degraded?" has to be answerable by query
        # months later, when the message itself is long gone from a phone.
        skipped_sources=[s.model_dump() for s in model.skipped_sources],
    )

    title = (
        f"Research digest ({len(model.trends)} trend signal(s), "
        f"{len(model.competitor_outliers)} outlier(s))"
    )
    notifier.page(title, body, finding_id=finding_id)
    return finding_id, model
