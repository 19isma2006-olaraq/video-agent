"""Pause shortening: every recording passes through here before editing, whatever the agent decided.

Voice engines leave long, completely silent gaps between sentences and especially between two
speakers of a dialogue. They make a video feel slow and artificial. Each gap is classified by what
surrounds it (inside a sentence, between sentences, a scene change, a dramatic pause, the end) and
cut down to the length in `config.SOUND`. Only silence is removed: the cut sits in the middle of the
gap, so the beginning and end of every word stay, the speed and pitch do not change, and each cut
gets a short fade.
"""

from __future__ import annotations

import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

import numpy as np

from .config import SOUND, SoundRules
from .timing import Word

SENTENCE_END = ".!?…"


@dataclass(frozen=True)
class Gap:
    start: float
    end: float
    kind: str  # start, in_sentence, between_sentences, scene_change, dramatic, end
    keep: float

    @property
    def removed(self) -> float:
        return max(0.0, (self.end - self.start) - self.keep)


@dataclass(frozen=True)
class Result:
    gaps: list[Gap]  # every pause that was shortened
    seconds_before: float
    seconds_after: float
    speech_kept: float = 1.0  # audible samples after / before: below 1 means sound, not only silence, was cut

    def to_time(self, t: float) -> float:
        """Where a moment of the original recording ends up in the shortened one."""
        shift = 0.0
        for gap in self.gaps:
            cut_from, cut_to = _cut(gap)
            if t <= cut_from:
                break
            shift += min(t, cut_to) - cut_from
        return max(0.0, min(t - shift, self.seconds_after))

    def report(self) -> dict:
        kinds: dict[str, int] = {}
        for gap in self.gaps:
            kinds[gap.kind] = kinds.get(gap.kind, 0) + 1
        return {
            "shortened": len(self.gaps), "removed_seconds": round(self.seconds_before - self.seconds_after, 2),
            "by_kind": kinds, "speech_kept": round(self.speech_kept, 4),
        }


def _cut(gap: Gap) -> tuple[float, float]:
    """The part of a gap that is removed. The end gap keeps its beginning, all others keep both edges."""
    if gap.kind == "end":
        return gap.start + gap.keep, gap.end
    if gap.kind == "start":
        return gap.start, gap.end - gap.keep
    half = gap.keep / 2
    return gap.start + half, gap.end - half


def classify(
    silences: Sequence[tuple[float, float]], words: Sequence[Word], duration: float,
    line_ends: set[int] = frozenset(), dramatic_scenes: set[int] = frozenset(), rules: SoundRules = SOUND,
) -> list[Gap]:
    """Which pauses to shorten, and to what. `line_ends`: indexes of words after which a speaker stops."""
    gaps = []
    for start, end in silences:
        if end - start < rules.untouched_below:
            continue
        if start <= 0.02:
            kind = "start"
        elif end >= duration - 0.02:
            kind = "end"
        else:
            middle = (start + end) / 2
            before = [i for i, w in enumerate(words) if w.start < middle]
            k = before[-1] if before else None
            after = words[k + 1] if k is not None and k + 1 < len(words) else None
            if k is None or after is None:
                kind = "between_sentences"
            elif words[k].scene != after.scene:
                kind = "dramatic" if words[k].scene in dramatic_scenes else "scene_change"
            elif words[k].text[-1:] in SENTENCE_END or k in line_ends:
                kind = "between_sentences"
            else:
                kind = "in_sentence"
        keep = getattr(rules, kind)
        if end - start > keep:
            gaps.append(Gap(start, end, kind, keep))
    return gaps


def shorten(
    source: Path, target: Path, silences: Sequence[tuple[float, float]], words: Sequence[Word],
    line_ends: set[int] = frozenset(), dramatic_scenes: set[int] = frozenset(), rules: SoundRules = SOUND,
) -> Result:
    """Write `target` with every long pause shortened, and say how the times moved."""
    with wave.open(str(source), "rb") as wav:
        rate, channels, width = wav.getframerate(), wav.getnchannels(), wav.getsampwidth()
        if (channels, width) != (1, 2):
            raise ValueError("pause shortening needs mono 16-bit audio")
        samples = np.frombuffer(wav.readframes(wav.getnframes()), dtype=np.int16)
    duration = len(samples) / rate
    gaps = classify(silences, words, duration, line_ends, dramatic_scenes, rules)
    fade = max(1, round(rules.fade * rate))
    pieces, cursor = [], 0
    for gap in gaps:
        cut_from, cut_to = (round(t * rate) for t in _cut(gap))
        pieces.append(samples[cursor:cut_from])
        cursor = cut_to
    pieces.append(samples[cursor:])
    out = []
    for i, piece in enumerate(pieces):
        piece = piece.astype(np.float32)
        n = min(fade, len(piece))
        if i > 0 and n:
            piece[:n] *= np.linspace(0.0, 1.0, n, dtype=np.float32)
        if i < len(pieces) - 1 and n:
            piece[-n:] *= np.linspace(1.0, 0.0, n, dtype=np.float32)
        out.append(piece)
    joined = np.concatenate(out) if out else np.zeros(0, np.float32)
    # The end of the video: exactly `rules.end` of air after the last word, added if the recording had less.
    last_voice = _last_sound(joined, rate, rules.noise_db)
    wanted = int(round((last_voice + rules.end) * rate))
    if len(joined) < wanted:
        joined = np.concatenate([joined, np.zeros(wanted - len(joined), np.float32)])
    joined = np.clip(joined, -32768, 32767).astype(np.int16)
    loud = 32768 * 10 ** (rules.noise_db / 20)
    before = int((np.abs(samples.astype(np.int32)) > loud).sum())
    kept = int((np.abs(joined.astype(np.int32)) > loud).sum()) / before if before else 1.0
    with wave.open(str(target), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(joined.tobytes())
    return Result(gaps, duration, len(joined) / rate, kept)


def _last_sound(samples: np.ndarray, rate: int, noise_db: float) -> float:
    """Time of the last sample louder than the pause threshold."""
    limit = 32768 * 10 ** (noise_db / 20)
    loud = np.flatnonzero(np.abs(samples) > limit)
    return (loud[-1] + 1) / rate if len(loud) else len(samples) / rate


def move_words(words: Sequence[Word], result: Result) -> list[Word]:
    return [Word(w.text, result.to_time(w.start), max(result.to_time(w.end), result.to_time(w.start) + 0.01), w.scene)
            for w in words]
