"""
CONSTRUCTED inputs for the strategy cascade. Not Phase 4 output.

Read this paragraph before using anything below in an argument about what the
system can do. Every `research_findings` and `trend_signals` row here was
written by hand, in this file, to give the cascade something shaped like
research to read. **Phase 4 cannot produce real findings today** -- 04-VERIFICATION
records why: `competitor_median_min_n` ships null so outlier scoring refuses,
the REQ-017 selector canary is unreachable because `run_scrape` returns before
it, and live scraping needs a residential proxy nobody has bought. The one
genuinely live source is Creative Center trend data.

So a test built on this seed proves the cascade MECHANISM -- that findings
become a portfolio strategy, that constraints propagate down the levels, that a
tactic and a populated calendar come out the other end. It proves NOTHING about
how the cascade behaves on real research, because it has never seen any. 05-05
runs the degraded-live cycle and keeps that distinction explicit; nothing here
may be quoted as evidence about live research behaviour.

The findings are written in the shape `research/digest.py` produces -- a
`source_type`, a one-line `summary`, a `confidence` -- so the CMO prompt this
seed feeds is the same prompt real findings would produce, and a divergence
between the two would show up as a prompt-shape change rather than hiding.

`days_ago` rather than timestamps, matching `tests/seeded_research.py`: the seed
stays stable in a diff and relative to whatever `now` a test pins.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import re
from typing import Any, Sequence

#: The `now` the `days_ago` offsets are measured back from. Pinned so a test
#: asserting a window boundary asserts the same thing on every machine.
SEED_NOW = dt.datetime(2026, 9, 4, 12, 0, 0, tzinfo=dt.timezone.utc)

ASSET = {
    "slug": "seeded-strategy-asset",
    "name": "Seeded Strategy Asset",
    "vertical": "hobby",
    "status": "active",
}

CHANNEL = {
    "platform": "tiktok",
    "handle": "@seeded_strategy_asset",
    "follower_tier": "nano",
    "autonomy_level": "gated",
    "status": "active",
}

#: Findings the CMO reads. CONSTRUCTED -- see the module docstring.
#:
#: Deliberately mixed in confidence and deliberately not unanimous: a seed where
#: every finding points the same way would let a cascade that ignores its inputs
#: entirely produce an answer that looks responsive to them.
FINDINGS: tuple[dict[str, Any], ...] = (
    {
        "source_type": "trend",
        "summary": (
            "Short vertical clips under 20 seconds account for most of the "
            "rising sounds observed on this platform this week."
        ),
        "confidence": 0.7,
        "days_ago": 1,
    },
    {
        "source_type": "competitor_outlier",
        "summary": (
            "Two competitors' best-performing posts opened on a direct "
            "question rather than a claim."
        ),
        "confidence": 0.5,
        "days_ago": 2,
    },
    {
        "source_type": "own_performance",
        "summary": (
            "Our matured posts skew toward long explanatory formats and sit "
            "below the channel median."
        ),
        "confidence": 0.6,
        "days_ago": 3,
    },
    {
        "source_type": "pattern",
        "summary": (
            "Behind-the-scenes topics recur across the tagged competitor set, "
            "but the sample is small and the pattern is a hypothesis, not a "
            "rule."
        ),
        "confidence": 0.3,
        "days_ago": 5,
    },
)

#: One trend signal, so the seed exercises the table the digest also writes.
TRENDS: tuple[dict[str, Any], ...] = (
    {
        "platform": "tiktok",
        "kind": "hashtag",
        "identifier": "seededtrend",
        "uses_48h": 4200,
        "uses_30d": 51000,
        "velocity_ratio": 2.4,
        "stage": "rising",
        "days_ago": 1,
    },
)


@dataclasses.dataclass(frozen=True)
class SeededStrategy:
    """Row ids the seed created."""

    asset_id: int
    channel_id: int
    finding_ids: tuple[int, ...]
    trend_ids: tuple[int, ...]
    now: dt.datetime


def seed_strategy_inputs(
    conn: Any, *, now: dt.datetime | None = None, with_findings: bool = True
) -> SeededStrategy:
    """
    Insert the asset, its one channel, and the constructed research rows.

    Assumes the caller has already truncated (`clean_b5_tables`); it does not
    clean up after itself, matching the suite's before-not-after rule.

    `with_findings=False` seeds the asset and channel only, for the test that
    asserts the CMO prompt SAYS there were no findings rather than quietly
    producing a strategy that reads like it had some.
    """
    now = now or SEED_NOW

    asset_id = conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES (%s, %s, %s, %s) RETURNING id",
        (ASSET["slug"], ASSET["name"], ASSET["vertical"], ASSET["status"]),
    ).fetchone()[0]

    channel_id = conn.execute(
        "INSERT INTO channels "
        "(asset_id, platform, handle, follower_tier, autonomy_level, status) "
        "VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
        (
            asset_id,
            CHANNEL["platform"],
            CHANNEL["handle"],
            CHANNEL["follower_tier"],
            CHANNEL["autonomy_level"],
            CHANNEL["status"],
        ),
    ).fetchone()[0]

    finding_ids: list[int] = []
    trend_ids: list[int] = []

    if with_findings:
        for finding in FINDINGS:
            finding_ids.append(
                int(
                    conn.execute(
                        "INSERT INTO research_findings "
                        "(asset_id, source_type, summary, tags, confidence, "
                        " discovered_at) "
                        "VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
                        (
                            asset_id,
                            finding["source_type"],
                            finding["summary"],
                            json.dumps(["seeded"]),
                            finding["confidence"],
                            now - dt.timedelta(days=finding["days_ago"]),
                        ),
                    ).fetchone()[0]
                )
            )
        for trend in TRENDS:
            trend_ids.append(
                int(
                    conn.execute(
                        "INSERT INTO trend_signals "
                        "(platform, kind, identifier, uses_48h, uses_30d, "
                        " velocity_ratio, stage, detected_at) "
                        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
                        (
                            trend["platform"],
                            trend["kind"],
                            trend["identifier"],
                            trend["uses_48h"],
                            trend["uses_30d"],
                            trend["velocity_ratio"],
                            trend["stage"],
                            now - dt.timedelta(days=trend["days_ago"]),
                        ),
                    ).fetchone()[0]
                )
            )

    return SeededStrategy(
        asset_id=int(asset_id),
        channel_id=int(channel_id),
        finding_ids=tuple(finding_ids),
        trend_ids=tuple(trend_ids),
        now=now,
    )


# ---------------------------------------------------------------------------
# Model-output doubles
# ---------------------------------------------------------------------------
#
# These are the payloads the fake `query_fn`/`call_fn` return. They are the
# SHAPE a live model must produce, and they are checked against the real schema
# by every test that uses them -- a double that could not survive
# `StrategyOutput` would prove nothing about a live call that has to.

VOCABULARY = {
    "hook_type": ["question", "statement", "stat"],
    "format": ["talking_head", "b_roll", "screen_capture"],
    "topic_cluster": ["howto", "behind_the_scenes"],
    "cta_type": ["follow", "comment"],
    "length_bucket": ["short", "medium"],
    "time_block": ["morning", "midday", "evening"],
    # Every format declares its generation lane. Deliberately NOT all one
    # value: a double where every format is `video` would let the allocator
    # collapse back to a constant and still pass, which is the defect this
    # field exists to stop (all seven items of the first real calendar came out
    # `video`, five of them wrongly).
    "format_lanes": {
        "talking_head": "video",
        "b_roll": "video",
        "screen_capture": "image",
    },
}


def hypothesis(
    *,
    claim: str = "Question hooks lift this channel's median post above baseline.",
    target_kpi: str = "percentile_rank",
    direction: str = "increase",
    threshold: float = 0.6,
    window: int = 30,
    baseline: str = "channel:tiktok:trailing-90d",
) -> dict[str, Any]:
    return {
        "claim": claim,
        "target_kpi": target_kpi,
        "predicted_direction": direction,
        "threshold": threshold,
        "evaluation_window_days": window,
        "baseline_ref": baseline,
    }


#: Pulls the `[#id]` tokens `build_cmo_prompt` writes beside each finding.
#:
#: Used by `SchemaRoutedQuery` so the double CITES what it was shown, which is
#: what a live model is asked to do. The default for the positional payloads
#: below is EMPTY instead: a test that needs an activated strategy has to say
#: which findings it is resting on, because `evidence_refs` is now the citation
#: and not the transcript (05-REVIEW WR-02).
_FINDING_ID_RE = re.compile(r"\[#(\d+)\]")


def portfolio_payload(cited: Sequence[int] = ()) -> dict[str, Any]:
    return {
        "constraints": {
            "posts_per_week": 10,
            "primary_platform": "tiktok",
            "topic_priorities": ["howto", "behind_the_scenes"],
        },
        "cited_finding_ids": list(cited),
        "hypotheses": [hypothesis()],
        "narrative": "Constructed portfolio strategy for the cascade tracer.",
    }


def asset_payload() -> dict[str, Any]:
    return {
        "constraints": {
            "posts_per_week": 10,
            "primary_platform": "tiktok",
            "topic_priorities": ["howto"],
        },
        "hypotheses": [hypothesis(target_kpi="breakout_rate", threshold=0.1)],
    }


def channel_payload(posts_per_week: int = 10) -> dict[str, Any]:
    return {
        "constraints": {
            "posts_per_week": posts_per_week,
            "primary_platform": "tiktok",
            "vocabulary": VOCABULARY,
            # Phase 6.1: the channel level's experiment predicate, REQUIRED by
            # `ChannelStrategyOutput` -- a channel payload without one no
            # longer validates at the cascade, which is Criterion 1's whole
            # point. The value is drawn FROM `VOCABULARY["hook_type"]`
            # deliberately (Pitfall 3): a predicate outside the declared
            # vocabulary could never match a `content_attributes` row and is
            # itself refused by the schema.
            "content_attributes": {"hook_type": "question"},
        },
        "hypotheses": [hypothesis()],
    }


def tactic_payload(owner: str = "copywriter") -> dict[str, Any]:
    return {
        "owner_agent": owner,
        "description": "Open on a question naming the viewer's problem.",
        "target_kpi": "percentile_rank",
        "mechanism": "Every caption's first clause is an interrogative.",
        "eval_window_days": 30,
    }


def verdict_payload(
    approves: bool = True, *, role: str = "growth_analytics"
) -> dict[str, Any]:
    """
    One critic's scripted verdict.

    `role` exists because 05-04 fans the critique out to five specialists, each
    reviewing its own domain slice, and a verdict's `agent_role` is checked
    against the role that was ASKED -- a scripted answer signed by the wrong
    specialist is recorded as a failure, not as a verdict, which is exactly
    what a live model getting it wrong would produce.
    """
    return {
        "agent_role": role,
        "approves": approves,
        "conflicts": [] if approves else ["percentile_rank needs 90d of history"],
    }


def narrative_only_payload() -> dict[str, Any]:
    """
    What REQ-011 exists to refuse: polished prose, no disconfirmable claim.

    Constraints are present and plausible, so the refusal cannot be attributed
    to a missing constraints object -- the ONLY thing wrong with this payload is
    that it has nothing anybody could prove wrong.
    """
    return {
        "constraints": {"posts_per_week": 10, "primary_platform": "tiktok"},
        "hypotheses": [],
        "narrative": (
            "This month we will lean into authentic storytelling, double down "
            "on what is working, and build a distinctive voice that resonates "
            "with the community across every surface we touch."
        ),
    }


# ---------------------------------------------------------------------------
# The schema-routed transport double
# ---------------------------------------------------------------------------
#
# It lives beside the payload builders rather than in a test module because two
# files now need it, and a second copy would drift from the payloads it is made
# of -- which are all in this file. 05-04 built it in
# `tests/test_strategy_stage_full.py` for the resume question; 05-05 needed it
# for a structurally identical one and moved it here rather than copying it.


class SchemaRoutedQuery:
    """
    A transport double that answers by WHAT WAS ASKED, not by call position.

    A positional script (`RecordingQuery` over a fixed list) is right for
    asserting a call ORDER and wrong whenever the SHAPE of the run is what a
    mutation changes. The moment a stage repeats or disappears, the positional
    answers slide by one and the run dead-letters -- so the test goes red on the
    run's STATUS rather than on the claim it exists to make. That is a test
    noticing a mutation without NAMING it, and this project has now measured the
    same failure twice:

      * 05-04, resume. Disabling the completed-stage skip turned two tests red
        on `StageClaimFailed` and on `'failed' != 'completed'`. The invocation
        count -- the operative claim -- never ran.
      * 05-05, the critique stage. Removing it from `STAGE_NAMES` turned seven
        tests red, every one of them on the run status, because the five verdict
        answers were then consumed by the four tactic calls. The
        five-verdicts assertion never ran.

    This routes on the JSON-schema title in the options and, for the two
    per-role schemas, on which charter the options carry. A run whose shape
    changed still gets correct answers and SUCCEEDS, leaving the assertion about
    the shape as the only thing left that can notice.
    """

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def __call__(self, *, prompt, options=None, **kwargs):
        # Imported inside the call rather than at module scope: this file is a
        # SEED module that `tests/conftest.py`-level collection imports early,
        # and `tests.agent_fakes` pulls in the SDK message types.
        from agents.roster import critic_roles, tactic_roles
        from tests.agent_fakes import success_stream

        self.calls.append({"prompt": prompt, "options": options})
        schema = (getattr(options, "output_format", None) or {}).get("schema", {})
        title = schema.get("title")
        charter = getattr(options, "system_prompt", "") or ""

        if title == "ChannelStrategyOutput":
            # The channel level asks for its own subtype since Phase 6.1 (the
            # content-attribute predicate is required there and nowhere else),
            # so the route is the schema title rather than a prompt sniff.
            payload = channel_payload()
        elif title == "StrategyOutput":
            payload = (
                channel_payload()
                if "vocabulary" in prompt
                else (
                    asset_payload()
                    if "one brand asset" in prompt
                    # Cite the findings this prompt actually showed. A double
                    # that cited nothing would leave every strategy it produced
                    # unevidenced and therefore unpromotable, which is a
                    # property of the double rather than of the code.
                    else portfolio_payload(
                        cited=[int(i) for i in _FINDING_ID_RE.findall(prompt)]
                    )
                )
            )
        elif title == "CritiqueVerdict":
            role = next(r for r in critic_roles() if f"the string {r}." in charter)
            payload = verdict_payload(role=role)
        elif title == "TacticOutput":
            role = next(r for r in tactic_roles() if f"string {r}" in charter)
            payload = tactic_payload(owner=role)
        else:  # pragma: no cover - a new schema must be taught to this double
            raise AssertionError(f"unrouted schema {title!r}")

        stream = success_stream(payload)

        async def _iter():
            for message in stream:
                yield message

        return _iter()
