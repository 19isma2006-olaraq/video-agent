"""Runtime settings, read from the environment (and `.env` via python-dotenv)."""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
VALID_EFFORTS = ("low", "medium", "high", "xhigh", "max")

# Both providers are reached through the official anthropic SDK; DeepSeek offers an
# Anthropic-compatible endpoint, so only the base URL, the key and some fields differ.
PROVIDERS = {
    "claude": {
        "base_url": None,
        "key_env": "ANTHROPIC_API_KEY",
        "model_env": "ANTHROPIC_MODEL",
        "default_model": "claude-opus-5-5",
        "usd_per_run": 0.60,
    },
    "deepseek": {
        "base_url": "https://api.deepseek.com/anthropic",
        "key_env": "DEEPSEEK_API_KEY",
        "model_env": "DEEPSEEK_MODEL",
        "default_model": "deepseek-flash",
        "usd_per_run": 0.05,
    },
}


@dataclass(frozen=True)
class Price:
    """USD per 1M tokens. `peak_factor` multiplies everything during DeepSeek's peak hours."""

    input: float
    cache_read: float
    output: float
    peak_factor: float = 1.0


PRICES = {
    "deepseek-flash": Price(0.15, 0.003, 0.60, peak_factor=2.0),
    "deepseek-v4-pro": Price(0.66, 0.022, 1.98, peak_factor=2.0),
    "claude-sonnet-5-5": Price(2.0, 0.10, 10.0),
    "claude-opus-5-5": Price(4.0, 0.20, 20.0),
}
FALLBACK_PRICE = Price(4.0, 4.0, 20.0)  # unknown model: assume expensive, never cheap


@dataclass(frozen=True)
class SoundRules:
    """Every number that decides how pauses, background and loudness sound. One place, in seconds and dB.

    The pause step runs on every recording before editing, whatever the agent asks for.
    """

    noise_db: float = -38.0  # quieter than this counts as a pause
    untouched_below: float = 0.25  # shorter pauses are left as they are
    in_sentence: float = 0.15
    between_sentences: float = 0.18
    scene_change: float = 0.22
    dramatic: float = 0.35
    start: float = 0.10  # before the first word
    end: float = 0.40  # after the last word, the end of the video
    fade: float = 0.008  # at every cut
    max_dramatic_pauses: int = 3
    # checks after editing
    max_speech_gap: float = 0.40  # in the narration, before background and music
    floor_db: float = -60.0  # the final mix never goes quieter than this
    floor_min: float = 0.10  # ... for longer than this
    max_frozen: float = 0.5
    max_black: float = 0.5
    min_speech_kept: float = 0.995  # share of the voice's audible sound left after the pause step (no cut words)
    max_length_error: float = 0.10  # finished length against the plan's estimate
    # background
    room_below_speech: float = 27.0  # quiet room tone under everything, 25 to 30 dB under the voice
    music_below_speech: dict = field(default_factory=lambda: {"low": 22.0, "medium": 18.0})
    music_fade_out: float = 1.5
    loudness: float = -14.0  # LUFS
    true_peak: float = -1.5  # dBTP target; the check allows up to -1.0
    # pictures
    max_shot: float = 5.0  # a picture held longer moves to a closer framing at a new sentence
    min_shot: float = 1.6  # neither part of such a split may be shorter


SOUND = SoundRules()


def is_peak(now: datetime | None = None) -> bool:
    """DeepSeek peak hours: 01-04 and 06-10 UTC, Monday-Friday (holidays counted as peak)."""
    now = now or datetime.now(timezone.utc)
    return now.weekday() < 5 and (1 <= now.hour < 4 or 6 <= now.hour < 10)


def _env(name: str, default: str = "") -> str:
    value = os.getenv(name)
    return value.strip() if value and value.strip() else default


def _env_int(name: str, default: int) -> int:
    value = int(_env(name, str(default)))
    if value < 1:
        raise ValueError(f"{name} must be >= 1, got {value}")
    return value


def _env_float(name: str, default: float) -> float:
    value = float(_env(name, str(default)))
    if not value >= 0:
        raise ValueError(f"{name} must be >= 0, got {value}")
    return value


def find_binary(name: str) -> str:
    """Locate ffmpeg/ffprobe: explicit env var, PATH, then winget's package folder."""
    explicit = _env(f"{name.upper()}_PATH")
    if explicit:
        return explicit
    on_path = shutil.which(name)
    if on_path:
        return on_path
    local = os.getenv("LOCALAPPDATA")
    if local:
        packages = Path(local) / "Microsoft" / "WinGet" / "Packages"
        for hit in sorted(packages.glob(f"Gyan.FFmpeg*/**/{name}.exe"), reverse=True):
            return str(hit)
    return name  # let the first call fail with a clear "not found" error


@dataclass(frozen=True)
class Settings:
    """All tunables in one place."""

    provider: str = "deepseek"
    model: str = "deepseek-flash"
    effort: str = "medium"
    max_tokens: int = 16000
    enable_fallback: bool = True
    vision: bool = True

    image_provider: str = "higgsfield"
    voice_provider: str = "higgsfield"
    stt_provider: str = "none"
    higgsfield_cli: Path = PROJECT_ROOT / "vendor/higgsfield/node_modules/@higgsfield/cli/vendor/hf.exe"
    higgsfield_image_model: str = "seedream_5_0_flash"
    higgsfield_voice_model: str = "elevenlabs_v4"

    # Stopping conditions of one agent run. Whichever comes first ends the run loudly.
    max_turns: int = 40
    max_images_per_run: int = 20
    max_usd_per_run: float = 0.05
    max_run_seconds: int = 1500

    # Lifetime Higgsfield credit cap. budget.py clamps it to the hard test-phase cap.
    credit_cap: float = 250.0
    video_credit_cap: float = 40.0
    ui_language: str = "az"  # program messages: az or en (texts.py)
    mission_port: int = 8765  # Mission Control page on 127.0.0.1; 0 = off

    data_dir: Path = field(default_factory=lambda: PROJECT_ROOT / "data")
    skills_dir: Path = field(default_factory=lambda: PROJECT_ROOT / ".claude" / "skills")
    models_dir: Path = field(default_factory=lambda: PROJECT_ROOT / "models")
    assets_dir: Path = field(default_factory=lambda: PROJECT_ROOT / "assets")
    ffmpeg: str = "ffmpeg"
    ffprobe: str = "ffprobe"

    api_max_attempts: int = 5
    api_base_delay: float = 1.0
    api_max_delay: float = 30.0

    @property
    def base_url(self) -> str | None:
        return PROVIDERS[self.provider]["base_url"]

    @property
    def api_key_env(self) -> str:
        return PROVIDERS[self.provider]["key_env"]

    @property
    def is_claude(self) -> bool:
        return self.provider == "claude"

    @property
    def jobs_dir(self) -> Path:
        return self.data_dir / "jobs"

    @property
    def ledger_file(self) -> Path:
        return self.data_dir / "ledger.db"

    @property
    def trace_file(self) -> Path:
        return self.data_dir / "trace.log"

    @property
    def caption_font(self) -> Path:
        return self.assets_dir / "fonts" / "Montserrat-ExtraBold.ttf"

    @property
    def music_dir(self) -> Path:
        return self.assets_dir / "music"

    def llm_cost(self, usage: "object", now: datetime | None = None) -> float:
        """USD for one response, from its usage block."""
        price = PRICES.get(self.model, FALLBACK_PRICE)
        factor = price.peak_factor if is_peak(now) else 1.0

        def count(name: str) -> int:
            return int(getattr(usage, name, 0) or 0)

        fresh = count("input_tokens") + 1.25 * count("cache_creation_input_tokens")
        return factor * (
            fresh * price.input
            + count("cache_read_input_tokens") * price.cache_read
            + count("output_tokens") * price.output
        ) / 1_000_000


def load_settings() -> Settings:
    """Load `.env` (if present) and build Settings from environment variables."""
    load_dotenv(PROJECT_ROOT / ".env")
    provider = _env("PROVIDER", "deepseek").lower()
    if provider not in PROVIDERS:
        raise ValueError(f"PROVIDER must be one of {tuple(PROVIDERS)}, got {provider!r}")
    effort = _env("EFFORT", "medium").lower()
    if effort not in VALID_EFFORTS:
        raise ValueError(f"EFFORT must be one of {VALID_EFFORTS}, got {effort!r}")
    spec = PROVIDERS[provider]
    data_dir = Path(_env("DATA_DIR", str(PROJECT_ROOT / "data"))).resolve()
    return Settings(
        provider=provider,
        model=_env(spec["model_env"], spec["default_model"]),
        effort=effort,
        enable_fallback=_env("ENABLE_FALLBACK", "true").lower() in ("1", "true", "yes", "on"),
        vision=_env("VISION", "true").lower() in ("1", "true", "yes", "on"),
        image_provider=_env("IMAGE_PROVIDER", "higgsfield").lower(),
        voice_provider=_env("VOICE_PROVIDER", "higgsfield").lower(),
        stt_provider=_env("STT_PROVIDER", "groq").lower(),
        higgsfield_cli=Path(_env("HIGGSFIELD_CLI", str(Settings.higgsfield_cli))),
        higgsfield_image_model=_env("HIGGSFIELD_IMAGE_MODEL", "seedream_5_0_flash"),
        higgsfield_voice_model=_env("HIGGSFIELD_VOICE_MODEL", "elevenlabs_v4"),
        max_turns=_env_int("MAX_TURNS", 40),
        max_images_per_run=_env_int("MAX_IMAGES_PER_RUN", 20),
        max_usd_per_run=_env_float("MAX_USD_PER_RUN", spec["usd_per_run"]),
        max_run_seconds=_env_int("MAX_RUN_SECONDS", 1500),
        credit_cap=_env_float("HIGGSFIELD_CREDIT_CAP", 250.0),
        video_credit_cap=_env_float("VIDEO_CREDIT_CAP", 40.0),
        ui_language=_env("UI_LANGUAGE", "az").lower(),
        mission_port=int(_env("MISSION_PORT", "8765")),
        data_dir=data_dir,
        ffmpeg=find_binary("ffmpeg"),
        ffprobe=find_binary("ffprobe"),
    )
