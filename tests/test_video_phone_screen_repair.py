"""
Every phone in a game video shows the operator's footage -- repaired, never
discarded (operator, 2026-09-29).

"whenever there is a phone present in the reel/story/video to show on the phone
the screen video from the ones i shared , not distorted , not purple screen, no
blank screen, and not some random video you generated" -- then: "without having
them just discarded and us loosing the generation cost".

Word Match item 103 published on 2026-09-25 with purple screens in every phone
shot and an invented screen in its first. Each test below pins one promise:
a keyed screen gets the recording; an invented screen, a blank screen and a
wrong-way phone are REPLACED by the recording (same length, no re-render); a
shot with no phone is left alone; and a front-on screen of the wrong shape is
never squashed.
"""

from __future__ import annotations

import subprocess

import numpy as np
import pytest
from PIL import Image

from generation import gameplay, gameplay_video
from ops.child_env import ffmpeg_env
from ops.install_ffmpeg import FFMPEG

#: The screen colour that actually published (see test_unfilled_screen_detection).
LAVENDER = (214, 150, 232)


def _encode(image_path, out, seconds=3):
    subprocess.run(
        [str(FFMPEG), "-y", "-loop", "1", "-i", str(image_path), "-t", str(seconds),
         "-r", "24", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "24", str(out)],
        capture_output=True, env=ffmpeg_env(),
    )
    if not out.is_file():
        pytest.skip("ffmpeg unavailable in this environment")
    return out


def _scene(tmp_path, name, *, screen=None, box=(258, 382, 70, 290)):
    px = np.full((640, 360, 3), 40, dtype=np.uint8)
    px[:, :, 2] = 60
    if screen is not None:
        y0, y1, x0, x1 = box
        px[y0:y1, x0:x1] = screen
    path = tmp_path / f"{name}.png"
    Image.fromarray(px).save(path)
    return _encode(path, tmp_path / f"{name}.mp4")


def _recording(tmp_path):
    rng = np.random.default_rng(11)
    shot = tmp_path / "rec.png"
    Image.fromarray(rng.integers(0, 255, (240, 520, 3), dtype=np.uint8)).save(shot)
    return _encode(shot, tmp_path / "rec.mp4", seconds=6)


def _duration(path):
    return gameplay_video._probe(path).frames / gameplay_video._probe(path).fps


def _repair(tmp_path, clip, prompt, *, orientation="landscape"):
    return gameplay_video.repair_clip(
        clip, _recording(tmp_path), tmp_path, window=(0.0, 6.0), prompt=prompt,
        require_orientation=orientation, fit="fill", tag="t",
    )


def test_a_keyed_screen_gets_the_recording_and_no_purple_survives(tmp_path):
    clip = _scene(tmp_path, "keyed", screen=LAVENDER)
    result = _repair(tmp_path, clip, "hands hold a phone; the screen is a flat magenta field")
    assert result.action == "placed"
    assert gameplay_video.unfilled_frame_share(result.path) == 0.0


def test_an_invented_screen_is_replaced_by_the_recording_not_discarded(tmp_path):
    # The model drew its own UI: a phone in the prompt, no key in the pixels.
    clip = _scene(tmp_path, "invented", screen=(30, 30, 30))
    result = _repair(tmp_path, clip, "a phone shows five cream tiles spelling STORM")
    assert result.action == "substituted"
    assert result.path.is_file()
    # Same shot length: the cut keeps its timing and nothing is re-rendered.
    assert abs(_duration(result.path) - _duration(clip)) < 0.3


def test_a_blank_screen_is_replaced(tmp_path):
    clip = _scene(tmp_path, "blank", screen=(235, 235, 235))
    result = _repair(tmp_path, clip, "a smartphone with an even pale screen, nothing on it")
    assert result.action == "substituted"


def test_a_phone_held_the_wrong_way_is_replaced(tmp_path):
    # A PORTRAIT key on a landscape game.
    clip = _scene(tmp_path, "portrait", screen=LAVENDER, box=(160, 480, 120, 240))
    result = _repair(tmp_path, clip, "a phone, flat magenta screen")
    assert result.action == "substituted"


def test_a_screen_seen_nearly_edge_on_is_replaced_not_squashed(tmp_path):
    # Item 201's last shot: a phone lying almost flat -- a very thin landscape
    # screen. Warping the game into it is "correct" and unreadable.
    clip = _scene(tmp_path, "edgeon", screen=LAVENDER, box=(300, 330, 40, 320))
    result = _repair(tmp_path, clip, "a phone lies flat on the table, flat magenta screen")
    assert result.action == "substituted"
    assert "steeply" in (result.reason or "")


def test_an_ordinary_in_hand_screen_is_not_called_oblique(tmp_path):
    rec = _recording(tmp_path)
    tilted = [(70.0, 262.0), (290.0, 258.0), (288.0, 380.0), (72.0, 384.0)]
    assert not gameplay_video._too_oblique(tilted, 520 / 240)


def test_a_shot_with_no_phone_is_left_alone(tmp_path):
    clip = _scene(tmp_path, "table", screen=None)
    result = _repair(tmp_path, clip, "a wooden card table under a warm lamp")
    assert result.action == "untouched"
    assert result.path == clip


def test_an_unprompted_purple_screen_is_still_caught(tmp_path):
    # Neither the prompt nor the flag mentions a phone, and the pixels do.
    clip = _scene(tmp_path, "sneaky", screen=LAVENDER)
    result = _repair(tmp_path, clip, "a cosy living room at night")
    assert result.action in ("placed", "substituted")
    assert gameplay_video.unfilled_frame_share(result.path) == 0.0


def test_a_phone_nobody_mentioned_is_seen_and_replaced(tmp_path):
    # The residual case: no phone in the prompt, no key, not flat -- the model
    # drew plausible content on a phone. Only looking catches it.
    clip = _scene(tmp_path, "unmentioned", screen=None)
    seen = []

    def vision_says_phone(strip):
        seen.append(strip)
        return True

    result = gameplay_video.repair_clip(
        clip, _recording(tmp_path), tmp_path, window=(0.0, 6.0),
        prompt="a warm kitchen at dusk", require_orientation="landscape",
        fit="fill", tag="v", device_check=vision_says_phone,
    )
    assert seen, "a phone-free-looking shot must be looked at before it ships"
    assert result.action == "substituted"


def test_a_shot_the_vision_check_clears_stays_as_rendered(tmp_path):
    clip = _scene(tmp_path, "clear", screen=None)
    result = gameplay_video.repair_clip(
        clip, _recording(tmp_path), tmp_path, window=(0.0, 6.0),
        prompt="a warm kitchen at dusk", require_orientation="landscape",
        fit="fill", tag="c", device_check=lambda strip: False,
    )
    assert result.action == "untouched"


def test_the_vision_check_fails_toward_the_real_footage(tmp_path):
    from generation import qa_gates

    frame = tmp_path / "f.jpg"
    Image.new("RGB", (64, 64)).save(frame)

    def broken(*a, **k):
        raise RuntimeError("session limit")

    assert qa_gates.frame_shows_a_device_screen(
        None, None, frame, ref="t", classifier=broken
    ) is True

    def answers(*a, schema, **k):
        return schema(device_screen_visible=False, seen="a table")

    assert qa_gates.frame_shows_a_device_screen(
        None, None, frame, ref="t", classifier=answers
    ) is False


def test_a_wildly_wrong_shape_is_treated_as_a_bad_measurement_not_letterboxed():
    # Measured on item 103: a letterbox driven by a mis-measured region (a
    # reflection in a pair of glasses) squeezed the game into a sliver. A huge
    # mismatch is warped as before; the frame checks judge the result.
    shot = Image.new("RGB", (2170, 1000), (10, 120, 10))
    corners = [(0.0, 0.0), (40.0, 0.0), (40.0, 100.0), (0.0, 100.0)]  # tall sliver
    assert gameplay.aspect_safe(shot, corners) is shot


def test_a_small_mismatch_is_cropped_not_stretched():
    shot = Image.new("RGB", (2170, 1000), (10, 120, 10))
    corners = [(0.0, 0.0), (200.0, 0.0), (200.0, 100.0), (0.0, 100.0)]  # 2.0:1
    shaped = gameplay.aspect_safe(shot, corners)
    assert abs(shaped.width / shaped.height - 2.0) < 0.01
    assert shaped.height == 1000  # cropped from the sides, full height kept


def test_a_screen_in_perspective_is_warped_corner_to_corner():
    # Tilted: the far edge is shorter. Warping IS the correct geometry here.
    shot = Image.new("RGB", (2170, 1000))
    corners = [(20.0, 0.0), (180.0, 10.0), (200.0, 100.0), (0.0, 100.0)]
    assert gameplay.aspect_safe(shot, corners) is shot
