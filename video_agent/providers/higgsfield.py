"""Higgsfield through its official command line program: pictures and emotional narration.

The program signs in once in the browser (`hf auth login`) and uses the user's own credits, so the
order of steps here matters more than anywhere else:

  * `generate cost` gives the price without creating a job. No price, no purchase.
  * `generate create` is sent once and never repeated. Its job id is saved before waiting.
  * If the answer to `create` gets lost, the account's job list tells whether the job exists.
  * Waiting and downloading are free, so those are repeated, also after a restart (`resume`).
"""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

import requests

from .base import ImageProvider, Picture, ProviderError, Speech, Voice, VoiceProvider

# Picture models that follow a reference picture. Video models are not listed on purpose.
# nano_banana_pro (2 credits at its default 2K) is the user's choice for real videos (2026-12-21).
IMAGE_MODELS = ("seedream_5_0_flash", "nano_banana", "nano_banana_2_lite", "nano_banana_pro")
VOICE_MODELS = ("elevenlabs_v4", "elevenlabs_v4_turbo")
STABILITY = 0.42  # lower = more emotional, higher = more even; 0.42 and 0.75 are the user's own settings
SIMILARITY = 0.75

_NAMES = {  # preset voices; Higgsfield lists no gender or age, so only Ainsley's is certain
    "731b4ffe-e95e-59f4-8c00-81608936091f": "Ainsley, female, young, warm (the voice the user uses most)",
    "3c2b83c0-2e0a-5ae8-998a-a5fe71b7eccd": "Helena, female name",
    "ca83ca7f-c186-493d-bd69-0d765fa861b2": "Elena, female name",
    "d081b915-6623-4a44-bacf-80d0f1c90a03": "Nora, female name",
    "032386ec-491b-5bdc-81ac-49e9a6a2c89d": "Daisy, female name",
    "caeba733-3c17-43db-863e-69c7025512cd": "Naomi, female name",
    "30fc8796-ceb6-4a66-b3a7-4a145ef7f346": "Arthur, male name",
    "3c9d6053-6334-592c-8997-4e325286af3f": "Holden, male name",
    "dc382508-c8bd-443c-8cb2-46e57b8d2e6f": "Sterling, male name",
    "6f98d3dd-324f-4845-8c28-c1d1647a06cd": "Marcus, male name",
    "b847bc29-f184-583a-8ad9-d1f1e16d1a60": "Dylan, male name",
    "e6f9b893-51b1-51d3-afe9-9e0482cb7ac1": "Benji, male name",
}
VOICES = {label.split(",")[0].lower(): (voice_id, label) for voice_id, label in _NAMES.items()}

LOGIN_NEEDED = ("not authenticated", "session expired", "no workspace selected")
FAILED = {"failed", "error", "canceled", "cancelled", "nsfw", "rejected", "ip_detected"}
PRICE_TTL = 600.0
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0


class CliError(ProviderError):
    """The program ran and reported a problem, or could not be run."""


class LoginError(CliError):
    """The user has to sign in again."""


@dataclass
class HiggsfieldCli:
    """Runs one command at a time, so parallel pictures cannot disturb each other's login refresh."""

    program: Path
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic
    http: Any = field(default_factory=requests.Session)
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _prices: dict[tuple[str, ...], tuple[float, float]] = field(default_factory=dict)

    def _execute(self, args: Sequence[str], timeout: float) -> tuple[int, str, str]:
        done = subprocess.run(
            [str(self.program), *args, "--json", "--no-color"], capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=timeout, creationflags=_NO_WINDOW, stdin=subprocess.DEVNULL,
        )
        return done.returncode, done.stdout, done.stderr

    def run(self, *args: str, timeout: float = 60) -> Any:
        try:
            with self._lock:
                code, out, err = self._execute(args, timeout)
        except subprocess.TimeoutExpired:
            raise CliError("Higgsfield did not answer in time.", retryable=True) from None
        except OSError as exc:
            raise CliError(f"The Higgsfield program could not be started ({type(exc).__name__}).") from None
        if code != 0:
            message = " ".join((err.strip() or out.strip()).split())[:300] or f"exit code {code}"
            if any(hint in message.lower() for hint in LOGIN_NEEDED):
                raise LoginError("The Higgsfield login has ended. The user must sign in again on the computer.")
            raise CliError(f"Higgsfield: {message}")
        try:
            return json.loads(out)
        except ValueError:
            raise CliError("Higgsfield sent an unreadable answer.") from None

    # -- free of charge ---------------------------------------------------------------

    def balance(self) -> float:
        return float(self.run("account", "status")["credits"])

    def price(self, model: str, params: Sequence[str]) -> float | None:
        """Credits for this job, or None if that cannot be found out (the caller then blocks it)."""
        key = (model, *params)
        known = self._prices.get(key)
        if known and self.clock() - known[0] < PRICE_TTL:
            return known[1]
        try:
            credits = float(self.run("generate", "cost", model, *params)["credits"])
        except (ProviderError, KeyError, TypeError, ValueError):
            return None
        self._prices[key] = (self.clock(), credits)
        return credits

    def fetch(self, job_id: str, timeout: float = 420) -> bytes:
        """Wait for a paid job and download its result. Safe to repeat."""
        deadline = self.clock() + timeout
        while True:
            try:
                job = self.run("generate", "get", job_id)
            except LoginError as exc:
                raise ProviderError(str(exc), maybe_charged=True) from None
            except CliError:
                job = {}  # a hiccup while waiting says nothing about the job
            status = str(job.get("status", "")).lower()
            if status == "completed" and job.get("result_url"):
                return self._download(job["result_url"])
            if status in FAILED:
                raise ProviderError(f"Higgsfield could not make this ({status}).", maybe_charged=True, finished=True)
            if self.clock() > deadline:
                raise ProviderError("Higgsfield is still working on this after several minutes.", maybe_charged=True)
            self.sleep(3)

    def _download(self, url: str) -> bytes:
        for attempt in range(4):
            try:
                response = self.http.get(url, timeout=120)
                if response.status_code == 200 and response.content:
                    return response.content
            except requests.RequestException:
                pass
            self.sleep(2.0**attempt)
        raise ProviderError("The result is ready at Higgsfield, but it could not be downloaded.", maybe_charged=True)

    # -- costs credits ------------------------------------------------------------------

    def submit(self, model: str, params: Sequence[str], mine: Callable[[dict[str, Any]], bool]) -> str:
        """Create one job and return its id. `mine` recognises the job if the answer gets lost."""
        started = datetime.now(timezone.utc) - timedelta(seconds=90)  # room for different clocks
        before = self._recent(model, mine, started)
        if before is None:  # without this list a lost answer could not be cleared up later
            raise ProviderError("Higgsfield cannot be reached right now.", retryable=True)
        try:
            job_id = find_job_id(self.run("generate", "create", model, *params, timeout=180))
        except LoginError:
            raise
        except CliError as exc:
            problem = str(exc)
        else:
            if job_id:
                return job_id
            problem = "Higgsfield gave no job id."
        for wait in (2, 6):
            self.sleep(wait)
            now = self._recent(model, mine, started)
            if now is None:
                break
            new = [job_id for job_id in now if job_id not in before]
            if new:
                return new[0]
        else:
            raise ProviderError(problem)  # looked twice, the job does not exist: nothing was bought
        raise ProviderError(problem, maybe_charged=True)

    def _recent(self, model: str, mine: Callable[[dict[str, Any]], bool], since: datetime) -> list[str] | None:
        try:
            listed = self.run("generate", "list", "--size", "20")
        except ProviderError:
            return None
        jobs = listed.get("items", []) if isinstance(listed, dict) else listed
        return [
            j["id"] for j in jobs
            if j.get("job_type") == model and _when(j.get("created_at")) >= since and mine(j.get("params") or {})
        ]


def _when(value: Any) -> datetime:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return datetime.min.replace(tzinfo=timezone.utc)


def find_job_id(answer: Any) -> str | None:
    """`create` answers with ids or job objects, alone or in a list."""
    if isinstance(answer, str):
        return answer if len(answer) == 36 and answer.count("-") == 4 else None
    if isinstance(answer, list):
        return next((found for item in answer if (found := find_job_id(item))), None)
    if isinstance(answer, dict):
        for key in ("id", "job_id", "job_ids", "ids", "jobs", "items"):
            if found := find_job_id(answer.get(key)):
                return found
    return None


def connect(program: Path) -> HiggsfieldCli | None:
    """The program if it is installed and signed in, otherwise None. A network problem is not a missing login."""
    if not program.exists():
        return None
    cli = HiggsfieldCli(program)
    try:
        cli.balance()
    except LoginError:
        return None
    except ProviderError:
        pass
    return cli


class HiggsfieldImages(ImageProvider):
    is_paid = True
    supports_reference = True
    can_resume = True

    def __init__(self, cli: HiggsfieldCli, model: str = IMAGE_MODELS[0]) -> None:
        if model not in IMAGE_MODELS:
            raise ProviderError(f"HIGGSFIELD_IMAGE_MODEL must be one of {', '.join(IMAGE_MODELS)}.")
        self.cli, self.model = cli, model
        self.name = f"Higgsfield {model}"

    def quote(self, aspect: str) -> float | None:
        return self.cli.price(self.model, ["--prompt", "a lighthouse in a storm", "--aspect_ratio", aspect])

    def generate(
        self, prompt: str, aspect: str, reference: Path | None,
        on_submitted: Callable[[str], None] = lambda external_id: None, resume: str | None = None,
    ) -> Picture:
        job_id = resume
        if job_id is None:
            params = ["--prompt", prompt, "--aspect_ratio", aspect]
            if reference is not None:
                params += ["--image", str(reference)]
            job_id = self.cli.submit(self.model, params, lambda p: p.get("prompt") == prompt)
            on_submitted(job_id)
        return Picture(self.cli.fetch(job_id))


class HiggsfieldVoice(VoiceProvider):
    """Eleven v4. It acts out `[warmly, slowly]` style tags and has no speed setting."""

    is_paid = True
    native_speed = False
    can_resume = True

    def __init__(self, cli: HiggsfieldCli, model: str = VOICE_MODELS[0]) -> None:
        if model not in VOICE_MODELS:
            raise ProviderError(f"HIGGSFIELD_VOICE_MODEL must be one of {', '.join(VOICE_MODELS)}.")
        self.cli, self.model = cli, model
        self.name = f"Higgsfield {model}"

    speaks_dialogue = True

    def voices(self) -> list[Voice]:
        return [Voice(key, "*", label) for key, (_, label) in VOICES.items()]

    def quote(
        self, segments: Sequence[tuple[int, str]], voice: str, deliveries: Sequence[str] = (),
        script: Sequence[tuple[int, str, str]] = (), cast: Mapping[str, str] | None = None,
    ) -> float | None:
        return self.cli.price(self.model, self._params(dialogue(segments, deliveries, voice, script, cast)))

    def _params(self, lines: list[dict[str, str]]) -> list[str]:
        return [
            "--dialogue", json.dumps(lines, ensure_ascii=False),
            "--stability", str(STABILITY), "--similarity_boost", str(SIMILARITY),
        ]

    def synthesize(
        self, segments: Sequence[tuple[int, str]], voice: str, speed: float, target: Path,
        on_submitted: Callable[[str], None] = lambda external_id: None, deliveries: Sequence[str] = (),
        resume: str | None = None, script: Sequence[tuple[int, str, str]] = (), cast: Mapping[str, str] | None = None,
    ) -> Speech:
        lines = dialogue(segments, deliveries, voice, script, cast)
        texts = [line["text"] for line in lines]
        job_id = resume
        if job_id is None:
            job_id = self.cli.submit(
                self.model, self._params(lines),
                lambda p: [line.get("text") for line in p.get("dialogue") or []] == texts,
            )
            on_submitted(job_id)
        audio = target.with_suffix(".mp3")
        audio.write_bytes(self.cli.fetch(job_id))
        return Speech(audio)


def _tag(delivery: str) -> str:
    return " ".join(delivery.replace("[", " ").replace("]", " ").split()).rstrip(".").lower()


def tagged_text(segments: Sequence[tuple[int, str]], deliveries: Sequence[str]) -> str:
    """One line per scene, with its emotion in front. A tag is repeated only when the emotion changes."""
    lines, last = [], None
    for (_, text), delivery in zip(segments, deliveries or [""] * len(segments), strict=True):
        tag = _tag(delivery)
        lines.append(f"[{tag}] {text}" if tag and tag != last else text)
        last = tag
    return "\n".join(lines)


def dialogue(
    segments: Sequence[tuple[int, str]], deliveries: Sequence[str], voice: str,
    script: Sequence[tuple[int, str, str]] = (), cast: Mapping[str, str] | None = None,
) -> list[dict[str, str]]:
    """The `dialogue` list Eleven v4 receives: one entry per change of speaker, each with its own voice.

    Without a script everything is one narrator entry, exactly as before. With one, the scene's
    `delivery` goes in front of its first line unless that line opens with its own tag, and the
    voice tags written inside the lines are kept, because they are the acting directions.
    """
    if not script:
        return [{"text": tagged_text(segments, deliveries), "voice_type": "preset", "voice_id": VOICES[voice][0]}]
    emotion = {scene: _tag(d) for (scene, _), d in zip(segments, deliveries or [""] * len(segments), strict=True)}
    cast = cast or {}
    entries: list[tuple[str, list[str]]] = []
    last_tag: dict[str, str] = {}
    previous_scene = None
    for scene, speaker, words in script:
        key = voice if speaker == "narrator" else cast.get(speaker)
        if key not in VOICES:
            raise ProviderError(f"No voice is cast for {speaker!r}.")
        tag = emotion.get(scene, "") if scene != previous_scene and not words.startswith("[") else ""
        if tag and last_tag.get(speaker) != tag:
            words = f"[{tag}] {words}"
            last_tag[speaker] = tag
        previous_scene = scene
        if entries and entries[-1][0] == speaker:
            entries[-1][1].append(words)
        else:
            entries.append((speaker, [words]))
    return [
        {
            "text": "\n".join(lines), "voice_type": "preset",
            "voice_id": VOICES[voice if speaker == "narrator" else cast[speaker]][0],
        }
        for speaker, lines in entries
    ]
