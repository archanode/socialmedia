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

import dataclasses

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


#: Words that may never be asked of the image model, even through the ONE
#: structured path REQ-025 was amended to allow (D-68).
#:
#: The amendment covers the caption-side COPY BLOCK -- headline and CTA -- and
#: nothing else. The logo lockup stays composited, because it is the element a
#: viewer recognises instantly and the one whose corruption is unmistakable:
#: `config/assets/brand/ginrummysuper/logo.png` is an exact artifact with a
#: misuse-and-restrictions document behind it, and "close enough" is not a state
#: a brand mark has. A model asked for a wordmark will draw something
#: wordmark-SHAPED, which is worse than drawing nothing.
_LOGO_WORDS: frozenset[str] = frozenset(
    {"logo", "logos", "lockup", "wordmark", "watermark", "brandmark", "emblem"}
)


#: The share of the frame the composited lockup occupies, stated to the model so
#: it composes AROUND the mark instead of under it.
#:
#: MEASURED, 2026-09-21, from the failure it exists to stop. Item 34 died four
#: times on `text_fidelity` and took the whole 09-28 slot with it. Every other
#: gate passed; the only complaint was one missing `?`. Looking at the rejected
#: frames explains both halves: `_paste_logo` stamps the mark bottom-right with
#: no knowledge of where the model put its type, and the Designer's standing
#: direction for channel 4 puts the copy panel "in the lower part of the frame"
#: -- so the two were aimed at the same corner by two authors who never met.
#: Variant 91 lost the `?`; variant 90 lost the end of BOTH lines, and the
#: transcriber read the lockup's own pink heart as a word in the sentence
#: ("Remember the 7 of hearts that (heart) threw away three turns back").
#:
#: Deterministic, which is why regeneration could never fix it: the layout does
#: not vary between attempts, so the mark lands on the words every time.
#:
#: WHY A SINGLE PAIR OF NUMBERS AND NOT THE REAL BOX. `_paste_logo` sizes the
#: mark at `logo_width_ratio` (0.18) of the frame WIDTH; its height follows the
#: logo's own aspect, which is per-asset and varies a lot -- ginrummysuper 1.01,
#: word-match 0.83, clickbid 0.26. This instruction is built where no brand kit
#: is in scope, so the figures below are the WORST CASE across the shipped kits
#: and the shipped aspects, rounded up. `tests/test_generation_brief.py` asserts
#: that they still bound every kit, so a new logo with a taller aspect fails a
#: test rather than quietly reintroducing the collision -- the eighth instance
#: of "a constant that is right with one asset and wrong with two".
#:
#: THE HEIGHT WAS WRONG ON THE FIRST ATTEMPT AND THE TRIPWIRE IS WHY IT IS NOT
#: NOW. 0.17 was derived from ginrummysuper's square mark on a 4:5 frame
#: (0.18 x 1.01 x 4/5 = 0.146) and shipped without checking the SQUARE layout,
#: where the same mark needs 0.18 x 1.01 = 0.183 -- the test failed on
#: `frame2-ginrummysuper` before this line was ever sent to a model. The two
#: ratios are equal because the worst case makes them equal: a square logo on a
#: square frame. On a 4:5 or 9:16 the box is generous, and generous is the
#: cheap direction -- it costs a little composition room, where understating it
#: costs the post.
LOGO_KEEPOUT_WIDTH_RATIO = 0.20
LOGO_KEEPOUT_HEIGHT_RATIO = 0.20


@dataclasses.dataclass(frozen=True)
class RenderText:
    """
    The copy block the image model is permitted to draw, and nothing else.

    A TYPED request rather than free prose, and that distinction is the whole
    reason REQ-025 could be amended without becoming "anything goes". The
    instruction sent to the model is built HERE, from these fields, by
    `_render_text_instruction`. A caller cannot phrase it, so a caller cannot
    phrase it into asking for a logo, a watermark, or a second sentence nobody
    reviewed -- and because the exact strings are known, they can be checked
    against the rendered pixels afterwards, which free prose could never be.

    `treatment` is the Designer's standing typographic direction for the channel
    (weight, case, placement, contrast). It is DIRECTION, not content: it is
    scanned for the same forbidden words as everything else, and it cannot
    introduce text of its own because only `headline` and `cta` are quoted.
    """

    headline: str
    cta: str | None = None
    treatment: str | None = None

    def expected_strings(self) -> tuple[str, ...]:
        """Exactly what must appear in the image, for the fidelity gate."""
        return tuple(t for t in (self.headline, self.cta) if t and t.strip())


def _refuse_logo_request(text: str, *, where: str) -> None:
    """The one thing the amendment does not cover, refused wherever it appears."""
    words = set(re.findall(r"[a-z]+", str(text).casefold()))
    hit = sorted(words & _LOGO_WORDS)
    if hit:
        raise GenerationBriefRefused(
            f"{where} asks the image model for {hit[0]!r}. REQ-025 was amended "
            f"(D-68) for the caption-side copy block ONLY -- headline and CTA. "
            f"The logo lockup is composited after generation and always will "
            f"be: it is an exact artifact with a misuse policy behind it, and a "
            f"model asked for a wordmark draws something wordmark-SHAPED, which "
            f"is worse than drawing nothing. Describe the copy; "
            f"generation/compositing.py places the mark.",
            marker=hit[0],
        )


def _render_text_instruction(render_text: RenderText) -> str:
    """
    The ONE place a text-render instruction is phrased. Built, never accepted.

    Every string it interpolates has been through `_refuse_logo_request`, and
    the quoted content is exactly `headline` and `cta` -- so what the model is
    asked to draw is what the fidelity gate will look for, character for
    character. That correspondence is the amendment's safety property: it is not
    "the model is good at text now", it is "we know exactly what should be
    there, so we can tell when it is not".
    """
    parts = [
        "Render the following text INTO the image, spelled exactly as written, "
        "correctly kerned and clearly legible against whatever sits behind it. "
        "Compose the scene so the text has room: leave clean, uncluttered space "
        "for it and light that area so the type reads at a glance.",
        f'Headline, exactly: "{render_text.headline}"',
    ]
    if render_text.cta:
        parts.append(
            f'Call to action, smaller, beneath the headline, exactly: '
            f'"{render_text.cta}"'
        )
    if render_text.treatment:
        parts.append(f"Typographic direction: {render_text.treatment}")
    parts.append(
        "Render no other words of any kind. No logo, no wordmark, no watermark, "
        "no signature, no UI, no captions beyond the lines quoted above."
    )
    # The corner the mark will land in, named so the type is composed around it.
    # This is the same fact as the sentence above -- the lockup is ours and is
    # added afterwards -- stated as GEOMETRY rather than as a prohibition,
    # because "do not draw a logo" and "leave room for the logo" are different
    # instructions and only the second one prevents an occlusion.
    parts.append(
        f"The brand lockup is composited into the BOTTOM-RIGHT corner after you "
        f"render, so treat that corner as occupied: keep a clear box roughly "
        f"{round(LOGO_KEEPOUT_WIDTH_RATIO * 100)}% of the frame's width and "
        f"{round(LOGO_KEEPOUT_HEIGHT_RATIO * 100)}% of its height, in the "
        f"bottom-right, inset from both edges by the same margin as the type. "
        f"No glyph, no panel, no band and no scene element that matters may "
        f"enter it. If a line of type will not fit beside that box, break the "
        f"line earlier or narrow the panel -- do not run the type underneath it."
    )
    return " ".join(parts)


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
    job_type: str,
    scene_prompt: str,
    *,
    render_text: RenderText | None = None,
    **params: Any,
) -> dict[str, Any]:
    """
    Build the one legal shape of a generation request. Raises, or returns a dict.

    The returned dict is what `GenerationPort.submit` receives and what is
    persisted verbatim into `generation_jobs.request_json`, so the record of
    what was asked for is the same object that was asked with -- there is no
    second, prettier copy that could drift from the request actually sent.

    `render_text`, and why this is not a hole in REQ-025 (D-68)
    ------------------------------------------------------------
    The invariant originally read: text, logo and CTA are composited after
    generation, never requested from the model, because "even the best
    text-rendering model is probabilistic". It was amended on 2026-09-10 against
    a measured A/B on this asset's own brand -- same scene, same copy, one
    composited and one model-rendered, both at 1856x2304 and judged by the
    operator at full resolution. The model-rendered version spelled the headline
    and CTA correctly with clean kerning and lit the scene FOR the type; the
    composited one painted white type onto a near-white plate and overflowed its
    band. The operator's ruling: use the model "whenever doing images with text
    overlay".

    What keeps the amendment narrow is that the free-form path is UNCHANGED.
    `scene_prompt` is still refused if it contains a text-render marker, and the
    vendor params are still refused, exactly as before -- so an agent still
    cannot talk its way into rendered text. The only way to get text into an
    image is this typed argument, whose instruction is BUILT here from named
    fields rather than accepted as prose. Two things follow, and both are the
    point:

      * a caller cannot phrase the request, so it cannot phrase it into a logo,
        a watermark, or a line nobody reviewed; and
      * the exact strings are known, so `qa_gates` can check the rendered pixels
        against them at full resolution and refuse a mismatch. The old rule
        prevented garbled text by never asking for text. This one asks, then
        verifies -- which is a weaker guarantee only if the verification is
        weaker than "never", and a full-resolution string comparison is not.

    The LOGO is excluded and stays composited. See `_LOGO_WORDS`.

    Raises:
        GenerationBriefRefused: the scene prompt, or any vendor param name or
            value, asks the model to render text; or `render_text` asks for a
            logo.
        ValueError: an empty job type or scene prompt.
    """
    if not job_type or not job_type.strip():
        raise ValueError("job_type is required (e.g. 'text2image_soul_v2')")
    if not scene_prompt or not scene_prompt.strip():
        raise ValueError(
            "scene_prompt is required. An empty prompt is not a cheap "
            "generation, it is an unpredictable one that still costs credits."
        )

    # UNCHANGED, and deliberately checked before the amendment is applied: the
    # SCENE must remain a scene. A prompt that describes lettering is refused
    # whether or not this call also carries a legal `render_text`, so the typed
    # path adds a capability without widening the free-form one.
    _refuse_text_render(scene_prompt)
    _refuse_text_render_params(params)

    prompt = scene_prompt
    if render_text is not None:
        if not render_text.headline or not render_text.headline.strip():
            raise ValueError(
                "render_text requires a headline. An empty one asks the model "
                "to render nothing in particular, which is how a caption-shaped "
                "smudge gets into a frame."
            )
        for field, value in (
            ("headline", render_text.headline),
            ("cta", render_text.cta),
            ("treatment", render_text.treatment),
        ):
            if value:
                _refuse_logo_request(value, where=f"render_text.{field}")
        prompt = f"{scene_prompt} {_render_text_instruction(render_text)}"

    return {"job_type": job_type, "prompt": prompt, **params}
