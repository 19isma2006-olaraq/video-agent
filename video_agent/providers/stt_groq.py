"""Groq-hosted Whisper: understands the user's voice messages and times the narration."""

from __future__ import annotations

from pathlib import Path

import requests

from ..timing import HeardWord
from .base import ProviderError, SpeechToText, Transcript
from .http import call

URL = "https://api.groq.com/openai/v1/audio/transcriptions"
MODEL = "whisper-large-v3"
MAX_BYTES = 25_000_000
LANGUAGES = {"turkish": "tr", "tr": "tr", "english": "en", "en": "en", "russian": "ru", "ru": "ru"}
FALLBACK_LANGUAGE = "tr"


class GroqWhisper(SpeechToText):
    name = "groq"

    def __init__(self, api_key: str, session: requests.Session | None = None) -> None:
        if not api_key:
            raise ProviderError("GROQ_API_KEY must be set in .env.")
        self.session = session or requests.Session()
        self.headers = {"Authorization": f"Bearer {api_key}"}

    def transcribe(self, audio: Path, language: str | None = None) -> Transcript:
        """Detect the language; anything outside TR/EN/RU is read again as Turkish.

        Short Turkish messages with an Azerbaijani accent are often detected as another language.
        """
        data = audio.read_bytes()
        if len(data) > MAX_BYTES:
            raise ProviderError("The recording is larger than 25 MB. Ask for a shorter one.")
        result = self._request(audio.name, data, language)
        detected = language or LANGUAGES.get(str(result.get("language", "")).lower())
        if detected is None:
            detected = FALLBACK_LANGUAGE
            result = self._request(audio.name, data, detected)
        words = [
            HeardWord(str(w["word"]).strip(), float(w["start"]), float(w["end"])) for w in result.get("words") or []
        ]
        return Transcript(str(result.get("text", "")).strip(), detected, words)

    def _request(self, name: str, data: bytes, language: str | None) -> dict:
        # Telegram names voice notes .oga; the API only accepts the .ogg spelling.
        filename = Path(name).with_suffix(".ogg").name if name.lower().endswith(".oga") else name
        fields = [
            ("model", MODEL), ("response_format", "verbose_json"), ("temperature", "0"),
            ("timestamp_granularities[]", "word"),
        ]
        if language:
            fields.append(("language", language))
        response = call(
            lambda: self.session.post(
                URL, headers=self.headers, data=fields, files={"file": (filename, data)}, timeout=120
            ),
            "Groq",
        )
        return response.json()
