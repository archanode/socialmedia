"""
D-34/35/36: the explicit Supabase Storage upload step, in the publish path.

Why an upload step exists at all
--------------------------------
Zernio's Instagram documentation requires media URLs be "publicly accessible
(no authentication required)" `[CITED docs.zernio.com/platforms/instagram,
fetched 2026-08-27]` and the bridge exposes no direct file-upload endpoint. So a
local file on this machine cannot be published: something has to put the bytes
somewhere the platform can fetch them, and D-34 chose Supabase Storage because
the project already has a Supabase account and one fewer vendor is one fewer
outage.

The object key IS the idempotency mechanism (D-35)
---------------------------------------------------
`upload_asset` TAKES the content UUID and uses it verbatim as the object key. It
never generates one, and there is no parameter that lets a caller supply a
different key. That is what makes "a retried publish re-uploads to the same
object" true by construction rather than by convention -- a key derived here,
from a clock or a counter, would make every retry a new object and D-35's
idempotency claim would be false while looking fine.

Two `file_options` values are mandatory and neither is a preference:

  `upsert: "true"`   Supabase Storage's DEFAULT on a duplicate key is HTTP 400
                     "Asset already exists" `[CITED: Supabase docs/GitHub
                     discussions, 02-RESEARCH Common Pitfall 1]`, NOT a silent
                     overwrite. Without this the second attempt of a retried
                     publish fails at the upload, before the platform call --
                     which is exactly the case the write-ahead marker exists to
                     let us retry.

  `content-type`     Supabase defaults an unknown upload to `text/plain`. A
                     video served as text/plain is a URL Instagram cannot render
                     and a failure that surfaces at the PLATFORM rather than
                     here.

`mime_type` may be omitted, in which case it is derived from the file's
extension -- and if it cannot be derived, this REFUSES rather than picking a
default. A guessed content type is the same failure as the missing one, arriving
with more confidence.

No delete function, deliberately (D-37)
----------------------------------------
Deletion is hook-gated (REQ-010 names publish, spend and delete as the three
gated verbs) and this phase has no caller that needs one. A delete written now
would be an ungated destructive capability sitting in the process, waiting for
someone in Phase 5 to import it. If a later phase needs one it arrives with its
gate, and `tests/test_upload_step.py` asserts the absence so this does not
quietly stop being true.

Secrets are read at CALL time (D-22)
-------------------------------------
`notify/telegram.py`'s `_secret` pattern, and the same reason: a constructor
that captured the key would hold it for the process lifetime and would fail at
import in an environment where the store is not readable, rather than at the one
call that needed it. `supabase_service_key` carries BYPASSRLS -- it is the one
secret whose leak reads every table with no policy evaluated -- so it is never
logged, never echoed into an exception, and never accepted from a parameter or
an environment variable.
"""

from __future__ import annotations

import mimetypes
import pathlib
from typing import Any

from ops.secrets import get_secret

__all__ = [
    "BUCKET",
    "SERVICE_KEY_ENTRY",
    "SUPABASE_URL_ENTRY",
    "StorageNotConfigured",
    "UploadRefused",
    "MAX_SLIDES",
    "public_url_for",
    "slide_key",
    "upload_asset",
]

#: `[D-34]` The public bucket published assets live in. Public because the
#: platform fetches the URL unauthenticated; the information-disclosure
#: trade-off (world-readable to whoever holds the URL, unguessable in practice
#: because the key is a v4 UUID) is threat T-02-06, accepted and recorded rather
#: than discovered later.
BUCKET = "content-assets"

#: Machine-scoped secret entries (D-22), both registered in `ops/store_secret.py`.
SUPABASE_URL_ENTRY = "supabase_url"
SERVICE_KEY_ENTRY = "supabase_service_key"


class StorageNotConfigured(RuntimeError):
    """A required Supabase secret is not in the machine-scoped store."""


class UploadRefused(ValueError):
    """
    The upload will not be attempted, because attempting it would be wrong.

    Distinct from a transport failure: nothing was sent. A missing file, an
    empty object key or an underivable content type are all conditions where
    proceeding would put something incorrect in a public bucket, which is
    harder to take back than a refusal is to read.
    """


def _secret(entry: str) -> str:
    """Read one secret, or raise naming the exact command that stores it."""
    value = get_secret(entry)
    if not value:
        raise StorageNotConfigured(
            f"No {entry!r} in the machine-scoped secret store. Store it with:  "
            f".venv\\Scripts\\python.exe ops/store_secret.py {entry}"
        )
    return value.strip()


def _client() -> Any:
    """
    The real Supabase client, built from two call-time secrets.

    Imported inside the function rather than at module scope: `ops/submit.py`
    imports this module to wire the default upload step, and a top-level
    `from supabase import create_client` would make the whole CLI -- including
    the paths that inject a fake upload -- depend on the package being
    importable.
    """
    from supabase import create_client

    return create_client(_secret(SUPABASE_URL_ENTRY), _secret(SERVICE_KEY_ENTRY))


def _content_type(file_path: str, mime_type: str | None) -> str:
    if mime_type and str(mime_type).strip():
        return str(mime_type).strip()
    guessed, _encoding = mimetypes.guess_type(str(file_path))
    if not guessed:
        raise UploadRefused(
            f"cannot determine a content type for {file_path!r} and none was "
            f"given. Supabase Storage defaults an unlabelled upload to "
            f"text/plain, which the platform cannot render -- and guessing a "
            f"type here would move that failure from this line to the platform. "
            f"Pass mime_type explicitly."
        )
    return guessed


def _object_key(content_uuid: str) -> str:
    """
    The object key, which IS the content UUID (D-35), validated once.

    Extracted so `upload_asset` and `public_url_for` cannot derive it
    differently. Two copies of "what is this object called" is two chances for
    the URL written into a Facebook payload to name an object the upload never
    creates -- and that divergence would surface as a post referencing a 404,
    on the far side of an approval.
    """
    key = str(content_uuid or "").strip()
    if not key:
        raise UploadRefused(
            "content_uuid is required and is never generated here: the object "
            "key IS the idempotency mechanism (D-35), so a key invented at "
            "upload time would make every retry a new object."
        )
    if "/" in key or "\\" in key:
        # 2026-10-06, with slide keys: Storage reads a slash as a folder, so a
        # key carrying one names a path, not the flat object D-35 promises.
        raise UploadRefused(
            f"object key {key!r} contains a path separator; keys are flat "
            f"(the content uuid, or `slide_key`'s uuid-N form)."
        )
    return key


#: Instagram's carousel ceiling, and the upper bound migration 036's CHECK puts
#: on `content_variants.media_paths`. Restated in the key function so a slide
#: index outside it is refused before it names an object nothing will fetch.
MAX_SLIDES = 10


def slide_key(content_uuid: str, index: int) -> str:
    """
    The object key for slide `index` (0-based) of a multi-image post.

    2026-10-06, for Instagram carousels (`content_variants.media_paths`).

    SLIDE 0 IS THE BARE UUID, unchanged from D-35. That is not a convenience:
    slide 0 is the cover and is also `asset_path`, so every reader that
    already derives the item's URL from the uuid alone -- the dashboard preview,
    reporting, a Facebook payload built by `public_url_for(uuid)` -- keeps
    naming a real object without knowing carousels exist.

    Slides 1..9 are `<uuid>-2` .. `<uuid>-10` -- the 1-based slide NUMBER, which
    is what an operator reading a bucket listing counts. Deterministic for the
    same reason the bare key is (D-35): a retried publish re-uploads every slide
    to the same object rather than minting new ones, and the URL is knowable
    before the upload, which is what lets `ops/submit.post_info_for` put every
    slide's URL into `mediaItems` at BUILD time, before the operator is asked.

    No `/` in any key. A slash would make Supabase Storage treat the uuid as a
    FOLDER, and a folder-shaped key is one path-normalisation away from a
    different object than the one the payload names.
    """
    key = _object_key(content_uuid)
    if isinstance(index, bool) or not isinstance(index, int):
        raise UploadRefused(f"slide index must be an int, got {index!r}")
    if not 0 <= index < MAX_SLIDES:
        raise UploadRefused(
            f"slide index {index} is outside 0..{MAX_SLIDES - 1}: Instagram "
            f"carousels carry at most {MAX_SLIDES} items, so a key past that "
            f"would name an object no payload may reference."
        )
    return key if index == 0 else f"{key}-{index + 1}"


def public_url_for(content_uuid: str, *, client: Any = None) -> str:
    """
    The URL `upload_asset` WILL return for this content, derived without uploading.

    Why this exists (WINDOWS #12). `build_facebook_post_info` requires
    `mediaItems` as `{type, url}` at BUILD time -- REQ-029 is enforced by knowing
    there is real media and what kind, and that check happens before the operator
    is asked. But the upload runs inside the publish path, deliberately AFTER the
    guard, so a refused payload never reaches storage. Without this helper those
    two facts contradict each other and Facebook is unpublishable through
    `ops/submit.py` at all, which is exactly what WINDOWS #12 recorded.

    They stop contradicting because the key is deterministic. The object key is
    the content UUID, the UUID exists the moment the `content_items` row does --
    before any payload is built -- and `get_public_url` is a local string
    construction over (project URL, bucket, key) with no network call. So the URL
    is knowable in advance and is the SAME url the later upload returns, because
    both go through `_object_key` and the same bucket.

    What this does NOT do, deliberately: it uploads nothing and creates nothing.
    Until the publish path runs its upload, this URL 404s. That is correct --
    a channel refused before approval must leave no object behind (D-35's public,
    permanent, unguessable-in-practice URLs are an accepted risk precisely
    because refused content never gets one), and a publish that fails at upload
    fails before the platform is ever called.

    `content_uuid` may also be a `slide_key(uuid, i)` (2026-10-06): the key
    passes through the same `_object_key`, so a carousel's per-slide URLs are
    derived exactly as the cover's is, and `upload_asset(slide_key(uuid, i),
    path)` returns the identical string.
    """
    key = _object_key(content_uuid)
    storage = (client if client is not None else _client()).storage.from_(BUCKET)
    return storage.get_public_url(key)


def upload_asset(
    content_uuid: str,
    file_path: str | None,
    mime_type: str | None = None,
    *,
    client: Any = None,
) -> str:
    """
    Put one asset in the public bucket under its content UUID. Return its URL.

    The signature is the publish path's `upload(content_uuid, asset_path)` shape,
    with `mime_type` optional so this function IS the callable
    `publish/orchestrator.py` invokes -- no adapter lambda in between. That
    matters for more than tidiness: an adapter would be a second place the
    object key could be transformed, and D-35's whole claim is that the key
    equals the UUID with nothing in the middle.

    `client` exists solely so tests can hand in a recording stub. There is
    deliberately no way to inject the URL or the service key: both come from the
    machine-scoped store at call time (D-22).
    """
    key = _object_key(content_uuid)
    if not file_path:
        raise UploadRefused(
            f"no asset path for content {key}: the selected content_variants row "
            f"carries no asset_path, so there are no bytes to publish."
        )
    source = pathlib.Path(str(file_path))
    if not source.is_file():
        raise UploadRefused(f"no such asset file: {source}")

    content_type = _content_type(str(file_path), mime_type)
    storage = (client if client is not None else _client()).storage.from_(BUCKET)
    storage.upload(
        path=key,
        file=source.read_bytes(),
        file_options={"content-type": content_type, "upsert": "true"},
    )
    return storage.get_public_url(key)
