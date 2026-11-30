"""
`ops.shares` -- the share queue from the command line (operator 2026-11-30).

A thin front end over publish.share_queue; these pin the parts that are its
own: argument rules, and that it offers no verb that shares anything.
"""

from __future__ import annotations

import pytest

from ops import shares


def test_set_group_without_a_change_is_refused():
    with pytest.raises(SystemExit):
        shares.main(["set-group", "1"])


def test_unknown_statuses_and_rules_are_refused_by_the_parser():
    with pytest.raises(SystemExit):
        shares.main(["set-group", "1", "--status", "shared"])
    with pytest.raises(SystemExit):
        shares.main(["set-group", "1", "--promo-rule", "whenever"])


def test_the_outcome_verbs_only_record_never_share():
    """`done` records a share the operator already made in Facebook (REQ-003)."""
    assert shares.OUTCOMES == {"done": "shared", "skip": "skipped", "declined": "declined"}
    source = open(shares.__file__, encoding="utf-8").read()
    for forbidden in ("requests.", "httpx", "playwright", "selenium", "graph.facebook"):
        assert forbidden not in source


def test_status_digest_lists_pending_tasks_and_candidate_groups(monkeypatch):
    import datetime as dt

    expiry = dt.datetime(2026, 12, 1, 9, tzinfo=dt.timezone.utc)
    monkeypatch.setattr(shares, "share_queue_rows", lambda conn: [
        {"id": 14, "expires_at": expiry + dt.timedelta(hours=3)},
        {"id": 12, "expires_at": expiry},
    ])
    monkeypatch.setattr(shares, "roster_rows", lambda conn: [
        {"id": 3, "status": "candidate"}, {"id": 4, "status": "joined"},
    ])
    d = shares.status_digest(None)
    assert d == {"pending_task_ids": [12, 14], "oldest_expiry": expiry,
                 "candidate_group_ids": [3]}
