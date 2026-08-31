"""
Health notices a missing or private asset bucket BEFORE an operator approves a post.

WINDOWS #19. On 2026-08-31 the D-34 bucket did not exist, `ops.health --dry-run`
said "Healthy: no findings" that morning, and the first live publish failed at
upload with `Bucket not found` -- after the operator had been paged and had
tapped Approve on their phone.

Every other precondition is pre-flighted: secrets, schema, service. Storage was
the one that was not, and it is the one whose absence is paid for at the worst
moment: an approval spent on a post that then fails for a reason that has nothing
to do with the post.

The private case is tested as carefully as the missing one, because it fails
LATER and more confusingly: our upload succeeds, we hand Zernio a URL, and the
provider's fetch 400s with nothing on our side looking wrong.
"""

from __future__ import annotations

import publish.upload as upload
from ops.health import BUCKET_SUBJECT, _asset_bucket


class _Bucket:
    def __init__(self, name, public=True):
        self.name = name
        self.public = public


def _client_listing(*buckets):
    class _Storage:
        @staticmethod
        def list_buckets():
            return list(buckets)

    class _Client:
        storage = _Storage()

    return lambda: _Client()


def test_no_finding_when_the_bucket_exists_and_is_public(monkeypatch):
    monkeypatch.setattr(upload, "_client", _client_listing(_Bucket("content-assets")))
    assert _asset_bucket(None) == []


def test_a_missing_bucket_is_reported(monkeypatch):
    """The 2026-08-31 regression."""
    monkeypatch.setattr(upload, "_client", _client_listing(_Bucket("something-else")))
    findings = _asset_bucket(None)

    assert len(findings) == 1
    assert findings[0].kind == "asset_bucket"
    assert "does not exist" in findings[0].title
    # The remedy must be in the body. An alert that says only "missing" leaves
    # the operator to rediscover that it has to be PUBLIC, which is the whole
    # reason the next failure would be confusing.
    assert "PUBLIC" in findings[0].body


def test_a_private_bucket_is_reported(monkeypatch):
    monkeypatch.setattr(
        upload, "_client", _client_listing(_Bucket("content-assets", public=False))
    )
    findings = _asset_bucket(None)

    assert len(findings) == 1
    assert "not public" in findings[0].title
    assert "no authentication" in findings[0].body


def test_dict_shaped_buckets_are_understood(monkeypatch):
    """
    supabase-py has returned both objects and dicts across versions. A check that
    understood only one shape would report the bucket missing when it exists --
    a false page, which trains operators to ignore this alert.
    """
    class _Storage:
        @staticmethod
        def list_buckets():
            return [{"name": "content-assets", "public": True}]

    class _Client:
        storage = _Storage()

    monkeypatch.setattr(upload, "_client", lambda: _Client())
    assert _asset_bucket(None) == []


def test_a_network_error_becomes_a_finding_not_an_exception(monkeypatch):
    """
    A health check that raises takes down the sweep that would have reported the
    other five checks. One unreachable dependency must not silence the rest.
    """
    def _boom():
        raise RuntimeError("connection reset")

    monkeypatch.setattr(upload, "_client", _boom)
    findings = _asset_bucket(None)

    assert len(findings) == 1
    assert "Cannot reach" in findings[0].title
    assert "connection reset" in findings[0].body


def test_the_subject_is_constant_so_repeat_sweeps_are_one_alert(monkeypatch):
    """
    `kind:subject` is the suppression key. A varying subject would page the
    operator on every sweep instead of once -- the same bucket missing at 04:15
    and 04:20 is one problem seen twice.
    """
    monkeypatch.setattr(upload, "_client", _client_listing())
    first = _asset_bucket(None)[0]
    second = _asset_bucket(None)[0]

    assert first.subject == second.subject == BUCKET_SUBJECT
    assert first.key == second.key


def test_the_subject_does_not_drift_from_the_real_bucket_name():
    """
    IN-10. The suppression subject and the bucket it describes are two spellings
    of one fact, and only this asserts they agree.

    The duplication is deliberate -- see the note at `BUCKET_SUBJECT`. Importing
    `publish.upload.BUCKET` at `ops.health` module level would break the
    "Asset storage is unimportable" finding, which needs a subject to report
    itself WITH `publish.upload` unimportable. So the literal stays and the drift
    is caught here instead.

    Without this, renaming the bucket in `publish/upload.py` leaves the
    suppression key on the old name while `_asset_bucket`'s finding titles (which
    read the real `BUCKET`) name the new one: not broken, but an alert whose
    subject no longer matches what it is about. The same "two spellings of one
    fact" shape this phase already tracks drift tests for elsewhere.
    """
    assert BUCKET_SUBJECT == upload.BUCKET, (
        "ops.health.BUCKET_SUBJECT and publish.upload.BUCKET name the same bucket "
        "and have drifted apart. Update BUCKET_SUBJECT to match -- do NOT replace "
        "it with an import of publish.upload, which is unimportable in exactly the "
        "case the first finding exists to report."
    )


def test_storage_that_cannot_be_imported_is_a_finding_not_a_crash(monkeypatch):
    """
    The reason `BUCKET_SUBJECT` is a standalone literal, made real.

    `_asset_bucket` imports `publish.upload` inside a `try` because it may not be
    importable, and reports that as a finding rather than letting it take down the
    sweep -- a health check that crashes loses the other four checks with it. That
    path emits `BUCKET_SUBJECT`, so the subject cannot itself depend on the import
    that just failed.

    Asserted rather than argued: without this, the note at `BUCKET_SUBJECT`
    explaining why the duplication must stay is a claim nothing checks, and the
    next person to "tidy up" the literal has only a comment telling them not to.
    """
    import sys

    class _Unimportable:
        """A stub with no BUCKET/_client, so the `from ... import` raises."""

    monkeypatch.setitem(sys.modules, "publish.upload", _Unimportable())

    findings = _asset_bucket(None)

    assert len(findings) == 1
    assert findings[0].subject == BUCKET_SUBJECT
    assert "unimportable" in findings[0].title.lower()
