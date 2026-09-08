"""
The persona record: criterion 1 enforced by TYPE SHAPE, not by a runtime filter.

THE RULE, and why it is a type and not a check
------------------------------------------------
Criterion 1 says a persona carries no identifiable individual attribute. The
tempting implementation is a validator that inspects each value and rejects
anything that looks like a name or a handle. That is a BLOCKLIST, and this
project has already learned twice what blocklists miss -- the banned-hashtag
lists that no platform has ever published, and the first draft of the REQ-003
engagement scan whose vocabulary was airtight everywhere except the two most
natural spellings of the forbidden feature.

So the defence here is that THERE IS NOWHERE TO PUT ONE. Every field of
`PersonaRecord` is a closed `Literal` vocabulary of aggregate, categorical
values. A name, a handle, a follower count or a link to somebody's post is not a
member of any of them, and cannot be made one without editing this file -- which
is a visible, reviewable act rather than a value slipping through a filter.

The precedent is `learning/evidence.py`'s `OwnEvidence`, whose blended alpha and
beta are ABSENT rather than merely unused, for exactly this reason:
`test_the_persona_record_has_no_field_an_identifying_attribute_could_occupy`
asserts the absence by walking the annotations, the same "prove absence, not
filter presence" move.

WHAT THIS MODULE IS NOT, YET
-----------------------------
D-62 sets the real panel at 15-20 personas built from AGGREGATE fixture data.
That construction -- including the minimum-aggregate-count floor below which a
persona may not be built at all -- is Plan 08-03's task. This module holds the
SHAPE plus ONE fixture persona, so the tracer has something real to judge with
and so Plan 08-03 extends a proven type instead of inventing one.

`fixture_persona()` is deliberately named for what it is. It is not sampled, not
derived from any scrape, and no result about any real audience may be read off a
run that used it.

PERSONA CONSTRUCTION IS FIXTURE-BASED IN THIS PHASE. No live scrape of
competitor channels feeds it. That is a standing constraint, not a convenience:
an unattended live scrape would be this system's first unsupervised contact with
third-party channels, and it sits against D-53.2's GDPR line.
"""

from __future__ import annotations

import dataclasses
from typing import Literal

#: The version stamped on every verdict this persona set produces.
#:
#: A verdict is only interpretable against the panel that produced it -- two
#: verdicts on the same variant from different panels are not comparable, and
#: the calibration job (Plan 08-04) must never pool them as though they were.
#: Stored per row rather than derived at read time, so a panel revision cannot
#: silently re-label the history that preceded it.
#:
#: It is a MODULE constant rather than a field on the record on purpose: a
#: free-text field on `PersonaRecord` would be precisely the open-typed slot the
#: field-absence defence above exists to deny.
PERSONA_SET_VERSION = "08-01-tracer"

#: Aggregate audience attributes. Each one is a bracket or a bucket that
#: describes a POPULATION, and none of them can be narrowed to a person.
AgeBracket = Literal["18_24", "25_34", "35_44", "45_54", "55_plus"]

#: Stated-interest categories, from the same closed vocabulary the tagging tier
#: uses for aggregate patterns. A category, never a page, a creator or a handle.
InterestCategory = Literal[
    "card_games",
    "casual_puzzle",
    "sports_fandom",
    "daily_deals",
    "family_content",
]

#: Aggregate engagement-rate bucket. A BUCKET, deliberately, not a rate: a
#: sufficiently precise engagement rate paired with a niche interest is
#: identifying in the way a bracket is not.
EngagementBucket = Literal["low", "medium", "high"]

#: How much scrolling the persona does before it decides. An aggregate
#: behavioural bracket, and the only attribute here that is about the ACT of
#: viewing rather than the viewer.
AttentionBracket = Literal["skims", "reads", "studies"]


@dataclasses.dataclass(frozen=True)
class PersonaRecord:
    """
    One synthetic audience member, described entirely in closed vocabularies.

    Frozen, because a mutable record can be given a field's value after
    construction -- the same hole the closed types close, with one extra step.

    Every field below is a `Literal`. That is the invariant this class exists to
    hold, and it is asserted by a test that walks the annotations rather than
    trusted to review: an open type (`str`, `dict`, `list`, `Any`) added here
    would be a place an identifiable individual attribute could live, and
    criterion 1 would then rest on nobody putting one there.
    """

    age_bracket: AgeBracket
    interest: InterestCategory
    engagement_bucket: EngagementBucket
    attention: AttentionBracket


def fixture_persona() -> PersonaRecord:
    """
    ONE constructed persona, for this plan's tracer and for nothing else.

    Hand-written, from no data. It exists so the end-to-end path -- migration,
    record, bounded call, verdict row, pipeline wiring -- can be proven with a
    real object before Plan 08-03 builds the real panel. No claim about any
    audience may be drawn from a run that used it.
    """
    return PersonaRecord(
        age_bracket="25_34",
        interest="card_games",
        engagement_bucket="medium",
        attention="skims",
    )
