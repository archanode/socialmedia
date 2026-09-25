r"""
The maintainer declines what is measurable and reports the rest, once.

Operator, 2026-09-23: "i want the agent to decline the post himself without my
approval, i just need the notification on telegram".

The line these tests defend is WHICH FINDINGS IT MAY ACT ON. Acting is allowed
where the trigger is a measurement -- a pixel count above a calibrated chroma
threshold, or a decoder refusing the file -- because there is no judgement to
be wrong about and every mistake is a post that did not go out. It is NOT
allowed anywhere the remedy would be a diagnosis, and `spend.refused` is the
case that proves the rule: the shortest way to clear it is to raise the cap.
"""

from __future__ import annotations

import dataclasses
from typing import Any

import pytest

from maintenance.sweep import run_maintainer_sweep


@dataclasses.dataclass
class FakeFinding:
    kind: str
    subject: str = "s"
    title: str = "a title"
    body: str = "a body"
    detail: dict[str, Any] = dataclasses.field(default_factory=dict)

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.subject}"


class FakeNotifier:
    def __init__(self) -> None:
        self.pages: list[dict] = []

    def page(self, title: str, body: str, **meta: Any) -> None:
        self.pages.append({"title": title, "body": body, **meta})


def _item(conn, asset_id: int, status: str = "generated") -> int:
    return int(
        conn.execute(
            "INSERT INTO content_items (asset_id, kind, status) "
            "VALUES (%s, 'image', %s) RETURNING id",
            (asset_id, status),
        ).fetchone()[0]
    )


def _asset(conn, slug: str) -> int:
    return int(
        conn.execute(
            "INSERT INTO assets (slug, name, status) VALUES (%s, %s, 'active') "
            "RETURNING id",
            (slug, slug),
        ).fetchone()[0]
    )


def test_an_unfilled_key_is_declined_without_asking(clean_b5_tables):
    """The operator's request, in the shape they asked for it."""
    conn = clean_b5_tables
    item_id = _item(conn, _asset(conn, "sweep-a"))
    notifier = FakeNotifier()

    result = run_maintainer_sweep(
        conn,
        notifier=notifier,
        findings=[
            FakeFinding(
                kind="output.unfilled_key",
                detail={"content_item_id": item_id, "variant_id": 1},
            )
        ],
    )

    assert len(result.acted) == 1
    status = conn.execute(
        "SELECT status FROM content_items WHERE id = %s", (item_id,)
    ).fetchone()[0]
    assert status == "declined"
    assert len(notifier.pages) == 1
    assert "declined" in notifier.pages[0]["title"].lower()


def test_an_unplayable_artifact_is_declined_too(clean_b5_tables):
    """
    Operator, same day: "if video screenshot is distorted or the
    videoscreenshot not running corretly or is corrupt in some way". A decoder
    refusing the file is the same class of fact as the pixel count.
    """
    conn = clean_b5_tables
    item_id = _item(conn, _asset(conn, "sweep-b"))
    notifier = FakeNotifier()

    result = run_maintainer_sweep(
        conn,
        notifier=notifier,
        findings=[
            FakeFinding(
                kind="output.unplayable",
                detail={"content_item_id": item_id, "problem": "no video stream"},
            )
        ],
    )

    assert len(result.acted) == 1
    assert (
        conn.execute(
            "SELECT status FROM content_items WHERE id = %s", (item_id,)
        ).fetchone()[0]
        == "declined"
    )
    # THE MEASUREMENT REACHES THE RECORD. A terminal row somebody reads months
    # later has to say what was measured, not just that something was wrong --
    # so the decoder's own words are carried into the decline reason.
    reason = conn.execute(
        "SELECT detail->>'reason' FROM events "
        "WHERE category = 'generation.item_declined' "
        "AND (detail->>'content_item_id')::int = %s "
        "ORDER BY ts DESC LIMIT 1",
        (item_id,),
    ).fetchone()
    assert reason is not None, "declining must leave a record of who and why"
    assert "no video stream" in reason[0]


@pytest.mark.parametrize(
    "kind",
    [
        "spend.refused",
        "asset.generation_blocked",
        "dead_letter.unresolved",
        "pipeline.stalled",
        "intent.stale",
    ],
)
def test_a_finding_needing_judgement_is_reported_never_acted_on(
    clean_b5_tables, kind
):
    """
    THE LINE. `spend.refused` is the one that proves it: the shortest way to
    clear that finding is to raise the cap, and an agent optimising to make a
    finding go away will find that. Declining a post fails safe; everything
    here fails the other way.
    """
    conn = clean_b5_tables
    item_id = _item(conn, _asset(conn, f"sweep-{kind.replace('.', '-')}"))
    notifier = FakeNotifier()

    result = run_maintainer_sweep(
        conn,
        notifier=notifier,
        findings=[FakeFinding(kind=kind, detail={"content_item_id": item_id})],
    )

    assert result.acted == ()
    assert result.reported == (f"{kind}:s",)
    assert notifier.pages == []
    status = conn.execute(
        "SELECT status FROM content_items WHERE id = %s", (item_id,)
    ).fetchone()[0]
    assert status == "generated", "a judgement finding must not touch the item"


def test_an_already_declined_item_is_not_declined_twice(clean_b5_tables):
    """
    The maintainer racing a human who just declined the same item is a normal
    outcome, not a fault. `decline_item`'s own guard refuses, and the sweep
    reports rather than raising.
    """
    conn = clean_b5_tables
    item_id = _item(conn, _asset(conn, "sweep-dupe"), status="declined")
    notifier = FakeNotifier()

    result = run_maintainer_sweep(
        conn,
        notifier=notifier,
        findings=[
            FakeFinding(
                kind="output.unfilled_key", detail={"content_item_id": item_id}
            )
        ],
    )

    assert result.acted == ()
    assert notifier.pages == []


def test_one_notification_for_a_batch_not_one_each(clean_b5_tables):
    """
    Four declines in a minute is one event in the operator's evening. Four
    messages for it is how a channel becomes noise -- the argument
    `ops/health.py` already makes with its paging cooldown.
    """
    conn = clean_b5_tables
    asset_id = _asset(conn, "sweep-batch")
    findings = [
        FakeFinding(
            kind="output.unfilled_key",
            subject=f"variant:{n}",
            detail={"content_item_id": _item(conn, asset_id)},
        )
        for n in range(4)
    ]
    notifier = FakeNotifier()

    result = run_maintainer_sweep(conn, notifier=notifier, findings=findings)

    assert len(result.acted) == 4
    assert len(notifier.pages) == 1


def test_a_quiet_sweep_says_nothing(clean_b5_tables):
    """No findings is not news, and a channel that pings hourly gets muted."""
    conn = clean_b5_tables
    notifier = FakeNotifier()

    result = run_maintainer_sweep(conn, notifier=notifier, findings=[])

    assert result.acted == ()
    assert notifier.pages == []


def test_the_production_path_actually_runs_the_checks(clean_b5_tables):
    """
    THE BRANCH EVERY OTHER TEST IN THIS FILE SKIPS.

    They all inject `findings=` because it makes the sweep testable without
    health's fixtures -- and so none of them ever ran the `findings is None`
    branch. That branch walked `health.CHECKS` calling `check(conn)` on each,
    and died on the first live tick:

        TypeError: _spend_refusals() missing 1 required positional argument:
        'since_id'

    The checks do not share a signature. `check_health` is where that special
    case lives, and re-deriving the loop is how the two drifted -- this
    codebase's own recurring lesson about second hand-maintained lists.

    Asserts the sweep COMPLETES against a real database with no findings
    injected. What it finds is irrelevant; that it can run at all is the point.
    """
    conn = clean_b5_tables
    notifier = FakeNotifier()

    result = run_maintainer_sweep(conn, notifier=notifier)

    assert result.findings_seen >= 0
    assert isinstance(result.reported, tuple)


def test_the_sweep_does_not_page_on_its_own(clean_b5_tables):
    """
    The health JOB pages every ten minutes with a cooldown. A sweep that also
    paged would double every alert, and the operator would mute both.
    Notifications here are for ACTIONS TAKEN, nothing else.
    """
    conn = clean_b5_tables
    notifier = FakeNotifier()

    run_maintainer_sweep(conn, notifier=notifier)

    assert notifier.pages == [], (
        "the sweep paged about findings it only reported; that is the health "
        "job's job and doing it twice is how an alert channel gets muted"
    )
