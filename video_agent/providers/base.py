"""Interfaces for everything that can be swapped: voice, images and speech-to-text.

Free and paid services look the same to the rest of the program. `is_paid` is what sends a
call through the approval and budget guard.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Sequence

from ..timing import HeardWord, Word


class ProviderError(RuntimeError):
    """A service call failed.

    `retryable`: the same request may work later. `maybe_charged`: a paid request was sent
    and we do not know whether it went through, so its credits must stay on hold. `finished`: that
    paid job is over and will never give a result, so its price is counted as spent.
    """

    def __init__(
        self, message: str, retryable: bool = False, maybe_charged: bool = False, finished: bool = False
    ) -> None:
        super().__init__(message)
        self.retryable = retryable
        self.maybe_charged = maybe_charged
        self.finished = finished


@dataclass(frozen=True)
class Voice:
    id: str
    language: str  # tr | en | ru, or "*" for multilingual voices
    label: str


@dataclass(frozen=True)
class Speech:
    """`words` is filled when the engine knows exact times; otherwise they are derived later."""

    path: Path
    words: list[Word] | None = None
    charged: float | None = None


@dataclass(frozen=True)
class Picture:
    data: bytes  # an encoded image file
    charged: float | None = None  # credits, when the service reports them


@dataclass(frozen=True)
class Transcript:
    text: str
    language: str
    words: list[HeardWord]


class VoiceProvider(ABC):
    name: str = "voice"
    is_paid: bool = False
    available: bool = True
    native_speed: bool = True  # False: the program changes the speed itself, without a new recording
    can_resume: bool = False  # True: `resume=<external id>` collects an earlier paid job instead of buying again
    # True: quote() and synthesize() also accept `script` [(scene, speaker, words with voice tags)] and
    # `cast` {speaker: voice id}, so characters speak with their own voices and the tags reach the engine.
    speaks_dialogue: bool = False

    @abstractmethod
    def voices(self) -> list[Voice]: ...

    def quote(self, segments: Sequence[tuple[int, str]], voice: str, deliveries: Sequence[str] = ()) -> float | None:
        """Price in credits, known before anything is bought. None = unknown = blocked."""
        return 0.0 if not self.is_paid else None

    @abstractmethod
    def synthesize(
        self,
        segments: Sequence[tuple[int, str]],
        voice: str,
        speed: float,
        target: Path,
        on_submitted: Callable[[str], None] = lambda external_id: None,
        deliveries: Sequence[str] = (),
    ) -> Speech:
        """`deliveries` holds the emotion of every segment, in the same order."""


class ImageProvider(ABC):
    name: str = "images"
    is_paid: bool = False
    supports_reference: bool = False
    available: bool = True
    can_resume: bool = False

    def quote(self, aspect: str) -> float | None:
        """Price of one picture in credits, known before anything is bought. None = unknown = blocked."""
        return 0.0 if not self.is_paid else None

    @abstractmethod
    def generate(
        self, prompt: str, aspect: str, reference: Path | None,
        on_submitted: Callable[[str], None] = lambda external_id: None,
    ) -> Picture: ...


class SpeechToText(ABC):
    name: str = "stt"

    @abstractmethod
    def transcribe(self, audio: Path, language: str | None = None) -> Transcript: ...
