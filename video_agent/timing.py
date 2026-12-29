"""When is each word and each scene spoken? Needed for cuts and captions.

Sources, best first: exact sentence times from the voice engine, word timestamps from
speech-to-text matched against the script, the pauses in the recording, and a character-weighted estimate.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any, Sequence

# Spoken characters per second without pauses, measured on Eleven v4 (Zeekr video, 2026-12-21: the
# old flat 14.5 "pauses included" predicted 29 s for a dialogue that took 38 s after pause shortening).
CHARS_PER_SECOND = {"tr": 13.8, "en": 14.3, "ru": 12.8, "az": 13.3}
SENTENCE_PAUSE = 0.18  # what pause shortening leaves between sentences
SPEAKER_CHANGE = 0.15  # a new voice needs a moment to start
SOUND_TAG = 0.5  # [laughs], [sighs], [gasps] ... are heard, not just a colour
SOUND_TAGS = ("laugh", "sigh", "gasp", "cry", "sob", "exhale", "inhale", "cough", "giggle", "chuckle", "snort", "gulp")
_SENTENCE = re.compile(r"(?<=[.!?…])[\"'”»)]*\s+")
_STRIP = re.compile(r"[^\w]+", re.UNICODE)


@dataclass(frozen=True)
class Word:
    text: str
    start: float
    end: float
    scene: int

    def to_dict(self) -> dict[str, Any]:
        return {"w": self.text, "s": round(self.start, 3), "e": round(self.end, 3), "scene": self.scene}


@dataclass(frozen=True)
class HeardWord:
    text: str
    start: float
    end: float


def split_sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCE.split(text.strip()) if s.strip()]


def estimate_seconds(text: str, language: str) -> float:
    """Plain narration, one voice: characters plus the pauses between sentences."""
    return len(text) / CHARS_PER_SECOND.get(language, 13.8) + SENTENCE_PAUSE * len(split_sentences(text))


def estimate_lines(lines: Sequence[tuple[str, str]], language: str) -> float:
    """A whole narration as (speaker, words with voice tags): also counts speaker changes and audible tags."""
    tag = re.compile(r"\[([^\[\]\n]{1,40})\]")
    seconds = 0.0
    for i, (speaker, words) in enumerate(lines):
        seconds += estimate_seconds(" ".join(tag.sub(" ", words).split()), language)
        seconds += SOUND_TAG * sum(any(s in t.lower() for s in SOUND_TAGS) for t in tag.findall(words))
        if i and lines[i - 1][0] != speaker:
            seconds += SPEAKER_CHANGE
    return seconds


def spread_words(text: str, start: float, end: float, scene: int) -> list[Word]:
    """Distribute words over a span by length; punctuation earns a short pause."""
    tokens = text.split()
    if not tokens:
        return []

    def weight(token: str) -> float:
        pause = 4.0 if token[-1] in ".!?…" else 2.5 if token[-1] in ",;:—-" else 0.0
        return len(token) + 1.5 + pause

    weights = [weight(t) for t in tokens]
    scale = (end - start) / sum(weights)
    words, cursor = [], start
    for token, w in zip(tokens, weights):
        nxt = cursor + w * scale
        words.append(Word(token, cursor, nxt, scene))
        cursor = nxt
    return words


def estimate_words(segments: Sequence[tuple[int, str]], duration: float) -> list[Word]:
    """Fallback: the whole script spread evenly over the audio."""
    total = sum(len(t) + 8 for _, t in segments) or 1
    words, cursor = [], 0.0
    for scene, text in segments:
        span = duration * (len(text) + 8) / total
        words += spread_words(text, cursor, cursor + span * 0.97, scene)
        cursor += span
    return words


def align_to_pauses(
    segments: Sequence[tuple[int, str]], silences: Sequence[tuple[float, float]], duration: float
) -> list[Word] | None:
    """Find the pause that follows each sentence, then spread the words inside every sentence.

    Chooses the set of pauses that fits the sentence lengths best, preferring long pauses, because
    an actor also pauses inside a sentence. None if there are fewer pauses than sentence ends.
    """
    sentences = [(scene, sentence) for scene, text in segments for sentence in split_sentences(text)]
    if not sentences:
        return None
    begin = next((e for s, e in silences if s <= 0.05), 0.0)
    finish = next((s for s, e in silences if e >= duration - 0.05 and s > begin), duration)
    pauses = [(s, e) for s, e in silences if s > begin + 0.05 and e < finish - 0.05]
    count = len(sentences)
    if len(pauses) < count - 1 or finish - begin < 0.3 * count:
        return None

    lengths = [len(t) + 2.0 for _, t in sentences]
    quiet = [0.0]  # total length of the pauses before each pause
    for s, e in pauses:
        quiet.append(quiet[-1] + e - s)
    spoken = finish - begin - quiet[-1]
    expected = [max(0.2, spoken * n / sum(lengths)) for n in lengths]
    starts = [begin] + [e for _, e in pauses]  # where the next sentence could begin
    ends = [s for s, _ in pauses] + [finish]  # where a sentence could stop

    def cost(i: int, frm: int, to: int) -> float:
        voiced = ends[to] - starts[frm] - (quiet[to] - quiet[frm])  # without the pauses inside the sentence
        miss = (voiced - expected[i]) / expected[i]
        pause = min(0.8, pauses[to][1] - pauses[to][0]) if to < len(pauses) else 0.8
        return miss * miss + 0.2 * (0.8 - pause)

    # best[j]: cheapest way to end sentence i at ends[j]; back[i][j]: where that sentence began
    best = [cost(0, 0, j) if j < len(pauses) or count == 1 else float("inf") for j in range(len(ends))]
    back: list[list[int]] = [[0] * len(ends)]
    for i in range(1, count):
        row, origin = [], []
        for j in range(len(ends)):
            options = [(best[k] + cost(i, k + 1, j), k + 1) for k in range(j)]
            value, came = min(options, default=(float("inf"), 0))
            row.append(value)
            origin.append(came)
        best = row
        back.append(origin)
    at, spans = len(ends) - 1, []
    if best[at] == float("inf"):
        return None
    for i in range(count - 1, -1, -1):
        spans.append((starts[back[i][at]], ends[at]))
        at = back[i][at] - 1
    words: list[Word] = []
    for (scene, sentence), (start, end) in zip(sentences, reversed(spans)):
        words += spread_words(sentence, start, end, scene)
    return words


def _key(token: str) -> str:
    folded = token.replace("İ", "i").replace("I", "ı").lower().replace("ı", "i").replace("ё", "е")
    return _STRIP.sub("", folded)


def align_words(segments: Sequence[tuple[int, str]], heard: Sequence[HeardWord], duration: float) -> list[Word] | None:
    """Put speech-to-text timestamps onto the script's own words (the script's spelling wins).

    Returns None when too little matches, so the caller can fall back to the estimate.
    """
    script = [(token, scene) for scene, text in segments for token in text.split()]
    if not script or not heard:
        return None
    matcher = SequenceMatcher(None, [_key(t) for t, _ in script], [_key(h.text) for h in heard], autojunk=False)
    times: list[tuple[float, float] | None] = [None] * len(script)
    for block in matcher.get_matching_blocks():
        for k in range(block.size):
            h = heard[block.b + k]
            times[block.a + k] = (h.start, h.end)
    if sum(t is not None for t in times) < 0.6 * len(script):
        return None

    words: list[Word] = []
    i = 0
    while i < len(script):
        if times[i] is not None:
            words.append(Word(script[i][0], *times[i], script[i][1]))  # type: ignore[misc]
            i += 1
            continue
        j = i
        while j < len(script) and times[j] is None:
            j += 1
        left = words[-1].end if words else 0.0
        right = times[j][0] if j < len(script) else duration  # type: ignore[index]
        step = max(0.0, right - left) / (j - i)
        words += [
            Word(script[k][0], left + (k - i) * step, left + (k - i + 1) * step, script[k][1]) for k in range(i, j)
        ]
        i = j
    return _monotonic(words, duration)


def _monotonic(words: list[Word], duration: float) -> list[Word]:
    fixed, cursor = [], 0.0
    for w in words:
        start = min(max(w.start, cursor), duration)
        end = min(max(w.end, start + 0.01), max(duration, start + 0.01))
        fixed.append(Word(w.text, start, end, w.scene))
        cursor = start
    return fixed


def segment_times(segments: Sequence[tuple[int, str]], words: Sequence[Word]) -> list[dict[str, Any]]:
    """First and last spoken moment of every scene."""
    spans = []
    for scene, _ in segments:
        mine = [w for w in words if w.scene == scene]
        spans.append({"scene": scene, "start": round(mine[0].start, 3), "end": round(mine[-1].end, 3)})
    return spans
