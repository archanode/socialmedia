"""
D-34/35/36: the upload step, against a stub client that behaves like Storage does.

Why a stub and not a mock transport
-----------------------------------
`connectors/` fakes model a PLATFORM's contract because that is where an
assumption about a vendor's behaviour can be wrong. Here the vendor's behaviour
that matters is one documented rule -- a duplicate key is HTTP 400 unless
`upsert` is set (02-RESEARCH Common Pitfall 1) -- and the stub below encodes
exactly that rule and nothing else. A stub that accepted every upload would make
`test_a_retried_upload_to_the_same_key_succeeds` pass with `upsert` deleted,
which is the same as not having the test.

Mutation-verified: the mutations that were confirmed to turn these red are
recorded in this plan's SUMMARY.
"""

from __future__ import annotations

import ast
import pathlib
import uuid

import pytest

from publish import upload as upload_module
from publish.upload import (
    BUCKET,
    SERVICE_KEY_ENTRY,
    SUPABASE_URL_ENTRY,
    StorageNotConfigured,
    UploadRefused,
    upload_asset,
)

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent


class StubBucket:
    """
    Supabase Storage's ACTUAL duplicate-key behaviour, and only that.

    `upload` records every call and refuses a key it already holds unless the
    caller passed `upsert: "true"` -- Supabase's documented default is HTTP 400
    "Asset already exists", not a silent overwrite. Modelling the permissive
    version would make D-35's idempotent-retry claim untestable.
    """

    BASE = "https://stub.supabase.invalid/storage/v1/object/public/"

    def __init__(self) -> None:
        self.uploads: list[dict] = []
        self.objects: dict[str, bytes] = {}
        self.public_urls: list[str] = []

    def upload(self, *, path: str, file: bytes, file_options: dict) -> dict:
        self.uploads.append(
            {"path": path, "file": file, "file_options": dict(file_options)}
        )
        if path in self.objects and str(file_options.get("upsert")).lower() != "true":
            raise RuntimeError(
                "400: Asset already exists (Supabase Storage's documented "
                "default on a duplicate key)"
            )
        self.objects[path] = file
        return {"path": path}

    def get_public_url(self, path: str) -> str:
        self.public_urls.append(path)
        return f"{self.BASE}{BUCKET}/{path}"


class StubClient:
    def __init__(self) -> None:
        self.bucket = StubBucket()
        self.buckets_asked: list[str] = []

    @property
    def storage(self):  # noqa: ANN201 -- mirrors supabase-py's attribute shape
        return self

    def from_(self, bucket: str) -> StubBucket:
        self.buckets_asked.append(bucket)
        return self.bucket


@pytest.fixture()
def asset_file(tmp_path) -> pathlib.Path:
    path = tmp_path / "hero.jpg"
    path.write_bytes(b"\xff\xd8\xff\xe0 not really a jpeg, but bytes are bytes")
    return path


def test_the_object_key_is_the_content_uuid_verbatim(asset_file):
    """
    D-35. No prefix, no extension, no folder -- the key IS the UUID.

    A prefix would look harmless and would break the claim it exists to support:
    the orchestrator hands this function the item's UUID and nothing else, so any
    transformation applied here is a transformation a retry has to reproduce
    exactly, forever.
    """
    client = StubClient()
    content_uuid = str(uuid.uuid4())

    url = upload_asset(content_uuid, str(asset_file), "image/jpeg", client=client)

    assert client.buckets_asked == [BUCKET]
    assert [u["path"] for u in client.bucket.uploads] == [content_uuid]
    assert url.endswith(f"/{BUCKET}/{content_uuid}")
    assert client.bucket.public_urls == [content_uuid]


def test_both_mandatory_file_options_are_passed(asset_file):
    """
    content-type or Supabase serves text/plain; upsert or a retry is HTTP 400.

    Asserted as an EXACT set rather than with `in`, because an extra option is
    an assertion about the vendor's API we have no source for.
    """
    client = StubClient()
    upload_asset(str(uuid.uuid4()), str(asset_file), "video/mp4", client=client)

    options = client.bucket.uploads[0]["file_options"]
    assert options == {"content-type": "video/mp4", "upsert": "true"}


def test_a_retried_upload_to_the_same_key_succeeds(asset_file):
    """
    D-35's idempotency claim, against a stub that enforces Supabase's real default.

    This is the test the `upsert` option exists for. With it deleted the stub
    raises on the second call exactly as Storage would, and the write-ahead
    marker's whole retry story fails at the upload -- before the platform call,
    on a path that had already been declared idempotent.
    """
    client = StubClient()
    content_uuid = str(uuid.uuid4())

    first = upload_asset(content_uuid, str(asset_file), "image/jpeg", client=client)
    second = upload_asset(content_uuid, str(asset_file), "image/jpeg", client=client)

    assert first == second
    assert [u["path"] for u in client.bucket.uploads] == [content_uuid, content_uuid]
    assert len(client.bucket.objects) == 1, "the retry created a second object"


def test_the_content_type_is_derived_from_the_extension_when_omitted(asset_file):
    """
    The orchestrator calls `upload(content_uuid, asset_path)` -- two arguments.

    So `mime_type` has to be optional for this function to BE the production
    upload callable rather than something wrapped in an adapter. Derived, never
    defaulted: see the next test for what happens when derivation fails.
    """
    client = StubClient()
    upload_asset(str(uuid.uuid4()), str(asset_file), client=client)
    assert client.bucket.uploads[0]["file_options"]["content-type"] == "image/jpeg"


def test_an_underivable_content_type_is_refused_not_guessed(tmp_path):
    """
    [edge REQ-002-adjacent/empty] A guess is the same failure with more confidence.

    Supabase would accept the upload and serve it as text/plain; the platform
    would fail to render it, hours later and somewhere else. Refusing here costs
    one clear error message.
    """
    mystery = tmp_path / "asset.unknownext"
    mystery.write_bytes(b"bytes")
    client = StubClient()

    with pytest.raises(UploadRefused) as exc:
        upload_asset(str(uuid.uuid4()), str(mystery), client=client)

    assert "content type" in str(exc.value)
    assert client.bucket.uploads == [], "bytes were sent before the refusal"


def test_an_empty_uuid_or_a_missing_file_is_refused(tmp_path, asset_file):
    """Nothing incorrect reaches a world-readable bucket. Three ways in, none open."""
    client = StubClient()

    with pytest.raises(UploadRefused):
        upload_asset("", str(asset_file), "image/jpeg", client=client)
    with pytest.raises(UploadRefused):
        upload_asset(str(uuid.uuid4()), None, "image/jpeg", client=client)
    with pytest.raises(UploadRefused):
        upload_asset(
            str(uuid.uuid4()), str(tmp_path / "absent.jpg"), "image/jpeg", client=client
        )

    assert client.bucket.uploads == []


def test_a_missing_secret_raises_a_typed_error_naming_store_secret(monkeypatch, asset_file):
    """
    D-22, the `notify/telegram.py` contract: the error tells you the command.

    Asserted for BOTH secrets. `supabase_service_key` is the one that carries
    BYPASSRLS, and the message must name the store command without ever echoing
    a value -- so the assertion is on the remediation text, not on a redaction.
    """
    for missing in (SUPABASE_URL_ENTRY, SERVICE_KEY_ENTRY):
        monkeypatch.setattr(
            upload_module,
            "get_secret",
            lambda name, _missing=missing: None if name == _missing else "present",
        )
        with pytest.raises(StorageNotConfigured) as exc:
            upload_asset(str(uuid.uuid4()), str(asset_file), "image/jpeg")
        message = str(exc.value)
        assert missing in message
        assert "ops/store_secret.py" in message


def test_the_module_ships_no_deletion_function(tmp_path):
    """
    D-37 / REQ-010: delete is a gated verb and this phase has no caller for one.

    Asserted against the AST rather than by `hasattr`, so a delete added inside a
    conditional or under a different alias is still caught. The negative control
    proves the scanner has teeth -- the discipline `tests/test_permission_
    discipline.py` established, because a scanner that cannot fail is a comment.
    """

    def deleting_function_names(source: str) -> list[str]:
        tree = ast.parse(source)
        return [
            node.name
            for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and any(
                verb in node.name.lower() for verb in ("delete", "remove", "destroy")
            )
        ]

    source = (REPO_ROOT / "publish" / "upload.py").read_text(encoding="utf-8")
    assert deleting_function_names(source) == [], (
        "publish/upload.py must ship no deletion function (D-37): delete is "
        "hook-gated under REQ-010 and this phase has no caller for one"
    )

    # Negative control: the scanner finds one when there is one.
    assert deleting_function_names("def delete_asset(key):\n    ...\n") == [
        "delete_asset"
    ]


# ---------------------------------------------------------------------------
# Carousel slide keys (2026-10-06)
# ---------------------------------------------------------------------------


def test_slide_zero_is_the_bare_uuid_and_later_slides_are_numbered():
    """
    Slide 0 is the cover and is `asset_path`, so it keeps D-35's bare key: every
    reader that derives the item's URL from the uuid alone still names a real
    object. Later slides carry the 1-based slide NUMBER.
    """
    from publish.upload import slide_key

    content_uuid = str(uuid.uuid4())
    assert slide_key(content_uuid, 0) == content_uuid
    assert slide_key(content_uuid, 1) == f"{content_uuid}-2"
    assert slide_key(content_uuid, 9) == f"{content_uuid}-10"
    assert all("/" not in slide_key(content_uuid, i) for i in range(10))


@pytest.mark.parametrize("bad", [-1, 10, 1.0, True, "1"])
def test_a_slide_index_outside_a_carousel_is_refused(bad):
    from publish.upload import slide_key

    with pytest.raises(UploadRefused):
        slide_key(str(uuid.uuid4()), bad)


def test_a_slide_key_url_is_the_url_its_upload_returns(asset_file):
    """`public_url_for` must work with a slide key, and agree with the upload."""
    from publish.upload import public_url_for, slide_key

    client = StubClient()
    key = slide_key(str(uuid.uuid4()), 2)
    url = upload_asset(key, str(asset_file), "image/jpeg", client=client)
    assert url == public_url_for(key, client=client)
    assert [u["path"] for u in client.bucket.uploads] == [key]


def test_a_key_with_a_path_separator_is_refused(asset_file):
    """A slash makes Storage read a folder; keys are flat (D-35)."""
    with pytest.raises(UploadRefused, match="path separator"):
        upload_asset("abc/def", str(asset_file), "image/jpeg", client=StubClient())
