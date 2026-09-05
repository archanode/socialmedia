"""
REQ-025's choke point: the ONE place a generation prompt is constructed.

Why a builder that refuses, rather than a validator that warns
---------------------------------------------------------------
REQ-025 says all text, logo and CTA are composited programmatically after
generation, never requested from the image model. The reason is not aesthetic:
diffusion models produce text that is confidently wrong -- transposed letters,
invented glyphs, a warped logo -- and a garbled brand name on a live post is a
brand-safety failure that the QA gates can only catch AFTER the credits are
spent. Refusing at construction is the cheap end of that loop.

The shape mirrors `connectors/payload_builders.py`'s `_reject_disclosure_override`
/ `_reject_link_medium`: a static deny-list checked at the single point through
which every request is built. Its virtue is that it is checkable from OUTSIDE --
`tests/test_no_text_render_bypass.py` walks the AST of `generation/` and
`orchestrator/` and asserts that no other call site constructs the `prompt` a
`GenerationPort.submit` receives. A rule enforced only by everyone remembering
to call the helper is a convention; a rule plus a structural test that nothing
bypasses it is a control.

On the deny-list's limits, stated honestly
-------------------------------------------
This is a substring deny-list. It catches the phrasings a copywriter or an agent
actually writes, which is the realistic threat (T-03-03: a prompt smuggles a
render-text instruction past the gate). It does NOT catch a determined
paraphrase -- "spell out the brand" in a language it does not know, say. That is
why the vision-QA gate independently checks `garbled_text` on the rendered
image: two controls at different layers, neither claiming to be complete. Do not
read the deny-list as a proof of absence.

The prompt is not the only thing that reaches the model (WR-03)
----------------------------------------------------------------
`**params` is forwarded verbatim into argv by `higgsfield_cli._param_args` --
`{"aspect_ratio": "1:1"}` becomes `["--aspect-ratio", "1:1"]` -- so a param is a
second door into the same model, and for a whole phase nothing looked at it.
`params` originates in `ItemBrief.params`, which is Phase 5's calendar, which is
machine-generated: not an operator typo, a generated value. Both the NAME and
the stringified VALUE now go through the same refusal. The name needs its own
list because parameter names are a different grammar from sentences -- nobody
writes `--text-that-says`, they write `--text`, and the value it carries ("GIN
RUMMY SUPER") contains no marker phrase at all.
"""

from __future__ import annotations

import re
from typing import Any

#: Phrasings that ask the model to render literal text into the image.
#:
#: Every entry is a phrasing observed in real prompt-writing, not a
#: hypothetical. Additions are welcome and cheap. Removals are not -- an entry
#: that seems to be producing false refusals is usually a signal to reword the
#: scene prompt, because a scene prompt that genuinely needs these words is
#: describing text.
_TEXT_RENDER_MARKERS: tuple[str, ...] = (
    "text that says",
    "with the caption",
    "logo reading",
    "words on the image",
    "written text",
    "typography reading",
    "render the text",
    "text overlay",
    "text overlays",
    "the words",
    "sign that reads",
    "sign reading",
    "banner reading",
    "label reading",
    "spell out",
    "watermark",
    "watermarked",
    "subtitle",
    "subtitles",
    "caption text",
    "add text",
    "with text",
)

#: One precompiled alternation over word-bounded, `re.escape`d literals.
#:
#: The word boundaries are the whole reason this is a regex rather than a
#: `marker in lowered` loop, and the case that forces it is real: `"with text"`
#: is a substring of `"with textured linen"`, and `"add text"` of `"add
#: textural depth"` -- both perfectly ordinary scene descriptions that a plain
#: substring check refuses. A gate with false refusals gets worked around, and
#: a worked-around gate protects nothing. `\b` at BOTH ends is what makes
#: `"textured"` not match `"text"`, which is why plurals that matter
#: (`subtitles`, `text overlays`) are listed explicitly rather than left to a
#: trailing-`s` pattern nobody would remember to maintain.
#:
#: No backtracking hazard: every branch is an escaped literal, so this is a
#: linear scan whatever an operator types.
_MARKER_RE = re.compile(
    r"\b(?:" + "|".join(re.escape(m) for m in _TEXT_RENDER_MARKERS) + r")\b"
)


#: Param NAMES that ask for rendered text, matched word-by-word after splitting
#: on `_`.
#:
#: A separate list from `_TEXT_RENDER_MARKERS` because a parameter name is a
#: different grammar from a sentence: nobody writes `--text-that-says`, they
#: write `--text` or `--caption`, and neither is in the phrase list. WR-03's
#: worked example -- `params={"text": "GIN RUMMY SUPER"}` -- is caught by THIS
#: list and by nothing else, because the value "GIN RUMMY SUPER" is not a marker
#: phrase either.
#:
#: `logo` and `label` are here for the same reason REQ-025 names them: they are
#: composited after generation, so a vendor flag asking the model for one is the
#: request the invariant forbids, whatever it is called.
_TEXT_PARAM_WORDS: frozenset[str] = frozenset(
    {
        "text",
        "texts",
        "caption",
        "captions",
        "subtitle",
        "subtitles",
        "watermark",
        "watermarks",
        "typography",
        "lettering",
        "word",
        "words",
        "wordmark",
        "logo",
        "logos",
        "label",
        "labels",
    }
)
# Deliberately NOT here: `overlay`. `text_overlay` already splits to `text`, so
# the realistic spelling is covered, and a bare `--overlay` is plausibly an
# ordinary compositing flag. Same false-refusal argument the phrase list makes:
# a gate that refuses legitimate work gets worked around, and a worked-around
# gate protects nothing.


class GenerationBriefRefused(ValueError):
    """
    A brief was constructed that REQ-025 forbids. Never caught-and-continued.

    A `ValueError` subclass rather than a bespoke root exception so that a
    caller doing the obvious wrong thing -- a bare `except ValueError` around
    brief construction -- at least does not silently swallow it into a
    generation that proceeds anyway. Callers that mean to handle this handle
    THIS type; the pipeline deliberately does not handle it at all and lets it
    abort the stage before a single credit is spent.
    """

    reason = "text_render_instruction"

    def __init__(self, message: str, *, marker: str | None = None) -> None:
        super().__init__(message)
        #: The exact deny-list entry that fired. Surfaced so an operator reading
        #: a dead_letter row learns which phrase to rewrite, rather than being
        #: told only that "the prompt was rejected".
        self.marker = marker


def _refuse_text_render(scene_prompt: str) -> None:
    # casefold(), not lower(): lower() leaves some non-ASCII forms unmatched,
    # and a prompt is operator/agent-authored free text, not an identifier.
    hit = _MARKER_RE.search(scene_prompt.casefold())
    if hit is not None:
        marker = hit.group(0)
        raise GenerationBriefRefused(
            f"generation brief contains a text-render instruction ({marker!r}). "
            f"REQ-025: all text, logo and CTA are composited programmatically "
            f"after generation, never requested from the model -- generated "
            f"lettering is confidently wrong often enough that a garbled brand "
            f"name reaching a live post is a question of when, not whether. "
            f"Describe the SCENE; generation/compositing.py adds the words.",
            marker=marker,
        )


def _refuse_text_render_params(params: dict[str, Any]) -> None:
    """
    The same refusal, over the vendor passthrough. WR-03.

    `build_generation_brief` gated `scene_prompt` and then returned
    `{..., **params}` untouched, and `higgsfield_cli._param_args` forwards every
    one of those verbatim to argv: `{"aspect_ratio": "1:1"}` becomes
    `["--aspect-ratio", "1:1"]`. So `params` reaches the model exactly as the
    prompt does, and nothing looked at it. That is a hole in the choke point
    that claims to BE the choke point -- and `params` is caller-supplied all the
    way from `ItemBrief.params`, i.e. from Phase 5's calendar, which is itself
    machine-generated.

    Both halves are checked, because they are two spellings of one request:

      * the VALUE, against the same phrase list the prompt is checked against,
        via `str(value)` -- which is precisely what `_param_args` sends, so
        there is no shape (list, dict, number) that reaches argv unexamined
        while the check looked at something else;
      * the NAME, against `_TEXT_PARAM_WORDS`. A param called `text` carrying
        "GIN RUMMY SUPER" contains no marker phrase anywhere; the name is the
        only place the request is visible.
    """
    for key, value in params.items():
        if value is None:
            # `_param_args` skips these, so they never reach the model.
            continue

        words = {part for part in str(key).casefold().split("_") if part}
        offending = words & _TEXT_PARAM_WORDS
        if offending:
            raise GenerationBriefRefused(
                f"generation parameter {key!r} asks the model to render text. "
                f"REQ-025: all text, logo and CTA are composited "
                f"programmatically after generation, never requested from the "
                f"model. Every param here is forwarded verbatim to the CLI as "
                f"`--{str(key).replace('_', '-')}`, so this is the same request "
                f"as putting it in the prompt, made through a different door.",
                marker=sorted(offending)[0],
            )

        hit = _MARKER_RE.search(str(value).casefold())
        if hit is not None:
            raise GenerationBriefRefused(
                f"generation parameter {key!r} carries a text-render "
                f"instruction ({hit.group(0)!r}). REQ-025: describe the SCENE; "
                f"generation/compositing.py adds the words. A param value is "
                f"forwarded to the model verbatim, so it is not a safer place "
                f"to put this than the prompt.",
                marker=hit.group(0),
            )


def build_generation_brief(
    job_type: str, scene_prompt: str, **params: Any
) -> dict[str, Any]:
    """
    Build the one legal shape of a generation request. Raises, or returns a dict.

    The returned dict is what `GenerationPort.submit` receives and what is
    persisted verbatim into `generation_jobs.request_json`, so the record of
    what was asked for is the same object that was asked with -- there is no
    second, prettier copy that could drift from the request actually sent.

    Raises:
        GenerationBriefRefused: the scene prompt, or any vendor param name or
            value, asks the model to render text.
        ValueError: an empty job type or scene prompt.
    """
    if not job_type or not job_type.strip():
        raise ValueError("job_type is required (e.g. 'text2image_soul_v2')")
    if not scene_prompt or not scene_prompt.strip():
        raise ValueError(
            "scene_prompt is required. An empty prompt is not a cheap "
            "generation, it is an unpredictable one that still costs credits."
        )

    _refuse_text_render(scene_prompt)
    _refuse_text_render_params(params)

    return {"job_type": job_type, "prompt": scene_prompt, **params}
