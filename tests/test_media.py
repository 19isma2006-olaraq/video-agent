"""Timing, captions and the edit itself."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from video_agent import captions, render, timing
from video_agent.timing import HeardWord, Word


def words(line: str, scene: int = 1, start: float = 0.0, end: float = 4.0) -> list[Word]:
    return timing.spread_words(line, start, end, scene)


# -- timing ------------------------------------------------------------------------------------


def test_heard_times_go_onto_the_script_words() -> None:
    script = [(1, "Işık hiç sönmedi."), (2, "Kırk denizci döndü.")]
    heard = [
        HeardWord("ışık", 0.1, 0.4), HeardWord("hiç", 0.5, 0.7), HeardWord("sönmedi", 0.8, 1.3),
        HeardWord("40", 1.8, 2.0), HeardWord("denizci", 2.1, 2.5), HeardWord("döndü", 2.6, 3.0),
    ]
    aligned = timing.align_words(script, heard, 3.2)
    assert [w.text for w in aligned] == ["Işık", "hiç", "sönmedi.", "Kırk", "denizci", "döndü."]
    assert (aligned[0].start, aligned[4].start, aligned[4].scene) == (0.1, 2.1, 2)
    assert 1.3 <= aligned[3].start <= 2.1  # the misheard number is placed in the gap


def test_bad_recognition_is_not_trusted() -> None:
    assert timing.align_words([(1, "bir iki üç dört")], [HeardWord("banana", 0, 1)], 2) is None


def test_scene_lengths_follow_the_voice() -> None:
    scenes = [{"scene": 1, "hold_seconds": 0}, {"scene": 2, "hold_seconds": 1.0}, {"scene": 3, "hold_seconds": 0}]
    edits = {n: {"motion": "drift", "transition": "cut"} for n in (1, 2, 3)}
    times = [{"scene": 1, "start": 0, "end": 2}, {"scene": 2, "start": 2.4, "end": 4}, {"scene": 3, "start": 4.4, "end": 6}]
    clips = render.build_clips(scenes, {n: Path("x") for n in (1, 2, 3)}, edits, times, 6.0)
    assert [round(c.seconds, 1) for c in clips] == [2.3, 3.0, 1.7]  # hold after scene 2; the file's own air ends it
    assert all(a.start + a.frames == b.start for a, b in zip(clips, clips[1:]))
    moved = render.retime_words([Word("c", 4.4, 5.0, 3)], clips)[0]
    assert moved.start == pytest.approx(5.4, abs=0.05)  # shifted by the one-second hold


# -- captions ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("line", [
    "Sonra, bilinmeyen bir nedenle, her şey toprağa gömüldü.", "Sence orada daha ne saklı?",
    "Every night, one man climbed two hundred steps to save strangers.",
])
def test_phrases_fit_and_keep_every_word(line: str) -> None:
    groups = captions.group_words(words(line))
    assert " ".join(w.text for g in groups for w in g) == line
    for group in groups:
        assert len(group) <= captions.MAX_WORDS
        assert len(" ".join(w.text for w in group)) <= captions.MAX_CHARS


def test_phrases_do_not_cross_scenes() -> None:
    groups = captions.group_words(words("Bir iki", 1, 0, 1) + words("üç dört", 2, 1, 2))
    assert [{w.scene for w in g} for g in groups] == [{1}, {2}]


def test_caption_text_cannot_inject_commands() -> None:
    ass = captions.build_ass(words(r"{\fs200}boom \N"), (1080, 1920), "clean", "lower", 5)
    assert r"{\fs200}" not in ass and "(/fs200)boom" in ass


# -- the edit --------------------------------------------------------------------------------------------


@pytest.mark.parametrize("motion", render.MOTIONS)
def test_camera_never_shows_beyond_the_picture(motion: str) -> None:
    top = max(render._camera(motion, 0.0)[0], render._camera(motion, 1.0)[0])
    for u in np.linspace(0, 1, 50):
        zoom, x, y = render._camera(motion, float(u))
        assert 1.0 - 1e-9 <= zoom <= top + 1e-9 and abs(x) <= 1 and abs(y) <= 1


def test_every_option_the_model_can_pick_renders(make_executor) -> None:
    """One frame-exact video per transition family, with a silent scene and music."""
    from .conftest import VOICE, image_args, plan_args, render_args

    ex = make_executor()
    plan = plan_args(aspect="1:1")
    plan["scenes"].append({"scene": 4, "narration": "", "delivery": "", "visual": "sea", "hold_seconds": 1.2,
                           "dramatic_pause": False})
    assert not ex.execute("save_plan", plan).is_error
    ex.execute_all([("generate_image", image_args(n)) for n in (1, 2, 3, 4)])
    assert not ex.execute("generate_voiceover", VOICE).is_error
    names = [t for t in render.TRANSITIONS if t != "cut"]
    for start in range(0, len(names), 3):
        edit = render_args(4, caption_style="clean", color="warm", vignette=True)
        for i, scene in enumerate(edit["scenes"]):
            scene["transition"] = names[(start + i) % len(names)]
            scene["motion"] = render.MOTIONS[(start + i) % len(render.MOTIONS)]
        result = ex.execute("render_video", edit)
        assert not result.is_error, result.content
    last = ex.job.state["renders"][-1]
    frames = ex.ff.probe(ex.job.path(last["file"]))
    assert frames["streams"][0]["width"] == 1080
    assert float(frames["format"]["duration"]) == pytest.approx(last["seconds"], abs=0.1)


def test_music_is_mixed_under_the_voice(make_executor, tmp_path: Path) -> None:
    from .conftest import VOICE, image_args, plan_args, render_args

    ex = make_executor(assets_dir=tmp_path / "assets")
    (tmp_path / "assets" / "music").mkdir(parents=True)
    ex.ff.run(["-f", "lavfi", "-i", "sine=frequency=220:duration=2", str(tmp_path / "assets/music/calm.mp3")])
    font = tmp_path / "assets" / "fonts"
    font.mkdir()
    from video_agent.config import PROJECT_ROOT

    (font / "Montserrat-ExtraBold.ttf").write_bytes((PROJECT_ROOT / "assets/fonts/Montserrat-ExtraBold.ttf").read_bytes())
    ex.execute("save_plan", plan_args())
    ex.execute_all([("generate_image", image_args(n)) for n in (1, 2, 3)])
    ex.execute("generate_voiceover", VOICE)
    made = ex.execute("render_video", render_args(music="calm.mp3"))
    assert not made.is_error, made.content
    checked = ex.execute("inspect_video", {"render_id": "r1"})
    assert '"passed": true' in checked.content, checked.content


def test_sentence_ends_are_matched_to_the_right_pauses() -> None:
    """The longest pause sits inside the second sentence, where an actor would put it."""
    from video_agent.timing import align_to_pauses, segment_times

    lines = [(1, "Kapı çaldı."), (2, "Sadece bir mektup, ıslak ve yırtık, üstünde onun adı vardı."), (3, "Açtı ve güldü.")]
    silences = [(0.0, 0.2), (1.1, 1.4), (2.6, 3.2), (3.9, 4.1), (6.2, 6.6), (7.7, 8.0)]
    words = align_to_pauses(lines, silences, 8.0)
    assert [(t["start"], t["end"]) for t in segment_times(lines, words)] == [(0.2, 1.1), (1.4, 6.2), (6.6, 7.7)]
    assert align_to_pauses(lines, [(0.0, 0.2)], 8.0) is None  # nothing to hold on to: use the estimate
