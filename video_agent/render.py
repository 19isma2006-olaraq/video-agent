"""The editor: still images + voiceover + a structured edit list -> finished vertical video.

The agent chooses motion, transitions, captions, colour and music from fixed vocabularies.
It never writes ffmpeg commands, so a bad decision can look dull but cannot break the machine.

Camera moves are resampled per frame with sub-pixel accuracy (ffmpeg's zoompan rounds to
whole pixels, which makes slow moves shake).
"""

from __future__ import annotations

import math
import re
import shutil
import wave
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

import cv2
import numpy as np
from PIL import Image

from .captions import build_ass
from .config import SOUND
from .media import FFmpeg, MediaError, contact_sheet
from .timing import Word

FPS = 30
RATE = 48000
TAIL = 0.0  # the air after the last word is already in the recording (pauses.py, SOUND.end)
# Every move includes a slow zoom: a picture never stands still (a "still" option froze close-ups).
MOTIONS = ("zoom_in", "zoom_out", "push_in", "pan_left", "pan_right", "pan_up", "pan_down", "drift")
CLOSER = 1.22  # the second shot of a long scene: same picture, closer
SENTENCE_END = ".!?…"
TRANSITIONS = {
    "cut": "fade", "crossfade": "fade", "dip_to_black": "fadeblack", "flash": "fadewhite",
    "slide_left": "smoothleft", "slide_up": "smoothup", "wipe": "wipeleft", "circle": "circleopen",
    "zoom": "zoomin", "blur": "hblur",
}
COLORS = {
    "none": "",
    "rich": "eq=contrast=1.04:saturation=1.07",
    "warm": "colorbalance=rm=0.03:bm=-0.03:rh=0.02:bh=-0.02,eq=saturation=1.04",
    "cool": "colorbalance=rm=-0.03:bm=0.03:rh=-0.02:bh=0.02,eq=saturation=1.03",
    "soft": "eq=contrast=0.97:saturation=0.95:brightness=0.01",
}
MUSIC_LEVELS = {"low": -26, "medium": -20}


@dataclass(frozen=True)
class Clip:
    """One scene on the final timeline. Times are in frames so audio and video cannot drift."""

    scene: int
    image: Path
    motion: str
    transition: str  # into the next scene
    start: int
    frames: int
    voice: tuple[float, float] | None  # span of the voice file that plays here
    framing: float = 1.0  # above 1: a closer shot of the same picture

    @property
    def start_s(self) -> float:
        return self.start / FPS

    @property
    def seconds(self) -> float:
        return self.frames / FPS


def build_clips(
    scenes: Sequence[dict[str, Any]],
    images: dict[int, Path],
    edits: dict[int, dict[str, str]],
    segment_times: Sequence[dict[str, Any]],
    voice_seconds: float,
) -> list[Clip]:
    """Turn narration times into scene lengths. A scene lasts until the next one starts speaking."""
    spoken = {s["scene"]: s for s in segment_times}
    order = [s["scene"] for s in scenes if s["scene"] in spoken]
    spans: dict[int, tuple[float, float]] = {}
    for k, scene in enumerate(order):
        begin = 0.0 if k == 0 else spans[order[k - 1]][1]
        if k + 1 < len(order):
            here, following = spoken[scene], spoken[order[k + 1]]
            end = max(here["end"], following["start"] - 0.10)
        else:
            end = voice_seconds
        spans[scene] = (begin, max(end, begin + 0.1))

    clips: list[Clip] = []
    cursor = 0.0
    for i, scene in enumerate(scenes):
        number, span = scene["scene"], spans.get(scene["scene"])
        seconds = (span[1] - span[0] if span else 0.0) + float(scene.get("hold_seconds") or 0.0)
        if i == len(scenes) - 1 and span:
            seconds += TAIL
        seconds = max(seconds, 0.5)
        start = round(cursor * FPS)
        cursor += seconds
        edit = edits[number]
        clips.append(
            Clip(number, images[number], edit["motion"], edit["transition"], start, round(cursor * FPS) - start, span)
        )
    return clips


def split_long_shots(clips: Sequence[Clip], words: Sequence[Word]) -> list[Clip]:
    """A picture on screen longer than SOUND.max_shot cuts to a closer shot of itself where a new sentence starts.

    The voice keeps running untouched: only the picture changes. If no sentence starts at a usable
    moment, the scene stays one shot.
    """
    result: list[Clip] = []
    for clip in clips:
        if clip.seconds <= SOUND.max_shot or not clip.voice:
            result.append(clip)
            continue
        mine = [w for w in words if w.scene == clip.scene]
        starts = [
            clip.start_s + (w.start - clip.voice[0])
            for prev, w in zip(mine, mine[1:]) if prev.text[-1:] in SENTENCE_END
        ]
        end = clip.start_s + clip.seconds
        usable = [t for t in starts if t - clip.start_s >= SOUND.min_shot and end - t >= SOUND.min_shot]
        if not usable:
            result.append(clip)
            continue
        cut = min(usable, key=lambda t: abs(t - (clip.start_s + end) / 2))
        first = round(cut * FPS) - clip.start
        result.append(Clip(clip.scene, clip.image, clip.motion, "cut", clip.start, first, clip.voice, clip.framing))
        closer_motion = "zoom_in" if clip.motion != "zoom_in" else "drift"
        result.append(Clip(
            clip.scene, clip.image, closer_motion, clip.transition, clip.start + first, clip.frames - first, None,
            clip.framing * CLOSER,
        ))
    return result


def retime_words(words: Sequence[Word], clips: Sequence[Clip]) -> list[Word]:
    """Move word times from the voice file to the final timeline."""
    by_scene: dict[int, Clip] = {}
    for c in clips:
        if c.voice and c.scene not in by_scene:
            by_scene[c.scene] = c
    moved = []
    for w in words:
        clip = by_scene.get(w.scene)
        if clip and clip.voice:
            shift = clip.start_s - clip.voice[0]
            moved.append(Word(w.text, w.start + shift, w.end + shift, w.scene))
    return moved


# -- video ---------------------------------------------------------------------------------


def _camera(motion: str, u: float) -> tuple[float, float, float]:
    """(zoom, x, y) at progress u in [0, 1]; x and y run from -1 to 1 across the spare margin."""
    eased = 0.7 * u + 0.3 * (u * u * (3 - 2 * u))
    swing = 2 * eased - 1
    return {
        "zoom_in": (1.0 + 0.12 * eased, 0.0, 0.0),
        "zoom_out": (1.12 - 0.12 * eased, 0.0, 0.0),
        "push_in": (1.0 + 0.24 * eased, 0.0, -0.25 * eased),
        "pan_left": (1.12 + 0.05 * eased, -swing, 0.0),
        "pan_right": (1.12 + 0.05 * eased, swing, 0.0),
        "pan_up": (1.12 + 0.05 * eased, 0.0, -swing),
        "pan_down": (1.12 + 0.05 * eased, 0.0, swing),
        "drift": (1.02 + 0.07 * eased, 0.0, 0.0),
    }[motion]


def render_scene(
    ff: FFmpeg, image: Path, target: Path, frames: int, size: tuple[int, int], motion: str, framing: float = 1.0,
) -> None:
    """Animate one still image into an intermediate clip. `framing` above 1 shows a closer, slightly higher crop."""
    width, height = size
    with Image.open(image) as opened:
        picture = opened.convert("RGB")
    top_zoom = max(_camera(motion, 0.0)[0], _camera(motion, 1.0)[0]) * framing
    rise = -0.35 if framing > 1 else 0.0  # faces sit in the upper part of most pictures
    cover = max(width / picture.width, height / picture.height)  # fill the frame, never letterbox
    scale = cover * top_zoom
    picture = picture.resize(
        (math.ceil(picture.width * scale), math.ceil(picture.height * scale)), Image.Resampling.LANCZOS
    )
    source = cv2.cvtColor(np.asarray(picture), cv2.COLOR_RGB2BGR)
    src_h, src_w = source.shape[:2]

    proc = ff.pipe([
        "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{width}x{height}", "-r", str(FPS), "-i", "-",
        "-c:v", "libx264", "-preset", "ultrafast", "-qp", "10", "-pix_fmt", "yuv420p", str(target),
    ])
    assert proc.stdin is not None and proc.stderr is not None
    try:
        for n in range(frames):
            zoom, x, y = _camera(motion, n / max(1, frames - 1))
            zoom, y = zoom * framing, max(-1.0, min(1.0, y + rise))
            step = top_zoom / zoom  # source pixels per output pixel
            spare_x = min((src_w - width * step) / 2, 0.12 * src_w)
            spare_y = min((src_h - height * step) / 2, 0.12 * src_h)
            matrix = np.array([
                [step, 0, src_w / 2 + x * spare_x - step * width / 2],
                [0, step, src_h / 2 + y * spare_y - step * height / 2],
            ], dtype=np.float64)
            frame = cv2.warpAffine(
                source, matrix, (width, height), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
                borderMode=cv2.BORDER_REPLICATE,
            )
            proc.stdin.write(frame.tobytes())
    except (BrokenPipeError, OSError):
        pass  # ffmpeg died; its stderr below says why
    finally:
        try:
            proc.stdin.close()
        except OSError:
            pass
    error = proc.stderr.read().decode("utf-8", "replace").strip()
    proc.stderr.close()
    if proc.wait() != 0:
        raise MediaError(f"Scene clip failed: {error[-400:]}")


def transition_frames(clips: Sequence[Clip], seconds: float) -> list[int]:
    """Overlap into the next scene: one frame for a cut, else limited by the shorter neighbour."""
    result = []
    for a, b in zip(clips, clips[1:]):
        if a.transition == "cut":
            result.append(1)
        else:
            result.append(max(2, min(round(seconds * FPS), int(0.4 * min(a.frames, b.frames)))))
    return result


# -- audio ---------------------------------------------------------------------------------


def build_voice_track(voice: Path | None, clips: Sequence[Clip], target: Path) -> None:
    """Place each scene's slice of narration at that scene's first frame; silence elsewhere."""
    total = (clips[-1].start + clips[-1].frames) * RATE // FPS
    track = np.zeros(total, dtype=np.int16)
    if voice is not None:
        with wave.open(str(voice), "rb") as wav:
            if (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) != (RATE, 1, 2):
                raise MediaError("voice track must be 48 kHz mono 16-bit")
            samples = np.frombuffer(wav.readframes(wav.getnframes()), dtype=np.int16)
        for clip in clips:
            if clip.voice:
                part = samples[round(clip.voice[0] * RATE): round(clip.voice[1] * RATE)]
                at = clip.start * RATE // FPS
                part = part[: total - at]
                track[at: at + len(part)] = part
    with wave.open(str(target), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(RATE)
        out.writeframes(track.tobytes())


# -- the whole edit ------------------------------------------------------------------------


@dataclass(frozen=True)
class EditSpec:
    caption_style: str
    caption_position: str
    color: str
    vignette: bool
    transition_seconds: float
    music: Path | None
    music_level: str


def render(
    ff: FFmpeg,
    clips: Sequence[Clip],
    words: Sequence[Word],
    voice: Path | None,
    spec: EditSpec,
    size: tuple[int, int],
    font: Path,
    work: Path,
    target: Path,
) -> float:
    """Render the video and return its expected duration in seconds."""
    work.mkdir(parents=True, exist_ok=True)
    total_frames = clips[-1].start + clips[-1].frames
    total = total_frames / FPS
    overlaps = transition_frames(clips, spec.transition_seconds)

    # Each clip runs on underneath the transition into the next scene.
    def make(i: int) -> None:
        extra = overlaps[i] if i < len(overlaps) else 0
        render_scene(
            ff, clips[i].image, work / f"clip{i:02d}.mp4", clips[i].frames + extra, size, clips[i].motion,
            clips[i].framing,
        )

    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(make, range(len(clips))))

    build_voice_track(voice, clips, work / "voice.wav")
    mix = _mix(ff, spec, work, total, narrated=voice is not None)
    mix, mastered = _master(ff, mix, work)

    graph: list[str] = []
    for i in range(len(clips)):
        graph.append(f"[{i}:v]settb=AVTB,fps={FPS},format=yuv420p,setsar=1[c{i}]")
    last = "c0"
    for i, overlap in enumerate(overlaps):
        name = TRANSITIONS[clips[i].transition]
        graph.append(
            f"[{last}][c{i + 1}]xfade=transition={name}:duration={overlap / FPS:.6f}:"
            f"offset={clips[i + 1].start / FPS:.6f}[x{i}]"
        )
        last = f"x{i}"
    finish = [COLORS[spec.color]] if COLORS[spec.color] else []
    if spec.vignette:
        finish.append("vignette=angle=PI/7")
    if spec.caption_style != "none" and words:
        (work / "captions.ass").write_text(
            build_ass(words, size, spec.caption_style, spec.caption_position, total), encoding="utf-8"
        )
        (work / "fonts").mkdir(exist_ok=True)
        shutil.copy(font, work / "fonts" / font.name)
        finish.append("ass=captions.ass:fontsdir=fonts")  # relative paths: no Windows escaping
    finish.append("format=yuv420p")
    graph.append(f"[{last}]{','.join(finish)}[v]")

    inputs: list[str] = []
    for i in range(len(clips)):
        inputs += ["-i", f"clip{i:02d}.mp4"]
    audio_index = len(clips)
    graph.append(f"[{audio_index}:a]{'' if mastered else _normalise_filter(ff, mix)}aresample={RATE}[a]")
    ff.run(
        [*inputs, "-i", mix.name, "-filter_complex", ";".join(graph), "-map", "[v]", "-map", "[a]",
         "-frames:v", str(total_frames), "-t", f"{total:.6f}", "-c:v", "libx264", "-preset", "fast", "-crf", "20",
         "-pix_fmt", "yuv420p", "-r", str(FPS), "-c:a", "aac", "-b:a", "160k", "-ac", "2",
         "-movflags", "+faststart", str(target.resolve())],
        cwd=work,
    )
    return total


def _loudness_of(ff: FFmpeg, path: Path) -> float | None:
    value = ff.loudness(path)["input_i"]
    return value if math.isfinite(value) and value > -70 else None


def _mix(ff: FFmpeg, spec: EditSpec, work: Path, total: float, narrated: bool) -> Path:
    """Voice + quiet room tone (so pauses never fall to digital silence) + optional music, all relative to the voice.

    Room tone: brown noise, band-limited, SOUND.room_below_speech dB under the voice. Music: the chosen
    track looped, 18 to 22 dB under the voice (`music_level`), faded out at the end.
    """
    if not narrated and spec.music is None:
        return work / "voice.wav"  # nothing to put room tone under
    speech = _loudness_of(ff, work / "voice.wav") if narrated else None
    reference = speech if speech is not None else -16.0
    ff.run(
        ["-f", "lavfi", "-i", f"anoisesrc=color=brown:amplitude=0.5:sample_rate={RATE}:duration={total + 0.5:.3f}:seed=7",
         "-af", "highpass=f=70,lowpass=f=1100", "-ac", "1", "-ar", str(RATE), "room.wav"],
        cwd=work,
    )
    room_gain = reference - SOUND.room_below_speech - (_loudness_of(ff, work / "room.wav") or -30.0)
    inputs = ["-i", "voice.wav", "-i", "room.wav"]
    graph = [f"[1:a]volume={room_gain:.2f}dB[r]"]
    parts = "[0:a][r]"
    if spec.music is not None:
        music_level = _loudness_of(ff, spec.music) or -16.0
        below = SOUND.music_below_speech.get(spec.music_level, 22.0)
        fade_at = max(0.0, total - SOUND.music_fade_out)
        inputs += ["-stream_loop", "-1", "-i", str(spec.music.resolve())]
        graph.append(
            f"[2:a]aresample={RATE},aformat=channel_layouts=mono,atrim=0:{total:.3f},"
            f"volume={reference - below - music_level:.2f}dB,afade=t=out:st={fade_at:.3f}:d={SOUND.music_fade_out}[m]"
        )
        parts += "[m]"
    count = 3 if spec.music is not None else 2
    graph.append(f"{parts}amix=inputs={count}:duration=first:normalize=0[a]")
    out = work / "mix.wav"
    ff.run([*inputs, "-filter_complex", ";".join(graph), "-map", "[a]", "-ac", "1", "-ar", str(RATE), out.name], cwd=work)
    return out


def _master(ff: FFmpeg, mix: Path, work: Path) -> tuple[Path, bool]:
    """Bring speech to SOUND.loudness even when its peaks are sharp. Returns (file, already at target).

    A voice with plosives and gasps can peak near 0 dB while its loudness is only -19 LUFS. Plain
    gain then stops at the true-peak ceiling, short of the target (the 2026-12-22 whisper video ended
    at -15.4 and failed its check). Here a fast limiter shaves those brief peaks while the level goes
    up, repeated until the loudness is within 0.3 LU. A mix that plain gain can handle is left alone.
    """
    m = ff.loudness(mix)
    if not math.isfinite(m["input_i"]) or m["input_i"] < -60:
        return mix, False
    gain = SOUND.loudness - m["input_i"]
    if m["input_tp"] + gain <= SOUND.true_peak:
        return mix, False  # the two-pass loudnorm reaches the target on its own
    limit = 10 ** ((SOUND.true_peak - 1.5) / 20)  # sample peaks; true peaks land about 1 dB higher
    out = work / "mastered.wav"
    for _ in range(6):
        ff.run(["-i", mix.name, "-af", f"volume={gain:.2f}dB,alimiter=limit={limit:.4f}:attack=2:release=60:level=false",
                "-ac", "1", "-ar", str(RATE), out.name], cwd=work)
        now = ff.loudness(out)
        if abs(now["input_i"] - SOUND.loudness) <= 0.3 and now["input_tp"] <= SOUND.true_peak + 0.2:
            return out, True
        gain += SOUND.loudness - now["input_i"]
    return out, False  # close: loudnorm does the last part


def _normalise_filter(ff: FFmpeg, mix: Path) -> str:
    """Two-pass loudness for TikTok/Reels (-14 LUFS). Silence is left alone."""
    m = ff.loudness(mix)
    if not math.isfinite(m["input_i"]) or m["input_i"] < -60:
        return ""
    return (
        f"loudnorm=I={SOUND.loudness:g}:TP={SOUND.true_peak:g}:LRA=11:linear=true:"
        f"measured_I={m['input_i']}:measured_TP={m['input_tp']}:measured_LRA={m['input_lra']}:"
        f"measured_thresh={m['input_thresh']}:offset={m['target_offset']},"
    )


# -- quality control -----------------------------------------------------------------------


@dataclass(frozen=True)
class CheckInput:
    """What the checks need besides the finished file. Paths are inside the render's work folder."""

    speech_track: Path | None  # the narration as placed on the timeline, before room tone and music
    quiet_spans: Sequence[tuple[float, float]]  # silent scenes, where no speech is expected
    clips: Sequence[tuple[Path, float, float]]  # (scene clip, its start on the timeline, its length)
    has_sound: bool  # narration or music: then the mix must never drop to silence
    caption_problem: str | None = None
    other_problems: Sequence[str] = ()  # found by the program before rendering: lost words, length against the plan


def _spans(log: str, name: str) -> list[tuple[float, float]]:
    """(start, end) pairs from a detect filter's report, e.g. silence_start / silence_end."""
    found, start = [], None
    for kind, value in re.findall(rf"{name}_(start|end):\s*(-?[\d.]+)", log):
        if kind == "start":
            start = float(value)
        elif start is not None:
            found.append((start, float(value)))
            start = None
    if start is not None:
        found.append((start, float("inf")))
    return found


def inspect(
    ff: FFmpeg, video: Path, size: tuple[int, int], expected: float, narrated: bool,
    cut_times: Sequence[float], work: Path, sheet: Path, checks: CheckInput | None = None,
) -> dict[str, Any]:
    """Measure the finished file. `failures` must be empty before it may be delivered.

    Each failure names the check and the second, so the agent can find and fix the cause.
    """
    info = ff.probe(video)
    streams = info["streams"]
    videos = [s for s in streams if s["codec_type"] == "video"]
    audios = [s for s in streams if s["codec_type"] == "audio"]
    duration = float(info["format"]["duration"])
    failures: list[str] = []
    if len(videos) != 1 or (videos[0]["width"], videos[0]["height"]) != size:
        failures.append(f"video stream is not {size[0]}x{size[1]}")
    elif videos[0]["avg_frame_rate"] != f"{FPS}/1":
        failures.append(f"frame rate is {videos[0]['avg_frame_rate']}, expected {FPS}")
    if len(audios) != 1:
        failures.append("there must be exactly one audio stream")
    if abs(duration - expected) > 0.25:
        failures.append(f"duration is {duration:.2f}s, expected {expected:.2f}s")
    if len(videos) == 1 and len(audios) == 1 and videos[0].get("duration") and audios[0].get("duration"):
        drift = abs(float(videos[0]["duration"]) - float(audios[0]["duration"]))
        if drift >= 1 / FPS:
            failures.append(f"sync: picture and sound differ by {drift:.3f}s, more than one frame")

    report: dict[str, Any] = {
        "duration_seconds": round(duration, 2),
        "size": f"{size[0]}x{size[1]}",
        "megabytes": round(int(info["format"]["size"]) / 1_000_000, 1),
    }
    has_sound = checks.has_sound if checks else narrated
    log = ff.run(
        ["-i", str(video), "-vf", f"blackdetect=d={SOUND.max_black}:pix_th=0.06",
         "-af", f"silencedetect=noise={SOUND.floor_db:g}dB:d={SOUND.floor_min}", "-f", "null", "-"]
    )
    for start, end in _spans(log, "black"):
        failures.append(f"black frame: {start:.2f}s to {min(end, duration):.2f}s")
    if has_sound:
        for start, end in _spans(log, "silence"):
            failures.append(f"silent mix: the sound drops below {SOUND.floor_db:g} dB at {start:.2f}s to {min(end, duration):.2f}s")
    if narrated:
        loud = ff.loudness(video)
        report["loudness_lufs"] = round(loud["input_i"], 1)
        report["true_peak_db"] = round(loud["input_tp"], 1)
        if not SOUND.loudness - 1 <= loud["input_i"] <= SOUND.loudness + 1:
            failures.append(f"loudness is {loud['input_i']:.1f} LUFS, target {SOUND.loudness:g} (the editing program "
                            "sets the level itself: a new recording will not fix this, tell the user it is a program fault)")
        if loud["input_tp"] > -1.0:
            failures.append(f"true peak is {loud['input_tp']:.1f} dBTP, the limit is -1")
    if checks:
        failures += _speech_gaps(ff, checks, duration)
        failures += _frozen(ff, checks)
        if checks.caption_problem:
            failures.append(checks.caption_problem)
        failures.extend(checks.other_problems)
    report["failures"] = failures

    work.mkdir(parents=True, exist_ok=True)
    frames = []
    for i, at in enumerate(cut_times):
        still = work / f"frame{i:02d}.jpg"
        ff.frame(video, min(at, duration - 0.1), still)
        with Image.open(still) as opened:
            frames.append((f"{at:.1f}s", opened.convert("RGB")))
    contact_sheet(frames, sheet, columns=5, cell=230)
    return report


def _speech_gaps(ff: FFmpeg, checks: CheckInput, duration: float) -> list[str]:
    """Dead air in the narration itself, measured before room tone and music hide it."""
    if checks.speech_track is None or not checks.speech_track.exists():
        return []
    limit = SOUND.max_speech_gap
    log = ff.run(["-i", str(checks.speech_track), "-af", f"silencedetect=noise={SOUND.noise_db:g}dB:d={limit + 0.01:.2f}",
                  "-f", "null", "-"])
    problems = []
    for whole_start, whole_end in _spans(log, "silence"):
        for start, end in _minus(whole_start, min(whole_end, duration), checks.quiet_spans):
            if end - start <= limit + 0.01:
                continue  # what is left once the deliberately silent scenes are taken out
            if start <= 0.01 and end - start <= SOUND.start + 0.05:
                continue  # the breath before the first word
            if end >= duration - 0.05 and end - start <= SOUND.end + 0.05:
                continue  # the air after the last word
            problems.append(
                f"dead air in the narration: {end - start:.2f}s of silence at {start:.2f}s (limit {limit:g}s). "
                "Remove hold_seconds from spoken scenes or move the line."
            )
    return problems


def _minus(start: float, end: float, holes: Sequence[tuple[float, float]]) -> list[tuple[float, float]]:
    """The parts of [start, end] outside every hole."""
    pieces = [(start, end)]
    for h_start, h_end in sorted(holes):
        pieces = [
            part for a, b in pieces
            for part in ((a, min(b, h_start)), (max(a, h_end), b))
            if part[1] - part[0] > 1e-6
        ]
    return pieces


def _frozen(ff: FFmpeg, checks: CheckInput) -> list[str]:
    """A picture that does not move. Measured per scene clip, without captions, which would hide it."""
    problems = []
    for path, start, length in checks.clips:
        if not path.exists():
            continue
        log = ff.run(["-i", str(path), "-t", f"{length:.3f}", "-vf", f"freezedetect=n=-60dB:d={SOUND.max_frozen}",
                      "-map", "0:v", "-f", "null", "-"])
        for frozen_at in re.findall(r"freeze_start:\s*([\d.]+)", log):
            problems.append(f"frozen picture at {start + float(frozen_at):.2f}s (no movement for {SOUND.max_frozen}s or more)")
    return problems
