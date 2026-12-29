"""Builds the configured providers. Swapping a service is one line in `.env`."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from ..config import Settings
from . import higgsfield
from .base import ImageProvider, ProviderError, SpeechToText, VoiceProvider
from .offline import NoImages, NoVoice

# The user decided: no placeholder pictures and no robotic voice in real videos. They exist only for `demo` and tests.
DEMO_ONLY = "{} is only for the demo command. Real videos need IMAGE_PROVIDER and VOICE_PROVIDER=higgsfield."


@lru_cache(maxsize=1)
def _higgsfield(program: Path) -> higgsfield.HiggsfieldCli | None:
    return higgsfield.connect(program)  # one shared connection for pictures and voice


def build_images(settings: Settings) -> ImageProvider:
    if settings.image_provider == "cloudflare":
        from .image_cloudflare import CloudflareImages

        return CloudflareImages(os.getenv("CLOUDFLARE_ACCOUNT_ID", "").strip(), os.getenv("CLOUDFLARE_API_TOKEN", "").strip())
    if settings.image_provider == "mock":
        raise ProviderError(DEMO_ONLY.format("The placeholder painter"))
    if settings.image_provider == "higgsfield":
        cli = _higgsfield(settings.higgsfield_cli)
        return higgsfield.HiggsfieldImages(cli, settings.higgsfield_image_model) if cli else NoImages()
    raise ProviderError(f"Unknown IMAGE_PROVIDER {settings.image_provider!r}. Use higgsfield or cloudflare.")


def build_voice(settings: Settings) -> VoiceProvider:
    if settings.voice_provider == "piper":
        raise ProviderError(DEMO_ONLY.format("The Piper voice"))
    if settings.voice_provider == "higgsfield":
        cli = _higgsfield(settings.higgsfield_cli)
        return higgsfield.HiggsfieldVoice(cli, settings.higgsfield_voice_model) if cli else NoVoice()
    raise ProviderError(f"Unknown VOICE_PROVIDER {settings.voice_provider!r}. Use higgsfield.")


def build_stt(settings: Settings) -> SpeechToText | None:
    if settings.stt_provider == "groq":
        from .stt_groq import GroqWhisper

        key = os.getenv("GROQ_API_KEY", "").strip()
        return GroqWhisper(key) if key else None  # without it the bot still understands text
    if settings.stt_provider == "none":
        return None
    raise ProviderError(f"Unknown STT_PROVIDER {settings.stt_provider!r}. Use groq or none.")
