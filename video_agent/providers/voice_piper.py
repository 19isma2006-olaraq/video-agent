"""Piper: free, offline, robotic. Only for `demo` and tests, never for a real video."""

from __future__ import annotations

import threading
import wave
from pathlib import Path
from typing import Any, Callable, Sequence

import numpy as np

from ..timing import Word, split_sentences, spread_words
from .base import ProviderError, Speech, Voice, VoiceProvider

VOICES = {
    "tr_TR-dfki-medium": Voice("tr_TR-dfki-medium", "tr", "Turkish, male, calm"),
    "en_US-lessac-medium": Voice("en_US-lessac-medium", "en", "English, female, clear"),
    "en_US-ryan-medium": Voice("en_US-ryan-medium", "en", "English, male, warm"),
    "ru_RU-irina-medium": Voice("ru_RU-irina-medium", "ru", "Russian, female, clear"),
    "ru_RU-dmitri-medium": Voice("ru_RU-dmitri-medium", "ru", "Russian, male, calm"),
}
SENTENCE_GAP = 0.22
SCENE_GAP = 0.32


def trim_silence(samples: np.ndarray, rate: int, keep: float = 0.04) -> np.ndarray:
    """Drop the engine's silent edges so that we control the pauses."""
    loud = np.flatnonzero(np.abs(samples.astype(np.int32)) > 250)
    if loud.size == 0:
        return samples
    pad = int(keep * rate)
    return samples[max(0, loud[0] - pad): loud[-1] + pad]


class PiperVoice(VoiceProvider):
    name = "piper"
    is_paid = False

    def __init__(self, models_dir: Path) -> None:
        self.models_dir = models_dir
        self._loaded: dict[str, Any] = {}
        self._lock = threading.Lock()

    def voices(self) -> list[Voice]:
        return [v for v in VOICES.values() if (self.models_dir / f"{v.id}.onnx").exists()]

    def _load(self, voice: str) -> Any:
        with self._lock:
            if voice not in self._loaded:
                from piper_tts import PiperVoice as Engine

                model = self.models_dir / f"{voice}.onnx"
                if voice not in VOICES or not model.exists():
                    raise ProviderError(f"Voice {voice!r} is not installed in {self.models_dir}.")
                self._loaded[voice] = Engine.load(model)
            return self._loaded[voice]

    def synthesize(
        self,
        segments: Sequence[tuple[int, str]],
        voice: str,
        speed: float,
        target: Path,
        on_submitted: Callable[[str], None] = lambda external_id: None,
        deliveries: Sequence[str] = (),  # Piper has no emotions; that is why it is demo only
    ) -> Speech:
        from piper_tts import SynthesisConfig

        engine = self._load(voice)
        config = SynthesisConfig(length_scale=1.0 / speed)
        pieces: list[np.ndarray] = []
        words: list[Word] = []
        rate, position = 22050, 0
        for index, (scene, text) in enumerate(segments):
            sentences = split_sentences(text)
            for k, sentence in enumerate(sentences):
                chunks = list(engine.synthesize(sentence, config))
                if not chunks:
                    raise ProviderError(f"Piper produced no audio for scene {scene}: {sentence[:60]!r}")
                rate = chunks[0].sample_rate
                audio = np.concatenate([np.frombuffer(c.audio_int16_bytes, dtype=np.int16) for c in chunks])
                audio = trim_silence(audio, rate)
                words += spread_words(sentence, position / rate, (position + len(audio)) / rate, scene)
                last_in_scene = k == len(sentences) - 1
                last_overall = last_in_scene and index == len(segments) - 1
                gap = 0 if last_overall else int((SCENE_GAP if last_in_scene else SENTENCE_GAP) * rate)
                pieces += [audio, np.zeros(gap, dtype=np.int16)]
                position += len(audio) + gap
        with wave.open(str(target), "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(rate)
            out.writeframes(np.concatenate(pieces).tobytes())
        return Speech(target, words, 0.0)
