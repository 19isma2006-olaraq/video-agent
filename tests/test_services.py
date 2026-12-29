"""Request building, free services (with fake HTTP), skills and settings."""

from __future__ import annotations

import base64
import io
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from video_agent import providers
from video_agent.config import PROJECT_ROOT, Settings, is_peak
from video_agent.llm import build_params
from video_agent.providers.base import ProviderError
from video_agent.providers.image_cloudflare import CloudflareImages
from video_agent.providers.stt_groq import GroqWhisper
from video_agent.providers.voice_piper import PiperVoice
from video_agent.skills import SkillLibrary, parse_skill


class Http:
    def __init__(self, *answers: Any) -> None:
        self.answers, self.requests = list(answers), []

    def post(self, url: str, **kwargs: Any) -> Any:
        self.requests.append((url, kwargs))
        return self.answers.pop(0)


def answer(body: Any, status: int = 200, headers: dict[str, str] | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        ok=status < 400, status_code=status, headers=headers or {"content-type": "application/json"},
        json=lambda: body, text=str(body), content=b"",
    )


def jpeg(size: tuple[int, int] = (864, 1536)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, "teal").save(buffer, "JPEG")
    return buffer.getvalue()


# -- model request -------------------------------------------------------------------------------


def test_request_differs_only_where_the_provider_needs_it() -> None:
    tool = {"name": "t", "strict": True, "input_schema": {}}
    args = {"system": "s", "tools": [tool], "messages": []}
    deepseek = build_params(Settings(), **args)
    claude = build_params(Settings(provider="claude", model="claude-opus-5-5"), **args)
    assert "strict" not in deepseek["tools"][0] and "fallbacks" not in deepseek
    assert claude["tools"][0]["strict"] and claude["cache_control"] and claude["fallbacks"] == "default"
    assert all("tool_choice" not in p and "temperature" not in p for p in (deepseek, claude))


def test_cost_counts_cache_and_peak_hours() -> None:
    usage = SimpleNamespace(
        input_tokens=1_000_000, output_tokens=1_000_000, cache_read_input_tokens=1_000_000, cache_creation_input_tokens=0
    )
    quiet = datetime(2026, 12, 19, 8, tzinfo=timezone.utc)  # Saturday
    busy = datetime(2026, 12, 18, 8, tzinfo=timezone.utc)  # Friday
    assert not is_peak(quiet) and is_peak(busy)
    assert Settings().llm_cost(usage, quiet) == pytest.approx(0.753)
    assert Settings().llm_cost(usage, busy) == pytest.approx(1.506)
    assert Settings(model="unknown").llm_cost(usage, quiet) == pytest.approx(28)


# -- free services -------------------------------------------------------------------------------------


def test_cloudflare_request_and_reference(tmp_path: Path) -> None:
    http = Http(answer({"result": {"image": base64.b64encode(jpeg()).decode()}, "success": True}))
    reference = tmp_path / "r.jpg"
    reference.write_bytes(jpeg())
    data = CloudflareImages("acc", "tok", http).generate("a sea", "9:16", reference).data
    assert Image.open(io.BytesIO(data)).size == (864, 1536)
    form = http.requests[0][1]["files"]
    assert form["prompt"] == (None, "a sea") and form["height"] == (None, "1536")
    assert max(Image.open(io.BytesIO(form["input_image_0"][1])).size) < 512


def test_service_errors_are_readable_and_keep_keys_out() -> None:
    http = Http(answer({"errors": [{"message": "prompt flagged"}]}, 400))
    with pytest.raises(ProviderError, match="prompt flagged") as caught:
        CloudflareImages("acc", "tok", http).generate("x", "1:1", None)
    assert "tok" not in str(caught.value) and len(http.requests) == 1  # 400 is not retried


def test_used_up_quota_is_reported_at_once() -> None:
    http = Http(answer({"error": {"message": "limit"}}, 429, {"retry-after": "7200"}))
    with pytest.raises(ProviderError, match="120 minutes"):
        CloudflareImages("acc", "tok", http).generate("x", "1:1", None)


def test_groq_reads_telegram_voice(tmp_path: Path) -> None:
    http = Http(answer({"text": " Merhaba dünya ", "language": "Turkish", "words": [{"word": " Merhaba", "start": 0, "end": 0.5}]}))
    voice = tmp_path / "1.oga"
    voice.write_bytes(b"OggS")
    heard = GroqWhisper("key", http).transcribe(voice)
    assert (heard.text, heard.language, heard.words[0].text) == ("Merhaba dünya", "tr", "Merhaba")
    assert http.requests[0][1]["files"]["file"][0] == "1.ogg"


def test_azerbaijani_detection_is_read_again_as_turkish(tmp_path: Path) -> None:
    http = Http(answer({"text": "a", "language": "Azerbaijani"}), answer({"text": "b", "language": "Turkish"}))
    voice = tmp_path / "1.ogg"
    voice.write_bytes(b"x")
    heard = GroqWhisper("key", http).transcribe(voice)
    assert (heard.text, heard.language) == ("b", "tr") and ("language", "tr") in http.requests[1][1]["data"]


def test_missing_keys_are_named() -> None:
    with pytest.raises(ProviderError, match="GROQ_API_KEY"):
        GroqWhisper("")
    with pytest.raises(ProviderError, match="CLOUDFLARE"):
        CloudflareImages("", "")


def test_agent_can_talk_and_plan_before_higgsfield_is_connected(settings: Settings) -> None:
    from video_agent.prompts import build_system_prompt
    from video_agent.tools import build_schemas

    images, voice = providers.build_images(settings), providers.build_voice(settings)
    names = {t["name"] for t in build_schemas(voice, images)}
    assert {"save_plan", "ask_user", "load_skill"} <= names
    assert not names & {"generate_image", "generate_voiceover", "render_video", "request_approval"}
    prompt = build_system_prompt(settings, SkillLibrary(settings.skills_dir), voice, images)
    assert "not connected yet" in prompt
    with pytest.raises(ProviderError, match="not connected"):
        images.generate("x", "9:16", None)


def test_bot_works_with_text_only_when_groq_is_missing(settings: Settings, monkeypatch) -> None:
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    assert providers.build_stt(replace(settings, stt_provider="groq")) is None


def test_placeholders_and_robotic_voice_never_reach_a_real_video(settings: Settings) -> None:
    with pytest.raises(ProviderError, match="only for the demo"):
        providers.build_images(replace(settings, image_provider="mock"))
    with pytest.raises(ProviderError, match="only for the demo"):
        providers.build_voice(replace(settings, voice_provider="piper"))


@pytest.mark.parametrize("voice, line", [
    ("tr_TR-dfki-medium", "Işık sönmedi. Gemi döndü."), ("en_US-ryan-medium", "The light stayed on. Ships came home."),
    ("ru_RU-irina-medium", "Свет не погас. Корабли вернулись."),
])
def test_piper_speaks_every_language(tmp_path: Path, voice: str, line: str) -> None:
    engine = PiperVoice(PROJECT_ROOT / "models" / "piper")
    if voice not in {v.id for v in engine.voices()}:
        pytest.skip("voice model not downloaded")
    speech = engine.synthesize([(1, line)], voice, 1.0, tmp_path / "v.wav")
    assert (tmp_path / "v.wav").stat().st_size > 40_000
    assert " ".join(w.text for w in speech.words) == line
    assert all(a.end <= b.start + 1e-6 for a, b in zip(speech.words, speech.words[1:]))


# -- skills ---------------------------------------------------------------------------------------------


def test_only_names_and_descriptions_are_always_loaded() -> None:
    library = SkillLibrary(PROJECT_ROOT / ".claude" / "skills")
    assert len(library.skills) == 14
    index = library.index()
    for skill in library.skills.values():
        assert skill.description in index and skill.body[:80] not in index
        assert 500 < len(skill.body) < 5000


def test_skills_only_mention_options_that_exist() -> None:
    """A skill that names a removed option would make the model call fail."""
    import re

    from video_agent import captions, render

    def table(name: str) -> set[str]:
        body = SkillLibrary(PROJECT_ROOT / ".claude" / "skills").get(name).body
        cells = re.findall(r"^\| ((?:`\w+`(?:, )?)+) \|", body, re.MULTILINE)
        return {option for cell in cells for option in re.findall(r"`(\w+)`", cell)}

    assert table("camera-motion") == {*render.MOTIONS, "motion"}
    assert table("transitions") == {*render.TRANSITIONS, "transition"}
    assert table("color-finish") == {*render.COLORS, "color"}
    body = SkillLibrary(PROJECT_ROOT / ".claude" / "skills").get("captions").body
    assert all(f"`{s}`" in body for s in (*captions.STYLES, *captions.POSITIONS))


def test_broken_skill_is_reported(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    path = tmp_path / "a" / "SKILL.md"
    path.write_text("---\nname: b\ndescription: x\n---\nbody", encoding="utf-8")
    with pytest.raises(ValueError, match="folder name"):
        parse_skill(path)


def test_doctor_never_generates_a_paid_picture(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    from video_agent.doctor import online_checks

    from .conftest import PaidImages

    images = PaidImages()
    monkeypatch.setattr(providers, "build_images", lambda _: images)
    assert "nothing generated" in dict(online_checks(settings))["images"]()
    assert images.calls == 0


def test_agent_knows_that_it_cannot_hear_yet(settings: Settings) -> None:
    from video_agent.prompts import build_system_prompt

    voice = providers.build_voice(settings)
    skills = SkillLibrary(settings.skills_dir)
    assert "can only write" in build_system_prompt(settings, skills, voice, hears=False)
    assert "can only write" not in build_system_prompt(settings, skills, voice, hears=True)
