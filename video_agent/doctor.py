"""`doctor`: checks the installation; with --online also every key, with the smallest real request.

Never prints a key. The online check costs a fraction of a cent on the model and no credits.
"""

from __future__ import annotations

import io
import os
import tempfile
from dataclasses import replace
from pathlib import Path
from typing import Callable

from PIL import Image, ImageDraw

from . import providers
from .budget import Ledger
from .config import Settings
from .jobs import normalise
from .llm import LLMClient
from .media import FFmpeg
from .providers.voice_piper import PiperVoice
from .skills import SkillLibrary
from .telegram_bot import TelegramAPI
from .trace import Tracer

FILTERS = ("ass", "xfade", "loudnorm", "sidechaincompress", "blackdetect", "silencedetect", "vignette")


def offline_checks(settings: Settings) -> list[tuple[str, Callable[[], str]]]:
    def ffmpeg() -> str:
        ff = FFmpeg(settings.ffmpeg, settings.ffprobe)
        ff._run([settings.ffprobe, "-version"], None, 30)
        listed = {ln.split()[1] for ln in ff._run([settings.ffmpeg, "-hide_banner", "-filters"], None, 30).stdout.splitlines() if len(ln.split()) > 2}
        missing = [f for f in FILTERS if f not in listed]
        if missing:
            raise RuntimeError(f"filters missing: {missing}")
        return settings.ffmpeg

    def voices() -> str:
        found = [v.id for v in PiperVoice(settings.models_dir / "piper").voices()]
        if not found:
            raise RuntimeError("no Piper voices in models/piper")
        return ", ".join(found)

    def skills() -> str:
        found = SkillLibrary(settings.skills_dir).skills
        if not found:
            raise RuntimeError(f"no skills in {settings.skills_dir}")
        return f"{len(found)}: {', '.join(found)}"

    def font() -> str:
        if not settings.caption_font.exists():
            raise RuntimeError(f"{settings.caption_font} is missing")
        return settings.caption_font.name

    def budget() -> str:
        return f"{Ledger(settings.ledger_file, settings.credit_cap).totals().line()} credits used"

    def keys() -> str:
        needed = [settings.api_key_env, "TELEGRAM_BOT_TOKEN", "TELEGRAM_ALLOWED_CHAT_IDS"]
        if settings.stt_provider == "groq":
            needed.append("GROQ_API_KEY")
        if settings.image_provider == "cloudflare":
            needed += ["CLOUDFLARE_ACCOUNT_ID", "CLOUDFLARE_API_TOKEN"]
        missing = [k for k in needed if not (os.getenv(k) or "").strip()]
        if missing:
            raise RuntimeError(f"not set in .env: {', '.join(missing)}")
        return "all set"

    return [
        ("ffmpeg", ffmpeg), ("voices", voices), ("caption font", font), ("skills", skills),
        ("credit budget", budget), ("keys", keys),
    ]


def online_checks(settings: Settings) -> list[tuple[str, Callable[[], str]]]:
    def model() -> str:
        """Text, tool use and eyes: the three things the agent depends on."""
        picture = Image.new("RGB", (320, 320), "white")
        ImageDraw.Draw(picture).ellipse([60, 60, 260, 260], fill="red")
        buffer = io.BytesIO()
        picture.save(buffer, "JPEG")
        import base64

        reply = LLMClient(replace(settings, max_tokens=2000)).create(
            system="Answer by calling the tool.",
            tools=[{
                "name": "report", "description": "Report what the picture shows.", "strict": True,
                "input_schema": {
                    "type": "object", "properties": {"color": {"type": "string"}, "shape": {"type": "string"}},
                    "required": ["color", "shape"], "additionalProperties": False,
                },
            }],
            messages=[{"role": "user", "content": [
                {"type": "image", "source": {
                    "type": "base64", "media_type": "image/jpeg", "data": base64.b64encode(buffer.getvalue()).decode(),
                }},
                {"type": "text", "text": "Which colour and shape do you see? Use the report tool."},
            ]}],
        )
        calls = [b for b in reply.content if b.type == "tool_use"]
        if not calls:
            raise RuntimeError("the model did not call the tool")
        seen = normalise(str(calls[0].input)).lower()
        if "red" not in seen:
            raise RuntimeError(f"the model cannot see pictures (it said {seen}). Set VISION=false in .env.")
        return f"{settings.model} uses tools and sees pictures (${settings.llm_cost(reply.usage):.5f})"

    def speech() -> str:
        stt = providers.build_stt(settings)
        if stt is None:
            raise RuntimeError("STT_PROVIDER=none, so voice messages will not work")
        with tempfile.TemporaryDirectory() as folder:
            wav = Path(folder) / "probe.wav"
            PiperVoice(settings.models_dir / "piper").synthesize(
                [(1, "Merhaba, bana deniz feneri hakkında bir video hazırla.")], "tr_TR-dfki-medium", 1.0, wav
            )
            heard = stt.transcribe(wav)
        if not heard.text or not heard.words:
            raise RuntimeError("no text or no word times came back")
        return f"[{heard.language}] {heard.text} ({len(heard.words)} timed words)"

    def images() -> str:
        service = providers.build_images(settings)
        if service.is_paid:  # a check must never spend credits
            price = service.quote("9:16")
            if price is None:
                raise RuntimeError("the price of a picture is unknown, so pictures stay blocked")
            return f"{service.name}: {price:g} credits per picture (nothing generated)"
        picture = service.generate(
            "A small lighthouse on a cliff at golden hour, painterly animation background, no text", "9:16", None
        )
        with Image.open(io.BytesIO(picture.data)) as opened:
            return f"{settings.image_provider}: {opened.width}x{opened.height}"

    def voice() -> str:
        service = providers.build_voice(settings)
        if not service.available:
            raise RuntimeError("Higgsfield is not connected: run `hf auth login`, then start again")
        line = [(1, "Bu gece ışık hiç sönmedi.")]
        price = service.quote(line, service.voices()[0].id, ["warm, quiet"])
        if price is None:
            raise RuntimeError("the price of a recording is unknown, so the voice stays blocked")
        return f"{service.name}: {price:g} credits for a short line (nothing recorded)"

    def telegram() -> str:
        api = TelegramAPI(os.getenv("TELEGRAM_BOT_TOKEN", "").strip(), os.getenv("TELEGRAM_PROXY") or None)
        return "@" + api.call("getMe")["username"]

    return [("model", model), ("speech-to-text", speech), ("images", images), ("voice", voice), ("telegram", telegram)]


def run_doctor(settings: Settings, tracer: Tracer, online: bool) -> int:
    checks = offline_checks(settings) + (online_checks(settings) if online else [])
    failed = 0
    for name, check in checks:
        try:
            tracer.info(f"OK    {name}: {check()}")
        except Exception as exc:
            failed += 1
            tracer.info(f"FAIL  {name}: {str(exc)[:300]}")
    return 1 if failed else 0
