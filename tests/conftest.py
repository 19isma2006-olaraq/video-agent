"""Shared fakes. No test talks to a network service or spends anything."""

from __future__ import annotations

import copy
import io
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Sequence

import pytest

from video_agent.budget import Ledger
from video_agent.config import Settings, find_binary
from video_agent.jobs import JobStore
from video_agent.media import FFmpeg
from video_agent.providers.base import Picture, ProviderError, Speech, SpeechToText, Transcript, Voice, VoiceProvider
from video_agent.providers.mock import MockImages
from video_agent.skills import SkillLibrary
from video_agent.studio import Studio
from video_agent.timing import split_sentences, spread_words
from video_agent.tools import ToolExecutor
from video_agent.trace import Tracer

CHAT = 777

# ---------------------------------------------------------------- model fakes


def tool_use(name: str, args: dict[str, Any], id: str | None = None) -> SimpleNamespace:
    return SimpleNamespace(type="tool_use", id=id or f"tu_{name}", name=name, input=args)


def text(value: str) -> SimpleNamespace:
    return SimpleNamespace(type="text", text=value)


def thinking(value: str) -> SimpleNamespace:
    return SimpleNamespace(type="thinking", thinking=value, signature="sig")


def response(*blocks: Any, stop_reason: str | None = None, output_tokens: int = 20) -> SimpleNamespace:
    if stop_reason is None:
        stop_reason = "tool_use" if any(b.type == "tool_use" for b in blocks) else "end_turn"
    usage = SimpleNamespace(
        input_tokens=100, output_tokens=output_tokens, cache_read_input_tokens=0, cache_creation_input_tokens=0
    )
    return SimpleNamespace(content=list(blocks), stop_reason=stop_reason, usage=usage)


class ScriptedLLM:
    """Plays back prepared responses and records every request it received."""

    def __init__(self, responses: Sequence[Any]) -> None:
        self.responses = list(responses)
        self.requests: list[list[dict[str, Any]]] = []

    def create(self, *, system: str, tools: list[dict], messages: list[dict]) -> Any:
        self.requests.append(copy.deepcopy(messages))
        if not self.responses:
            raise AssertionError("ScriptedLLM ran out of responses")
        item = self.responses.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item() if callable(item) else item


class LoopingLLM:
    """Asks for the same harmless tool forever."""

    def __init__(self, output_tokens: int = 20) -> None:
        self.calls = 0
        self.output_tokens = output_tokens

    def create(self, *, system: str, tools: list[dict], messages: list[dict]) -> Any:
        self.calls += 1
        return response(
            tool_use("get_project_status", {}, id=f"tu_{self.calls}"), output_tokens=self.output_tokens
        )


# ---------------------------------------------------------------- service fakes


class FakeVoice(VoiceProvider):
    """Writes a short tone. Paid or free, and can be told to fail."""

    name = "fake"

    def __init__(
        self, paid: bool = False, price: float | None = 1.5, dialogue: bool = False, native_speed: bool = True
    ) -> None:
        self.is_paid = paid
        self.price = price
        self.speaks_dialogue = dialogue
        self.native_speed = native_speed
        self.calls = 0
        self.fail: Exception | None = None
        self.extras: dict[str, Any] = {}

    def voices(self) -> list[Voice]:
        return [
            Voice("tr-voice", "tr", "Turkish, test"), Voice("en-voice", "en", "English, test"),
            Voice("tr-boy", "tr", "Turkish boy, test"), Voice("tr-girl", "tr", "Turkish girl, test"),
        ]

    def quote(
        self, segments: Sequence[tuple[int, str]], voice: str, deliveries: Sequence[str] = (), **extras: Any
    ) -> float | None:
        assert not extras or self.speaks_dialogue, "script and cast only go to a voice that speaks dialogue"
        return self.price if self.is_paid else 0.0

    def synthesize(
        self, segments: Sequence[tuple[int, str]], voice: str, speed: float, target: Path,
        on_submitted: Callable[[str], None] = lambda external_id: None, deliveries: Sequence[str] = (),
        **extras: Any,
    ) -> Speech:
        import wave

        import numpy as np

        assert not extras or self.speaks_dialogue, "script and cast only go to a voice that speaks dialogue"
        self.calls += 1
        self.deliveries = list(deliveries)
        self.extras = extras
        on_submitted("ext-1")
        if self.fail:
            raise self.fail
        rate, words, cursor = 22050, [], 0.0
        for scene, line in segments:
            for sentence in split_sentences(line):
                span = len(sentence) / 15
                words += spread_words(sentence, cursor, cursor + span, scene)
                cursor += span + 0.2
        tone = (6000 * np.sin(np.arange(int(cursor * rate)) / rate * 440 * 2 * np.pi)).astype(np.int16)
        with wave.open(str(target), "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(rate)
            out.writeframes(tone.tobytes())
        return Speech(target, words, None)


class PaidImages(MockImages):
    """The placeholder painter with a price tag."""

    name = "paid-images"
    is_paid = True

    def __init__(self, price: float | None = 0.5) -> None:
        self.price = price
        self.calls = 0
        self.fail: Exception | None = None

    def quote(self, aspect: str) -> float | None:
        return self.price

    def generate(self, prompt: str, aspect: str, reference: Path | None, on_submitted: Any = lambda _: None) -> Picture:
        self.calls += 1
        on_submitted(f"img-{self.calls}")
        if self.fail:
            raise self.fail
        return super().generate(prompt, aspect, reference)


class FakeSTT(SpeechToText):
    def __init__(self, heard: str = "Deniz feneri hakkında video yap", language: str = "tr") -> None:
        self.heard, self.language = heard, language
        self.fail: ProviderError | None = None

    def transcribe(self, audio: Path, language: str | None = None) -> Transcript:
        if self.fail:
            raise self.fail
        return Transcript(self.heard, language or self.language, [])


class RecordingOutbox:
    def __init__(self) -> None:
        self.texts: list[str] = []
        self.progresses: list[str] = []
        self.pictures: list[list[str]] = []
        self.videos: list[tuple[Path, str]] = []
        self.approvals: list[tuple[str, str]] = []

    def text(self, chat_id: int, text: str) -> None:
        self.texts.append(text)

    def progress(self, chat_id: int, text: str) -> None:
        self.progresses.append(text)

    def images(self, chat_id: int, items: Sequence[tuple[Path, str]]) -> None:
        self.pictures.append([label for _, label in items])

    def video(self, chat_id: int, path: Path, caption: str, size: tuple[int, int], seconds: float) -> None:
        self.videos.append((path, caption))

    def approval(self, chat_id: int, approval_id: str, text: str) -> None:
        self.approvals.append((approval_id, text))


# ---------------------------------------------------------------- fixtures


@pytest.fixture(autouse=True)
def program_language() -> Any:
    """Program messages are Azerbaijani in tests unless a test switches; a switch never leaks."""
    from video_agent import texts

    texts.use("az")
    yield texts
    texts.use("az")


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """A forgotten fake fails the test instead of reaching a real service."""
    import socket

    def refuse(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("tests must not open network connections")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    from video_agent.providers.higgsfield import HiggsfieldCli

    monkeypatch.setattr(HiggsfieldCli, "_execute", refuse)  # the real program would not be stopped by the line above


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return replace(
        Settings(), higgsfield_cli=tmp_path / "not-installed.exe", data_dir=tmp_path / "data", ffmpeg=find_binary("ffmpeg"), ffprobe=find_binary("ffprobe"),
        max_turns=12, credit_cap=30.0, video_credit_cap=15.0,  # small limits keep the guard tests readable
    )


@pytest.fixture
def ledger(settings: Settings) -> Ledger:
    return Ledger(settings.ledger_file, settings.credit_cap, settings.video_credit_cap)


@pytest.fixture
def tracer() -> Tracer:
    return Tracer(path=None, stream=io.StringIO())


@pytest.fixture
def outbox() -> RecordingOutbox:
    return RecordingOutbox()


@pytest.fixture
def make_executor(settings: Settings, ledger: Ledger, tracer: Tracer, outbox: RecordingOutbox) -> Callable[..., ToolExecutor]:
    def make(
        voice: VoiceProvider | None = None, job: Any = None, images: Any = None, helpers: Any = None, **overrides: Any
    ) -> ToolExecutor:
        return ToolExecutor(
            job=job or JobStore(settings.jobs_dir).create(CHAT), settings=replace(settings, **overrides), ledger=ledger,
            skills=SkillLibrary(settings.skills_dir), images=images or MockImages(), voice=voice or FakeVoice(), stt=None,
            ff=FFmpeg(settings.ffmpeg, settings.ffprobe), outbox=outbox, tracer=tracer, helpers=helpers,
        )

    return make


@pytest.fixture
def make_studio(settings: Settings, ledger: Ledger, tracer: Tracer, outbox: RecordingOutbox) -> Callable[..., Studio]:
    def make(
        llm: Any, voice: VoiceProvider | None = None, stt: SpeechToText | None = None, helpers: Any = None,
        **overrides: Any,
    ) -> Studio:
        return Studio(
            settings=replace(settings, **overrides), llm=llm, ledger=ledger, skills=SkillLibrary(settings.skills_dir),
            images=MockImages(), voice=voice or FakeVoice(), stt=stt, outbox=outbox, tracer=tracer,
            jobs=JobStore(settings.jobs_dir), helpers=helpers,
        )

    return make


LINES = ("Fırtına köprüyü yıktı.", "Ama ışık hiç sönmedi.", "Sabah kırk denizci eve döndü.")


def plan_args(lines: Sequence[str] = LINES, **changes: Any) -> dict[str, Any]:
    args = {
        "title": "Deniz feneri", "language": "tr", "aspect": "9:16", "target_seconds": None,
        "style": "painterly, large clean shapes",
        "characters": [{"name": "keeper", "description": "an old man with a white beard and a yellow raincoat"}],
        "scenes": [
            {"scene": i, "narration": line, "delivery": f"tense, level {i}", "visual": f"picture {i}", "hold_seconds": 0,
             "dramatic_pause": False}
            for i, line in enumerate(lines, 1)
        ],
    }
    return {**args, **changes}


def image_args(scene: int, prompt: str = "A lighthouse in a storm, wide shot", reference: int | None = None) -> dict:
    return {"scene": scene, "prompt": prompt, "reference_scene": reference}


def render_args(scenes: int = 3, **changes: Any) -> dict[str, Any]:
    args = {
        "scenes": [{"scene": i, "motion": "zoom_in", "transition": "cut"} for i in range(1, scenes + 1)],
        "transition_seconds": 0.4, "caption_style": "highlight", "caption_position": "lower", "color": "rich",
        "vignette": False, "music": None, "music_level": "low",
    }
    return {**args, **changes}


VOICE = {"voice": "tr-voice", "speed": 1.0}
