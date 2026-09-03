"""
The Higgsfield generation fake (D-08, D-09, D-10), grounded on measured envelopes.

Provenance of every shape in this file
--------------------------------------
Copied field-for-field from `tests/fixtures/generation/*.json`, which are
VERBATIM `hf.exe ... --json` stdout captured on 2026-09-03 against the live
Studio account (workspace `61dac200-…`, Ultra plan) by
`tests/test_generation_tracer.py::test_live_tracer_one_image_end_to_end`.
Nothing here was written from documentation, from a schema, or from memory.

Copied, deliberately, rather than LOADED at import. A fake that reads the
fixture files cannot drift from them -- and cannot be checked against them
either, because the check would compare a file to itself. The literals below are
written out independently and
`tests/test_higgsfield_cli.py::test_the_fake_emits_no_key_the_live_cli_never_produced`
compares them to the raw JSON. That test is machine-checked grounding; this
docstring is only the reason it exists.

The reason it exists is WINDOWS #4: this project has already shipped a fake
whose response envelope was invented, and 838 tests agreed with the invention
until a live publish disagreed. `FakeGenerationBackend` (still in this package,
still the shape-free generic GenerationPort fake) was written before any
provider had been measured and says PLACEHOLDER in every payload for exactly
that reason. This file is what replaces it now that the shapes are known.

The three facts a fake could easily have got wrong, preserved here
------------------------------------------------------------------
1. **`generate create` returns a JSON ARRAY OF BARE ID STRINGS** -- `["<uuid>"]`,
   not an object. 03-RESEARCH's Pattern 1 modelled it as a dict, so `payload["id"]`
   would have raised `TypeError` on the first live call. `submit()` below returns
   the adapter's normalized `{"job_id", "job_ids", "raw"}` with the untouched
   array under `raw`, exactly as `generation.higgsfield_cli.HiggsfieldCLI` does.

2. **`generate get` returns a single OBJECT.** The two verbs are asymmetric and
   this fake does not smooth that over, because smoothing it over is how a
   caller comes to depend on a symmetry the CLI does not have.

3. **The server chooses the dimensions and rewrites the echoed params.** The
   observed record reports `"quality": "720p"` with 1536x1536 for a request that
   asked for `--quality 1.5k`, and a later run reported `"quality": "1080p"`
   with 2048x2048. So `poll()` echoes the OBSERVED params block rather than the
   submitted one. A caller that assumes "what I sent is what I get back" must
   fail against this fake, because it fails against the real CLI -- that
   assumption is what made 03-01's first live run reject its own correct image.

What is NOT observed, and is therefore NOT invented
----------------------------------------------------
**No failure envelope has ever been seen from this CLI.** `failed`, `canceled`
and `cancelled` sit in `TERMINAL_STATUSES` as `[M]` -- inferred from help text,
never witnessed -- and no error BODY has been captured at all. So:

  * `error_payload` says PLACEHOLDER rather than guessing a code, and
    `error_status` is `None` rather than a plausible-looking 400. There is no
    HTTP status here to observe in the first place: this is a subprocess, and
    what a caller actually gets is a nonzero exit code with stderr.
  * `poll()` of an unknown id raises `HiggsfieldCLIError` -- the TYPE the real
    adapter raises on any nonzero exit -- carrying a PLACEHOLDER message. The
    type is grounded; the text is not, and says so.
  * This fake never returns `status: "failed"`. Modelling a failure record whose
    shape nobody has seen would hand Phase 3 a shape to code against that may
    not exist, which is D-08's exact prohibition.

`partial_write` here, and where it differs from the real adapter
-----------------------------------------------------------------
`partial_write` is the port's nastiest mode (T-01-13): an accepted-looking body
with the id missing and NO exception raised. For generation that is a job the
platform may well have queued -- and charged for -- that the caller can never
poll.

`generation.higgsfield_cli.HiggsfieldCLI` closes this mode: given an array it
cannot read an id from, it RAISES `HiggsfieldCLIError`. That is a property of
our adapter, not of the port, and
`tests/test_higgsfield_cli.py::test_the_real_adapter_refuses_the_partial_write_the_port_allows`
pins the difference rather than letting it be folklore. The fake keeps the
port's contract (return, do not raise) because `generate_variant` must be safe
against ANY `GenerationPort`, including a future provider's adapter that does
not raise. The caller-obligation tests drive exactly that.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from connectors.fakes.base import FakeAdapterBase
from connectors.ports import FailMode
from generation.higgsfield_cli import HiggsfieldCLIError

__all__ = ["FakeHiggsfieldCLI"]

#: The job id observed live, kept as the FIRST id this fake hands out so a test
#: that wants to cross-check against `submit_text2image_soul_v2.json` can.
#: Later ids are uuid5-derived: deterministic (a fake that returns a different
#: id every run makes a failing test unreproducible) and correctly SHAPED, which
#: is the only property of an id anything downstream may rely on.
OBSERVED_JOB_ID = "81d675ea-5997-4e5b-852c-e4565cc28f2c"
_ID_NAMESPACE = uuid.UUID("81d675ea-5997-4e5b-852c-e4565cc28f2c")

#: `generate cost text2image_soul_v2 --json` -> `{"credits": 0.12}`. One key.
#: Decimal, never float: this number is multiplied by a rate and summed into
#: `cost_ledger.amount_usd`, a NUMERIC(10,4) column that exists to keep binary
#: float error out of the sum the REQ-009 breaker reads.
OBSERVED_CREDITS = Decimal("0.12")

#: The observed CDN result. Left verbatim: a public CloudFront path is not a
#: secret, and the URL's SHAPE (extension included -- `pipeline._suffix` reads
#: it) is the part a caller depends on.
OBSERVED_RESULT_URL = (
    "https://d8j0ntlcm91z4.cloudfront.net/user_39uJFPnwRvziGdomWeSTVumFz90/"
    "hf_20260903_105154_81d675ea-5997-4e5b-852c-e4565cc28f2c.png"
)
OBSERVED_MIN_RESULT_URL = (
    "https://d8j0ntlcm91z4.cloudfront.net/user_39uJFPnwRvziGdomWeSTVumFz90/"
    "hf_20260903_105154_81d675ea-5997-4e5b-852c-e4565cc28f2c_min.webp"
)

#: The params block the SERVER echoed, copied from
#: `poll_text2image_soul_v2_completed.json`. Not the params we sent -- see fact
#: 3 in the module docstring. Every key here appears in the observed record.
OBSERVED_PARAMS: dict[str, Any] = {
    "batch_size": 1,
    "enhance_prompt": False,
    "height": 1536,
    "prompt": (
        "an autumn card table still life, worn wooden table, warm afternoon "
        "light through a window, a fanned deck of playing cards face down, a "
        "cup of tea, amber and forest-green palette, soft depth of field, no "
        "people"
    ),
    "quality": "720p",
    "seed": 140108,
    "style": {
        "id": "3db34ab5-3439-4317-9e03-08dc30852e69",
        "name": "General",
        "strength": None,
        "url": (
            "https://cdn.higgsfield.ai/soul-v2-style/"
            "f33d85f2-6521-4fa8-8e8f-894cfbdee578.webp"
        ),
    },
    "style_id": "3db34ab5-3439-4317-9e03-08dc30852e69",
    "style_strength": None,
    "use_relax": False,
    "use_sage_attention": False,
    "width": 1536,
}

OBSERVED_DISPLAY_NAME = "Higgsfield Soul 2.0"
OBSERVED_CREATED_AT = "2026-09-03T10:51:54.502695Z"

#: Observed live, in this order. `queued` did not appear until the SECOND run,
#: which is why the adapter's poll loop reads anything outside a known-terminal
#: set as still-running rather than as a failure the API never reported.
OBSERVED_STATUSES = ("queued", "in_progress", "completed")


class FakeHiggsfieldCLI(FakeAdapterBase):
    """
    A `GenerationPort` with hf.exe's measured envelopes and no subprocess.

    Substitutes for `generation.higgsfield_cli.HiggsfieldCLI`, so `submit`
    returns that adapter's normalized `{"job_id", "job_ids", "raw"}` rather than
    the bare CLI array -- the fake stands in for the adapter, and a fake at a
    different layer than the thing it replaces tests a layer nothing uses.

    `cost()` is present because `pipeline._price` prefers it over the module
    level dry run, which is what keeps a unit test off the subprocess without a
    static price table anywhere (T-03-04: a stale table under-counts, and
    under-counting makes the REQ-009 breaker trip late -- the one direction that
    costs money).

    Args:
        fail_mode: the port's four-mode failure vocabulary. Constructor-only,
            per D-09: the code under test must not be able to tell a configured
            fake from a live adapter having a bad day.
        polls_until_complete: how many `poll()` calls return a non-terminal
            record before `completed`. Default 1 walks `queued` -> `completed`;
            2 walks `queued` -> `in_progress` -> `completed`. Both sequences
            were observed live.
        result_url: override the observed CDN URL, so a test can point the
            pipeline's download step at a local file without a network call.
    """

    # PLACEHOLDER: no error body has ever been observed from this CLI. Saying so
    # in the payload beats guessing a code -- a caller that switches on
    # `payload["error"]["code"]` fails visibly here rather than silently live.
    error_payload = {"error": "PLACEHOLDER_no_higgsfield_error_body_observed"}
    # None, not 4xx-looking: this is a subprocess. There is no HTTP status to
    # observe, and inventing one would model a transport the integration
    # does not use.
    error_status = None

    def __init__(
        self,
        fail_mode: FailMode = "none",
        *,
        polls_until_complete: int = 1,
        result_url: str | None = None,
    ) -> None:
        super().__init__(fail_mode)
        self._n = 0
        self._result_url = result_url if result_url is not None else OBSERVED_RESULT_URL
        self._polls_until_complete = polls_until_complete
        #: job_id -> {"request": ..., "polls": int}
        self.submitted: dict[str, dict[str, Any]] = {}

    # -- ids ----------------------------------------------------------------

    def _next_job_id(self) -> str:
        self._n += 1
        if self._n == 1:
            return OBSERVED_JOB_ID
        return str(uuid.uuid5(_ID_NAMESPACE, str(self._n)))

    # -- GenerationPort -----------------------------------------------------

    def cost(self, job_type: str, prompt: str, **params: Any) -> Decimal:
        """
        The dry-run price in CREDITS. Creates no job, spends none.

        Observed envelope is `{"credits": <number>}` and the adapter returns
        `Decimal(str(...))` from it; this returns the Decimal directly for the
        same reason -- the value ends up in a money column.
        """
        self._record("cost", job_type=job_type, prompt=prompt, params=params)
        self._fail_if_configured()
        return OBSERVED_CREDITS

    def submit(self, request: dict) -> dict:
        """Create a job. Returns the adapter's normalization of `["<uuid>"]`."""
        self._record("submit", request=request)
        self._fail_if_configured()

        if self._partial:
            # Accepted-looking, unusable: the CLI printed an array and there was
            # nothing in it. The EMPTINESS is not an observed failure body --
            # nothing has ever been observed -- but it introduces no invented
            # KEY, which is the part the grounding test can check. The caller
            # cannot poll this, and `generate_variant` must notice before it
            # writes 'running' or enters the poll loop.
            return {"job_id": None, "job_ids": [], "raw": []}

        job_id = self._next_job_id()
        self.submitted[job_id] = {"request": dict(request), "polls": 0}
        # `raw` is the VERBATIM document: an array of bare id strings.
        return {"job_id": job_id, "job_ids": [job_id], "raw": [job_id]}

    def poll(self, job_id: str) -> dict:
        """Read one job's record. A single object, never an array."""
        self._record("poll", job_id=job_id)
        self._fail_if_configured()

        if self._partial:
            # Terminal, with nothing to fetch. `result_url` is null on every
            # observed non-terminal record, so a null here is a shape the CLI
            # genuinely produces -- what makes it a partial write is that it
            # arrives alongside `completed`.
            return self._record_for(job_id, status="completed", result_url=None)

        job = self.submitted.get(job_id)
        if job is None:
            # An error, not an empty result: a poll loop that reads "no such
            # job" as "not ready yet" spins until its timeout and reports the
            # wrong cause. `HiggsfieldCLIError` is the type the real adapter
            # raises on any nonzero exit; the MESSAGE is PLACEHOLDER because no
            # stderr for this case has ever been captured.
            raise HiggsfieldCLIError(
                f"PLACEHOLDER (no live stderr observed for this case): "
                f"`generate get {job_id}` names no job this fake issued."
            )

        job["polls"] += 1
        if job["polls"] > self._polls_until_complete:
            return self._record_for(job_id, status="completed", result_url=self._result_url)

        # `queued` first, then `in_progress` -- the observed order. Both carry a
        # null `result_url` and a null `min_result_url`.
        status = "queued" if job["polls"] == 1 else "in_progress"
        return self._record_for(job_id, status=status, result_url=None)

    # -- the record ---------------------------------------------------------

    def _record_for(
        self, job_id: str, *, status: str, result_url: str | None
    ) -> dict[str, Any]:
        """
        Build a `generate get` record. Keys and their nesting are the observed
        ones; only `id`, `status`, `result_url` and `min_result_url` vary,
        because those are the only fields observed to differ across the three
        captured records of the same job.
        """
        return {
            "created_at": OBSERVED_CREATED_AT,
            "display_name": OBSERVED_DISPLAY_NAME,
            "id": job_id,
            "job_type": "text2image_soul_v2",
            "min_result_url": OBSERVED_MIN_RESULT_URL if result_url else None,
            # A COPY: a caller that mutates the record it polled must not be
            # able to change what the next poll returns.
            "params": {**OBSERVED_PARAMS, "style": dict(OBSERVED_PARAMS["style"])},
            "result_url": result_url,
            "status": status,
        }
