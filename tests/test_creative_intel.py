"""The creative-intel view: honest rendering of the learning loop's beliefs."""

from __future__ import annotations

import json

from learning import creative_intel as ci


def test_families_shrink_toward_the_account_mean():
    posts = [{"template_id": "tpl:hand_puzzle:1", "pct": 1.0}] + [
        {"template_id": "tpl:rule_card:x", "pct": 0.4} for _ in range(19)
    ]
    fams = {f["family"]: f for f in ci._families(posts, k=20)}
    lucky = fams["image:hand_puzzle"]
    assert lucky["n"] == 1 and lucky["mean_pct"] == 1.0
    # One lucky post cannot crown a family: shrunk most of the way to the mean.
    assert lucky["shrunk_pct"] < 0.5


def test_template_families_are_named_by_lane():
    assert ci._family("tpl:two_option:sort") == "image:two_option"
    assert ci._family("B1:H05:2") == "video:B1"
    assert ci._family(None).startswith("untemplated")


def test_first_sentence_never_runs_on():
    assert ci._first_sentence("One card goes. Which one? More text.") == "One card goes."
    assert ci._first_sentence("") == ""
    assert len(ci._first_sentence("x" * 500)) == 200


def test_a_hypothesis_is_labelled_as_one():
    line = ci._fmt({"hypothesis": "hook_type=question outperforms its channel's median",
                    "status": "hypothesis", "posterior": 0.7, "ci": [0.53, 0.84], "n": 21})
    assert "HYPOTHESIS UNDER TEST" in line and "n=21" in line and "credible interval" in line
    assert "90%" not in line, "the loop does not record the interval level; never assert one"


def test_report_lists_moves_and_new_beliefs(tmp_path, monkeypatch):
    monkeypatch.setattr(ci, "OUT_ROOT", tmp_path)
    snaps = tmp_path / "x" / "snapshots"
    snaps.mkdir(parents=True)
    base = {"asset": "x", "families": [], "published": 10, "borrowed_entries": []}
    e1 = {"hypothesis": "hook_type=question outperforms", "status": "hypothesis",
          "posterior": 0.6, "ci": [0.4, 0.8], "n": 10, "source": "own"}
    (snaps / "1.json").write_text(json.dumps({**base, "generated_at": "2026-10-01T00:00", "scored": 5,
                                              "entries": [e1]}))
    e1b = {**e1, "posterior": 0.7, "n": 14}
    e2 = {**e1, "hypothesis": "format=reel outperforms", "n": 3}
    (snaps / "2.json").write_text(json.dumps({**base, "generated_at": "2026-10-08T00:00", "scored": 9,
                                              "entries": [e1b, e2]}))
    out = ci.report("x")
    assert "hook_type=question: posterior 0.60 -> 0.70, n 10 -> 14" in out
    assert "NEW" in out and "format=reel" in out
