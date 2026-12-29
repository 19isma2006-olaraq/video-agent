"""Stand-ins for services that are not connected yet: the agent can talk and plan, but not produce."""

from __future__ import annotations

from typing import Any

from .base import ImageProvider, Picture, ProviderError, Speech, Voice, VoiceProvider

MESSAGE = "Higgsfield is not connected yet, so this cannot be made. Tell the user."


class NoImages(ImageProvider):
    name = "not connected"
    available = False

    def generate(self, *args: Any, **kwargs: Any) -> Picture:
        raise ProviderError(MESSAGE)


class NoVoice(VoiceProvider):
    name = "not connected"
    available = False

    def voices(self) -> list[Voice]:
        return []

    def synthesize(self, *args: Any, **kwargs: Any) -> Speech:
        raise ProviderError(MESSAGE)
