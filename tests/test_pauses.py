"""Pause shortening, long shots, the length estimate and the automatic checks."""

from __future__ import annotations

import wave
from pathlib import Path

import numpy as np
import pytest

from video_agent import pauses, render, timing
from video_agent.config import SOUND
from video_agent.timing import Word

RATE = 16000


def write_speech(path: Path, parts: list[tuple[str, float]]) -> None:
    """('tone' | 'quiet', seconds) pieces -> a mono 16-bit wav."""
    t = np.arange(int(RATE * 10)) / RATE
    chunks = [
        (np.sin(2 * np.pi * 220 * t[: int(RATE * s)]) * 12000 if kind == "tone" else np.zeros(int(RATE * s)))
        for kind, s in parts
    ]
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(RATE)
        wav.writeframes(np.concatenate(chunks).astype(np.int16).tobytes())


# Two scenes: "Bir iki, üç." | "Dört beş."  Word times match the tone pieces below.
WORDS = [
    Word("Bir", 0.1, 0.5, 1), Word("iki,", 0.6, 1.0, 1), Word("üç.", 1.6, 2.0, 1),
    Word("Dört", 3.0, 3.4, 2), Word("beş.", 3.5, 3.9, 2),
]
PARTS = [("quiet", 0.1), ("tone", 0.4), ("quiet", 0.1), ("tone", 0.4), ("quiet", 0.6), ("tone", 0.4),
         ("quiet", 1.0), ("tone", 0.4), ("quiet", 0.1), ("tone", 0.4), ("quiet", 1.2)]
SILENCES = [(0.0, 0.1), (0.5, 0.6), (1.0, 1.6), (2.0, 3.0), (3.4, 3.5), (3.9, 5.1)]


def test_each_pause_is_classified_by_what_surrounds_it() -> None:
    gaps = pauses.classify(SILENCES, WORDS, 5.1)
    assert [(g.start, g.kind, g.keep) for g in gaps] == [
        (1.0, "in_sentence", SOUND.in_sentence), (2.0, "scene_change", SOUND.scene_change), (3.9, "end", SOUND.end),
    ]  # pauses under 0.25 s are left alone
    dramatic = pauses.classify(SILENCES, WORDS, 5.1, dramatic_scenes={1})
    assert dramatic[1].kind == "dramatic" and dramatic[1].keep == SOUND.dramatic


def test_shortening_removes_only_silence_and_keeps_the_speed(tmp_path: Path) -> None:
    source, target = tmp_path / "v.wav", tmp_path / "t.wav"
    write_speech(source, PARTS)
    result = pauses.shorten(source, target, SILENCES, WORDS)
    removed = (0.6 - SOUND.in_sentence) + (1.0 - SOUND.scene_change) + (1.2 - SOUND.end)
    assert result.seconds_after == pytest.approx(5.1 - removed, abs=0.01)
    def read(path: Path) -> np.ndarray:
        with wave.open(str(path)) as wav:
            return np.frombuffer(wav.readframes(wav.getnframes()), dtype=np.int16).astype(float)

    audio = read(target)
    loud_after, loud_before = (int((np.abs(a) > 300).sum()) for a in (audio, read(source)))
    assert loud_after == loud_before  # every sample of all five words is still there: none cut, none faster
    moved = pauses.move_words(WORDS, result)
    assert moved[2].start == pytest.approx(1.6 - (0.6 - SOUND.in_sentence), abs=0.01)
    assert moved[3].start - moved[2].end == pytest.approx(SOUND.scene_change, abs=0.01)
    assert result.seconds_after - moved[-1].end == pytest.approx(SOUND.end, abs=0.01)
    assert np.abs(audio[: int(0.1 * RATE)]).max() < 1  # the first word starts exactly where it did
    assert result.report()["speech_kept"] == 1.0
    eager = pauses.shorten(source, tmp_path / "bad.wav", [(0.3, 1.6)], WORDS)  # a "silence" that covers a word
    assert eager.speech_kept < SOUND.min_speech_kept


def test_a_long_picture_cuts_to_a_closer_shot_at_a_new_sentence() -> None:
    words = [Word("Bir.", 0.0, 0.5, 1), Word("İki", 2.9, 3.2, 1), Word("üç.", 3.3, 6.0, 1)]
    clip = render.Clip(1, Path("x"), "pan_left", "crossfade", 0, int(6.2 * render.FPS), (0.0, 6.2))
    first, second = render.split_long_shots([clip], words)
    assert first.seconds == pytest.approx(2.9, abs=0.05) and first.voice == (0.0, 6.2) and first.transition == "cut"
    assert second.voice is None and second.framing == pytest.approx(render.CLOSER) and second.motion == "zoom_in"
    assert first.frames + second.frames == clip.frames and second.transition == "crossfade"
    short = render.Clip(1, Path("x"), "zoom_in", "cut", 0, int(4 * render.FPS), (0.0, 4.0))
    assert render.split_long_shots([short], words) == [short]


def test_the_estimate_counts_speaker_changes() -> None:
    plain = timing.estimate_lines([("narrator", "Kapı açıldı."), ("narrator", "Sınav yok!")], "tr")
    dialogue = timing.estimate_lines([("narrator", "Kapı açıldı."), ("kerem", "Sınav yok!")], "tr")
    assert dialogue == pytest.approx(plain + timing.SPEAKER_CHANGE)


def test_silent_scenes_are_taken_out_of_the_dead_air_check() -> None:
    assert render._minus(5.4, 7.0, [(5.8, 7.0)]) == [(5.4, 5.8)]
    assert render._minus(1.0, 2.0, [(1.2, 1.4)]) == [(1.0, 1.2), (1.4, 2.0)]
    assert render._minus(1.0, 2.0, [(3.0, 4.0)]) == [(1.0, 2.0)]


def test_dead_air_in_the_narration_is_reported_with_its_second(make_executor, tmp_path: Path) -> None:
    ex = make_executor()
    track = tmp_path / "voice.wav"
    write_speech(track, [("tone", 1.0), ("quiet", 0.9), ("tone", 1.0), ("quiet", 0.4)])
    checks = render.CheckInput(track, [], [], True, None)
    problems = render._speech_gaps(ex.ff, checks, 3.3)
    assert len(problems) == 1 and "at 1.00s" in problems[0]


@pytest.mark.parametrize("scene, word", [
    ({"narration": "Bir.", "hold_seconds": 0.5, "dramatic_pause": False}, "hold_seconds"),
])
def test_spoken_scenes_cannot_hold_silence(make_executor, scene: dict, word: str) -> None:
    from .conftest import plan_args
    from .test_tools import refused

    plan = plan_args()
    plan["scenes"][0].update(scene)
    refused(make_executor().execute("save_plan", plan), word)


def test_at_most_three_dramatic_pauses(make_executor) -> None:
    from .conftest import plan_args
    from .test_tools import refused

    plan = plan_args(lines=("Bir.", "İki.", "Üç.", "Dört."))
    for s in plan["scenes"]:
        s["dramatic_pause"] = True
    refused(make_executor().execute("save_plan", plan), "dramatic")


def test_the_length_must_match_what_the_user_asked_for(make_executor) -> None:
    from .conftest import plan_args

    ex = make_executor()
    plan = plan_args(target_seconds=25)
    assert ex._edit_problems(plan, {"speed": 1.0}, 23.0) == []
    (problem,) = ex._edit_problems(plan, {"speed": 1.0}, 21.0)
    assert "asked for 25s" in problem and "10% off" in problem
    (lost,) = ex._edit_problems(plan, {"speed": 1.0, "pauses": {"speech_kept": 0.9}}, 25.0)
    assert "word may be cut" in lost


def test_the_programs_own_estimate_never_refuses_a_recording(make_executor) -> None:
    """The 2026-12-23 clock video: a 24 s take was refused against a 27.5 s guess, three recordings in a row."""
    from .conftest import plan_args

    ex = make_executor()
    plan = plan_args()  # the user named no length
    assert ex._edit_problems(plan, {"speed": 1.0}, ex._estimate(plan) * 0.7) == []
    assert ex._edit_problems(plan_args(target_seconds=25), {"speed": 1.0}, 24.0) == []


def test_the_voiceover_result_says_whether_the_length_fits(make_executor) -> None:
    from .conftest import plan_args

    ex = make_executor()
    ex.execute("save_plan", plan_args(target_seconds=25))
    assert ex._fit(24.0)["length_ok"] is True
    short = ex._fit(20.0)
    assert short["length_ok"] is False and "short" in short["length_note"]
    ex.execute("save_plan", plan_args())
    assert ex._fit(5.0) == {}

def _write_wave(path: Path, samples: np.ndarray) -> None:
    with wave.open(str(path), "wb") as fh:
        fh.setnchannels(1); fh.setsampwidth(2); fh.setframerate(render.RATE)
        fh.writeframes((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes())


def test_sharp_peaks_do_not_keep_speech_below_the_loudness_target(settings, tmp_path: Path) -> None:
    """2026-12-22: a voice with sharp peaks stopped at -15.4 LUFS and the finished video failed its check."""
    from video_agent.media import FFmpeg

    ff = FFmpeg(settings.ffmpeg, settings.ffprobe)
    t = np.arange(int(render.RATE * 6)) / render.RATE
    voice = 0.12 * np.sin(2 * np.pi * 220 * t) * (0.6 + 0.4 * np.sin(2 * np.pi * 3 * t))
    for start in np.arange(0.1, 6, 0.4):  # plosives: a few milliseconds near full scale
        i = int(start * render.RATE)
        voice[i:i + 96] += 0.85 * np.hanning(96)
    _write_wave(tmp_path / "mix.wav", voice)
    before = ff.loudness(tmp_path / "mix.wav")
    assert before["input_tp"] + (SOUND.loudness - before["input_i"]) > SOUND.true_peak  # plain gain cannot do it

    out, at_target = render._master(ff, tmp_path / "mix.wav", tmp_path)
    after = ff.loudness(out)
    assert at_target
    assert abs(after["input_i"] - SOUND.loudness) <= 0.3
    assert after["input_tp"] <= SOUND.true_peak + 0.2


def test_a_mix_without_sharp_peaks_is_left_to_the_normal_loudness_step(settings, tmp_path: Path) -> None:
    from video_agent.media import FFmpeg

    ff = FFmpeg(settings.ffmpeg, settings.ffprobe)
    t = np.arange(int(render.RATE * 4)) / render.RATE
    _write_wave(tmp_path / "mix.wav", 0.05 * np.sin(2 * np.pi * 220 * t))
    out, at_target = render._master(ff, tmp_path / "mix.wav", tmp_path)
    assert (out.name, at_target) == ("mix.wav", False)
    assert render._normalise_filter(ff, out).startswith("loudnorm=")