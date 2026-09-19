r"""
REQ-026: every video's audio is generated or silent, and provably so.

The verification contract has two clauses and they need different kinds of test.

  1. "every video artifact's audio track traces to a controlled-rights source
     recorded in `generation_jobs`" -- a STRUCTURAL property. `AssemblyPlan`
     accepts `SILENT` or `generation_job:<id>` and nothing else, and
     `generate_voiceover` is the only producer of the second shape. Tested at
     the boundary, with the fake port, including that the ledger row lands
     BEFORE the platform call.

  2. "no publish payload references a platform-native audio id" -- a claim about
     code that DOES NOT EXIST, which no functional test can make. That needs a
     static scan, and the scan is written in `test_permission_discipline.py`'s
     style for its reason: a rule enforced by everybody remembering it is a
     convention, and a rule plus a structural test that nothing bypasses it is
     a control.

Why the clause matters more here than it looks
------------------------------------------------
TikTok's Commercial Music Library is cleared for TikTok ONLY and the clearance
dies the moment a creative is cross-posted `[V]`. This architecture cross-posts
every creative to three channels. So the failure mode is not "we used a track we
should not have" -- it is a track that was perfectly legal on the platform it
came from becoming an infringement on the second channel, discovered after
publication, when it is no longer removable.
"""

from __future__ import annotations

import ast
import json
import pathlib
from decimal import Decimal

import pytest

from generation import assembly, voices
from generation.assembly import SILENT, AssemblyPlan, AudioRightsRefused
from generation.voices import (
    TTS_JOB_TYPE,
    Voiceover,
    VoicesUnavailable,
    generate_voiceover,
    silent_track,
)

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]

SCRIPT = "Deal, meld, knock. Gin Rummy Super is free to play."
VOICE_ID = "e2a2d2e6-9ed2-59cd-82af-feaa27f8a678"  # 'Grady', a preset


# ---------------------------------------------------------------------------
# The fake port, grounded on the live envelopes measured 2026-09-03
# ---------------------------------------------------------------------------


class FakeVoicePort:
    """
    `generate cost text2speech_v2 ...` -> `{"credits": 0.15}`, measured live.

    `submit` returns the adapter's normalization of the CLI's bare-id array and
    `poll` returns a single object, because that asymmetry is what the real
    adapter does and a fake that smooths it over tests a layer nothing uses.
    """

    def __init__(self, audio_file: pathlib.Path, *, credits: str = "0.15") -> None:
        self.audio_file = audio_file
        self.credits = Decimal(credits)
        self.calls: list[str] = []
        self.cost_calls: list[dict] = []
        self.submitted: list[dict] = []

    def cost(self, job_type, prompt, **params):
        self.calls.append("cost")
        self.cost_calls.append({"job_type": job_type, "prompt": prompt, **params})
        return self.credits

    def submit(self, request):
        self.calls.append("submit")
        self.submitted.append(dict(request))
        return {"job_id": "vo-1", "job_ids": ["vo-1"], "raw": ["vo-1"]}

    def poll(self, job_id):
        self.calls.append("poll")
        return {
            "id": job_id,
            "status": "completed",
            "result_url": self.audio_file.as_uri(),
            "job_type": TTS_JOB_TYPE,
        }


@pytest.fixture()
def audio_file(tmp_path) -> pathlib.Path:
    path = tmp_path / "tts.mp3"
    path.write_bytes(b"ID3fake-mp3-bytes")
    return path


@pytest.fixture(autouse=True)
def local_file_download(monkeypatch):
    """`httpx` does not speak `file://`; the slow live test covers the real path."""
    import urllib.request

    from generation import pipeline

    def fake_download(url: str, dest: pathlib.Path) -> pathlib.Path:
        dest.parent.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(url) as fh:  # noqa: S310 - file:// in-test only
            dest.write_bytes(fh.read())
        return dest

    monkeypatch.setattr(pipeline, "_download", fake_download)


@pytest.fixture()
def variant(clean_b5_tables, db_conn):
    asset_id = db_conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES ('ginrummysuper', 'Gin Rummy Super', 'mobile gaming', 'active') "
        "RETURNING id"
    ).fetchone()[0]
    item_id = db_conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) "
        "VALUES (%s, 'video_post', 'planned') RETURNING id",
        (asset_id,),
    ).fetchone()[0]
    variant_id = db_conn.execute(
        "INSERT INTO content_variants (content_item_id, label) "
        "VALUES (%s, 'v1') RETURNING id",
        (item_id,),
    ).fetchone()[0]
    return asset_id, variant_id


# ---------------------------------------------------------------------------
# Clause 1: the rights trace is a ROW, written before the call
# ---------------------------------------------------------------------------


def test_a_voiceover_writes_a_generation_jobs_row_naming_the_voice(
    variant, db_conn, audio_file, tmp_path
):
    asset_id, variant_id = variant
    port = FakeVoicePort(audio_file)

    result = generate_voiceover(
        db_conn,
        variant_id=variant_id,
        script=SCRIPT,
        voice=VOICE_ID,
        port=port,
        dest=tmp_path / "vo.mp3",
    )

    assert isinstance(result, Voiceover)
    assert result.audio_path.read_bytes() == b"ID3fake-mp3-bytes"

    row = db_conn.execute(
        "SELECT provider, model, status, cost_usd, request_json "
        "FROM generation_jobs WHERE id = %s",
        (result.generation_job_id,),
    ).fetchone()
    provider, model, status, cost_usd, request_json = row

    assert provider == "higgsfield"
    assert model == TTS_JOB_TYPE
    assert status == "completed"
    assert Decimal(str(cost_usd)) == result.cost_usd

    payload = request_json if isinstance(request_json, dict) else json.loads(request_json)
    # The voice is IN the row. Which voice said it is part of the rights
    # question, not decoration.
    assert payload["voice_id"] == VOICE_ID
    assert payload["voice_type"] == "preset"
    assert payload["prompt"] == SCRIPT
    # One key answers the rights question without knowing that this job type
    # implies generated audio.
    assert payload["audio_rights"] == "generated"
    assert payload["cost"]["rate_ratified"] is False


def test_the_ledger_row_is_written_before_the_platform_call(
    variant, db_conn, audio_file, tmp_path
):
    """
    REQ-009, observed AT CALL TIME rather than counted afterwards.

    Counting rows after the fact is satisfied by a version that writes them at
    the end -- which is exactly the version that loses the accounting for the
    call that crashed, and a crashed call still spent the credits.
    """
    asset_id, variant_id = variant
    observed: list[int] = []

    class LedgerWatchingPort(FakeVoicePort):
        def submit(self, request):
            observed.append(
                db_conn.execute(
                    "SELECT count(*) FROM cost_ledger WHERE asset_id = %s",
                    (asset_id,),
                ).fetchone()[0]
            )
            return super().submit(request)

    port = LedgerWatchingPort(audio_file)
    generate_voiceover(
        db_conn,
        variant_id=variant_id,
        script=SCRIPT,
        voice=VOICE_ID,
        port=port,
        dest=tmp_path / "vo.mp3",
    )

    assert observed == [1], "the ledger row must exist before submit() is reached"


def test_the_returned_audio_source_is_what_assembly_accepts(
    variant, db_conn, audio_file, tmp_path
):
    """
    The pair, not a bare path.

    Handing back only a file would leave the caller to compose the
    `generation_job:<id>` string, which is precisely the step somebody skips --
    and a caller who skips it cannot build a plan at all, which is the point.
    """
    _, variant_id = variant
    result = generate_voiceover(
        db_conn,
        variant_id=variant_id,
        script=SCRIPT,
        voice=VOICE_ID,
        port=FakeVoicePort(audio_file),
        dest=tmp_path / "vo.mp3",
    )

    assert result.audio_source == f"generation_job:{result.generation_job_id}"

    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"placeholder")
    plan = AssemblyPlan(
        clips=(clip,),
        audio_source=result.audio_source,
        audio_path=result.audio_path,
    )
    assert plan.audio_source == result.audio_source


def test_the_priced_dry_run_carries_the_voice_params(
    variant, db_conn, audio_file, tmp_path
):
    """
    Priced with the SAME params the job is submitted with.

    `text2speech_v2` requires variant, voice_id and voice_type, and the model's
    own rule ties the prompt length limit to the variant -- so a price quoted
    without them is a price for a different job.
    """
    _, variant_id = variant
    port = FakeVoicePort(audio_file)
    generate_voiceover(
        db_conn,
        variant_id=variant_id,
        script=SCRIPT,
        voice=VOICE_ID,
        port=port,
        dest=tmp_path / "vo.mp3",
    )

    priced = port.cost_calls[0]
    submitted = port.submitted[0]
    assert priced["job_type"] == TTS_JOB_TYPE
    for key in ("variant", "voice_id", "voice_type"):
        assert priced[key] == submitted[key]


def test_an_unavailable_tts_feature_raises_its_own_type(
    variant, db_conn, audio_file, tmp_path
):
    """
    `VoicesUnavailable`, so the caller falls back to silence rather than
    looking for audio elsewhere. That reach is the failure REQ-026 prevents.
    """
    from generation.higgsfield_cli import HiggsfieldCLIError

    _, variant_id = variant

    class NoTTSPort(FakeVoicePort):
        def cost(self, job_type, prompt, **params):
            raise HiggsfieldCLIError("unknown job type")

    with pytest.raises(VoicesUnavailable) as excinfo:
        generate_voiceover(
            db_conn,
            variant_id=variant_id,
            script=SCRIPT,
            voice=VOICE_ID,
            port=NoTTSPort(audio_file),
        )
    assert "silence" in str(excinfo.value)


def test_silence_is_a_first_class_option_not_an_absence():
    source, path = silent_track()
    assert source == SILENT
    assert path is None
    # And it is what `AssemblyPlan` defaults to, so a plan nobody thought about
    # is silent rather than arbitrary.
    assert AssemblyPlan.__dataclass_fields__["audio_source"].default == SILENT


def test_there_is_no_third_audio_path(tmp_path):
    """The plan's own words: audio_source is one of two shapes, or it raises."""
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"placeholder")

    for rejected in (
        "tiktok_music:7284719",
        "trending_audio",
        "commercial_music_library:abc",
        "./downloads/some-track.mp3",
        "",
    ):
        with pytest.raises(AudioRightsRefused):
            AssemblyPlan(
                clips=(clip,),
                audio_source=rejected,
                audio_path=tmp_path / "track.m4a",
            )


# ---------------------------------------------------------------------------
# Clause 2: the static scan, over a region this test delimits
# ---------------------------------------------------------------------------

#: Packages that build or send anything to a platform.
SCANNED_PACKAGES = ("generation", "connectors", "publish")

#: Identifiers and data literals that would mean a platform-native audio id.
#:
#: Every entry names a PLATFORM'S handle for someone else's recording. None of
#: them can appear in a payload we build without the rights question having been
#: answered somewhere other than `generation_jobs`.
FORBIDDEN_AUDIO_TOKENS = (
    "trending_audio",
    "trending_sound",
    "music_id",
    "sound_id",
    "audio_id",
    "original_sound",
    "music_library",
    "commercial_music",
    "tiktok_music",
    "spotify_track",
    "uses_trend_audio_id",
)


def _scanned_files() -> list[pathlib.Path]:
    files: list[pathlib.Path] = []
    for package in SCANNED_PACKAGES:
        files.extend(sorted((REPO_ROOT / package).rglob("*.py")))
    assert files, "the audio-rights scan found no files -- the scan itself is broken"
    return files


def _docstring_ids(tree: ast.AST) -> set[int]:
    ids: set[int] = set()
    for node in ast.walk(tree):
        body = getattr(node, "body", None)
        if not isinstance(body, list) or not body:
            continue
        first = body[0]
        if (
            isinstance(first, ast.Expr)
            and isinstance(first.value, ast.Constant)
            and isinstance(first.value.value, str)
        ):
            ids.add(id(first.value))
    return ids


def _prose_ids(tree: ast.AST) -> set[int]:
    """
    String constants that are PROSE, not data: docstrings and raise messages.

    This is the delimitation, and it is the whole reason the scan is meaningful.
    `generation/assembly.py`'s refusal message says "TikTok's Commercial Music
    Library is cleared for TikTok ONLY" -- naming the thing in order to forbid
    it. A scan that flagged that would be a scan whose only fix is to stop
    explaining the rule, and HANDOFF's standing lesson is that you never search
    a region you did not delimit.

    Comments never reach here at all: `ast` discards them, which is why this is
    an AST scan and not a `grep`.
    """
    ids = _docstring_ids(tree)
    for node in ast.walk(tree):
        if isinstance(node, (ast.Raise, ast.Assert)):
            for child in ast.walk(node):
                if isinstance(child, ast.Constant) and isinstance(child.value, str):
                    ids.add(id(child))
    return ids


def _normalize(text: str) -> str:
    return "".join(c if c.isalnum() else "_" for c in text.lower())


def audio_identifiers(tree: ast.Module) -> list[tuple[str, str]]:
    """
    Every identifier and data literal a payload could carry, with its kind.

    Names, attributes, keyword-argument names, dict keys and non-prose string
    constants -- the positions in which a platform audio id would actually have
    to appear in order to be sent.
    """
    prose = _prose_ids(tree)
    found: list[tuple[str, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            found.append(("name", node.id))
        elif isinstance(node, ast.Attribute):
            found.append(("attribute", node.attr))
        elif isinstance(node, ast.keyword) and node.arg:
            found.append(("keyword", node.arg))
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            found.append(("definition", node.name))
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            if id(node) not in prose:
                found.append(("literal", node.value))
    return found


def test_no_production_code_references_a_platform_native_audio_id():
    """
    REQ-026's other clause, which no functional test can make.

    A test can prove the code we wrote behaves; only a scan can say something
    about the code nobody has written yet. That asymmetry is why this exists
    and why it covers whole packages rather than a list of files.
    """
    offenders: list[str] = []
    for path in _scanned_files():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for kind, text in audio_identifiers(tree):
            normalized = _normalize(text)
            for token in FORBIDDEN_AUDIO_TOKENS:
                if token in normalized:
                    offenders.append(
                        f"{path.relative_to(REPO_ROOT).as_posix()}: {kind} {text!r} "
                        f"matches {token!r}"
                    )

    assert not offenders, (
        "Platform-native audio identifier(s) in production code: "
        + "; ".join(offenders)
        + ". REQ-026: TikTok's Commercial Music Library is cleared for TikTok "
        "ONLY and the clearance dies on cross-post -- and this architecture "
        "cross-posts every creative. Audio is generated or silent."
    )


def test_the_scan_covers_every_package_that_can_build_a_payload():
    """
    An inclusion list is a promise maintained by memory unless it is checked.

    `test_permission_discipline.py` records the history: plan 02-01 added
    `publish/` to the tree and to no inclusion list, and every tripwire went on
    passing while covering less than it claimed.
    """
    for package in SCANNED_PACKAGES:
        assert (REPO_ROOT / package).is_dir(), package
    # Every package holding a payload builder must be scanned.
    builders = [
        p.parts[0]
        for p in (
            q.relative_to(REPO_ROOT)
            for q in REPO_ROOT.rglob("*payload*.py")
            # Dot-prefixed directories are tooling, not source. `.venv` was
            # always excluded by name; `.claude/worktrees/` is the one that
            # broke this -- a git worktree is a FULL SECOND CHECKOUT of this
            # repo living inside it, so every payload builder in the project
            # appeared a second time under a package called `.claude` and the
            # inclusion check reported a package that cannot be imported and
            # does not ship. Excluding the whole dot-prefix class rather than
            # `.claude` by name, because the next tool to put a checkout in the
            # tree will pick its own directory: no Python package here can be
            # dot-prefixed, since the import system cannot address one.
            if not any(part.startswith(".") for part in q.parts)
            and "tests" not in q.parts
        )
    ]
    assert builders, "no payload builders found -- this check is not checking"
    for package in set(builders):
        assert package in SCANNED_PACKAGES, (
            f"{package}/ contains a payload builder and is not scanned for "
            f"platform-native audio ids"
        )


def test_the_scan_would_catch_a_real_violation(tmp_path):
    """
    Mutation-verified in the test itself, because a scan that cannot fail is
    the most convincing kind of vacuous test: it is green, it is fast, and it
    proves nothing.

    Three realistic shapes of the violation, one per position the scan covers.
    """
    for source in (
        'payload = {"music_id": track}',
        "def attach_sound(sound_id): return sound_id",
        'submit(brief, trending_audio="7284719")',
        'AUDIO = "tiktok_music:7284719"',
    ):
        tree = ast.parse(source)
        hits = [
            (kind, text)
            for kind, text in audio_identifiers(tree)
            if any(token in _normalize(text) for token in FORBIDDEN_AUDIO_TOKENS)
        ]
        assert hits, f"the scan missed {source!r}"


def test_the_scan_does_not_flag_the_rule_that_forbids_it():
    """
    The delimitation, checked in both directions.

    `assembly._require_controlled_audio` names TikTok's Commercial Music Library
    in order to refuse it. A scan that flagged that would have exactly one fix
    available -- stop explaining the rule -- and a rule nobody explains is one
    somebody deletes.
    """
    source = pathlib.Path(assembly.__file__).read_text(encoding="utf-8")
    assert "Commercial Music Library" in source, (
        "the refusal message no longer explains itself; this test is now "
        "checking nothing"
    )
    tree = ast.parse(source)
    hits = [
        text
        for kind, text in audio_identifiers(tree)
        if any(token in _normalize(text) for token in FORBIDDEN_AUDIO_TOKENS)
    ]
    assert not hits, hits


# ---------------------------------------------------------------------------
# The live pass -- 0.15 credits, measured before it is spent
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_live_one_short_line_through_the_real_tts_verb(clean_b5_tables, db_conn, tmp_path):
    """
    One real voiceover. The cost dry-run runs FIRST and decides whether to spend.

    The plan anticipated that TTS might not be available on this subscription
    tier and asked for an automatic skip carrying its reason. It IS available --
    `generate cost text2speech_v2 ... --variant elevenlabs` returned
    `{"credits": 0.15}` on 2026-09-03 -- so the skip path exists and should not
    fire. If it ever does, the reason is recorded rather than swallowed.
    """
    from generation.higgsfield_cli import cost_dry_run

    asset_id = db_conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES ('ginrummysuper', 'Gin Rummy Super', 'mobile gaming', 'active') "
        "RETURNING id"
    ).fetchone()[0]
    item_id = db_conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) "
        "VALUES (%s, 'video_post', 'planned') RETURNING id",
        (asset_id,),
    ).fetchone()[0]
    variant_id = db_conn.execute(
        "INSERT INTO content_variants (content_item_id, label) "
        "VALUES (%s, 'vo') RETURNING id",
        (item_id,),
    ).fetchone()[0]

    line = "Deal, meld, knock."
    try:
        credits = cost_dry_run(
            TTS_JOB_TYPE,
            line,
            conn=db_conn,
            variant="elevenlabs",
            voice_id=VOICE_ID,
            voice_type="preset",
        )
    except Exception as exc:  # noqa: BLE001
        pytest.skip(
            f"TTS is not priceable on this account, so it is not available on "
            f"this tier: {type(exc).__name__}: {exc}. REQ-026's fallback is "
            f"silence, which needs no vendor."
        )

    assert credits > 0
    assert credits < Decimal("2"), (
        f"the dry run quoted {credits} credits for one short line; refusing to "
        f"spend that on a test"
    )

    result = generate_voiceover(
        db_conn,
        variant_id=variant_id,
        script=line,
        voice=VOICE_ID,
        dest=tmp_path / "live-vo.mp3",
    )

    assert result.audio_path.is_file()
    assert result.audio_path.stat().st_size > 0
    assert result.audio_source.startswith("generation_job:")

    # The cut it feeds is spec-legal audio, which is the point of generating it.
    probe = assembly.probe(result.audio_path)
    assert any(s.get("codec_type") == "audio" for s in probe["streams"])
