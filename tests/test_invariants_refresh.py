"""
A 3am invariants.yaml edit takes effect at the NEXT stage launch (2026-09-11).

The finding: every refusal page says "edit config/invariants.yaml", and the
process cached the parse forever -- so the edit did nothing until a service
restart the page never mentioned. `db/spend_guard._configured_cap` and
`check_credit_floor` now read with `refresh=True`, and because the cache is
process-wide, that one refresh renews it for every governance getter a stage
consults afterwards.
"""

from __future__ import annotations

import pytest

from config import settings
from db import spend_guard


@pytest.fixture()
def _own_invariants(tmp_path, monkeypatch):
    """Point the settings module at a file this test owns, cache cleared."""
    path = tmp_path / "invariants.yaml"
    monkeypatch.setattr(settings, "INVARIANTS_PATH", path)
    monkeypatch.setattr(settings, "_cache", None)
    yield path
    # monkeypatch restores INVARIANTS_PATH and the pre-test cache object; a
    # later test that wants fresh state clears the cache itself.


def test_an_edited_cap_is_seen_without_a_restart(_own_invariants):
    _own_invariants.write_text(
        "spend_cap_usd: 100\nspend_cap_window_days: 7\n", encoding="utf-8"
    )
    assert spend_guard._configured_cap()[0] == 100

    # The 3am edit. No restart, no cache poke -- the next launch must see it.
    _own_invariants.write_text(
        "spend_cap_usd: 250\nspend_cap_window_days: 7\n", encoding="utf-8"
    )
    cap, window = spend_guard._configured_cap()
    assert int(cap) == 250 and window == 7


def test_an_unset_cap_still_reads_as_none_none(_own_invariants):
    """The fail-closed translation survives the refresh plumbing."""
    _own_invariants.write_text("unrelated: true\n", encoding="utf-8")
    assert spend_guard._configured_cap() == (None, None)


def test_the_launch_time_refresh_renews_the_whole_cache(_own_invariants):
    """
    The side effect the audit note on `load_invariants` promises: one
    refreshing getter renews the cache every OTHER getter reads, so a stage
    body consulting a governance number after the launch check sees the
    edited file too.
    """
    _own_invariants.write_text(
        "spend_cap_usd: 100\nspend_cap_window_days: 7\nexploration_floor: 0.15\n",
        encoding="utf-8",
    )
    spend_guard._configured_cap()
    assert settings.get_exploration_floor() == 0.15

    _own_invariants.write_text(
        "spend_cap_usd: 100\nspend_cap_window_days: 7\nexploration_floor: 0.25\n",
        encoding="utf-8",
    )
    # A non-refreshing getter alone still sees the old parse...
    assert settings.get_exploration_floor() == 0.15
    # ...until the next stage launch refreshes the shared cache.
    spend_guard._configured_cap()
    assert settings.get_exploration_floor() == 0.25
