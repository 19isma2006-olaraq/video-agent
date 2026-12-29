"""One job = one video project. Everything about it lives on disk, not in the chat context.

    data/jobs/<job_id>/
        job.json        plan, images, voiceover, renders, counters, status
        messages.json   append-only conversation; images are stored as file references
        images/ audio/ renders/ checks/

A crash or restart loses at most the turn in progress.
"""

from __future__ import annotations

import base64
import json
import os
import re
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

RUNNING = "running"
WAITING_APPROVAL = "waiting_approval"
WAITING_USER = "waiting_user"
DONE = "done"
STOPPED = "stopped"
ARCHIVED = "archived"

ASPECTS = {"9:16": (1080, 1920), "16:9": (1920, 1080), "1:1": (1080, 1080)}
FILE_REF = "file_ref"


def _write_json(path: Path, value: Any) -> None:
    """Atomic save. On Windows a file that another program is reading at that moment (the Mission Control
    page polls every second) cannot be replaced, so a refused replace is retried for up to about 3 seconds."""
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=1), encoding="utf-8")
    for attempt in range(30):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == 29:
                raise
            time.sleep(0.1)


def normalise(text: str) -> str:
    return " ".join(text.split())


NARRATOR = "narrator"
SPEAKER_LINE = re.compile(r"^@(\w{1,30}):\s*(.*)$")
VOICE_TAG = re.compile(r"\[[^\[\]\n]{1,40}\]")


def narration_lines(text: str) -> list[tuple[str, str]]:
    """(speaker, words with voice tags) for every line of a narration.

    A line written as `@kerem: [excited] Aaa!` is spoken by the character voice cast as kerem;
    every other line belongs to the narrator. Square-bracket tags are acting directions for the voice.
    """
    lines = []
    for raw in text.splitlines():
        match = SPEAKER_LINE.match(raw.strip())
        speaker, words = (match.group(1).lower(), match.group(2)) if match else (NARRATOR, raw)
        if normalise(words):
            lines.append((speaker, normalise(words)))
    return lines


def spoken(text: str) -> str:
    """What is actually heard: no speaker marks and no voice tags. Captions and timing use this."""
    return normalise(" ".join(VOICE_TAG.sub(" ", words) for _, words in narration_lines(text)))


_EVENTS_LOCK = threading.Lock()


class Job:
    """State of one video project with atomic saves."""

    def __init__(self, folder: Path, state: dict[str, Any], messages: list[dict[str, Any]]) -> None:
        self.dir = folder
        self.state = state
        self.messages = messages
        self.lock = threading.RLock()

    # -- lifecycle --------------------------------------------------------------

    @classmethod
    def create(cls, jobs_dir: Path, chat_id: int) -> "Job":
        job_id = datetime.now().strftime("%m%d-%H%M") + "-" + uuid.uuid4().hex[:4]
        folder = jobs_dir / job_id
        for sub in ("images", "audio", "renders", "checks"):
            (folder / sub).mkdir(parents=True, exist_ok=True)
        state = {
            "id": job_id,
            "chat_id": chat_id,
            "created": datetime.now().isoformat(timespec="seconds"),
            "status": RUNNING,
            "plan": None,
            "images": {},
            "voiceover": None,
            "renders": [],
            "counters": {"turns": 0, "images": 0, "llm_usd": 0.0},
        }
        job = cls(folder, state, [])
        job.save()
        return job

    @classmethod
    def load(cls, folder: Path) -> "Job":
        state = json.loads((folder / "job.json").read_text(encoding="utf-8"))
        path = folder / "messages.json"
        messages = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
        return cls(folder, state, messages)

    def save(self) -> None:
        with self.lock:
            _write_json(self.dir / "job.json", self.state)
            _write_json(self.dir / "messages.json", self.messages)

    def event(self, kind: str, **data: Any) -> None:
        """One line in events.jsonl, the record the Mission Control page draws. It never stops the work."""
        line = json.dumps({"t": round(time.time(), 3), "kind": kind, **data}, ensure_ascii=False, default=str)
        try:
            with _EVENTS_LOCK, (self.dir / "events.jsonl").open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except OSError:
            pass

    # -- shortcuts ----------------------------------------------------------------

    @property
    def id(self) -> str:
        return self.state["id"]

    @property
    def chat_id(self) -> int:
        return self.state["chat_id"]

    @property
    def status(self) -> str:
        return self.state["status"]

    def set_status(self, status: str) -> None:
        with self.lock:
            self.state["status"] = status
            self.save()

    @property
    def plan(self) -> dict[str, Any] | None:
        return self.state["plan"]

    @property
    def size(self) -> tuple[int, int]:
        return ASPECTS[self.plan["aspect"]] if self.plan else ASPECTS["9:16"]

    def path(self, relative: str) -> Path:
        return self.dir / relative

    def _spoken_scenes(self) -> list[dict[str, Any]]:
        return [s for s in (self.plan["scenes"] if self.plan else []) if spoken(s["narration"])]

    def segments(self) -> list[tuple[int, str]]:
        """(scene number, the words heard) for every scene that is spoken."""
        return [(s["scene"], spoken(s["narration"])) for s in self._spoken_scenes()]

    def deliveries(self) -> list[str]:
        """The emotion of every spoken scene, in the order of segments()."""
        return [normalise(s["delivery"]) for s in self._spoken_scenes()]

    def voice_lines(self) -> list[tuple[int, str, str]]:
        """(scene, speaker, words with voice tags) in speaking order: what the voice service receives."""
        return [(s["scene"], who, words) for s in self._spoken_scenes() for who, words in narration_lines(s["narration"])]

    def speakers(self) -> list[str]:
        """Characters with their own voice, in order of appearance. The narrator is not listed."""
        return list(dict.fromkeys(who for _, who, _ in self.voice_lines() if who != NARRATOR))

    def script(self) -> str:
        """The narration as the user should read it: one line per voice, character lines named."""
        return "\n".join(
            words if who == NARRATOR else f"{who.capitalize()}: {words}" for _, who, words in self.voice_lines()
        )

    def voiceover_is_current(self) -> bool:
        voice = self.state["voiceover"]
        return (
            bool(voice)
            and voice["segments"] == [list(s) for s in self.segments()]
            and voice["deliveries"] == self.deliveries()
            and voice.get("lines", [list(x) for x in self.voice_lines()]) == [list(x) for x in self.voice_lines()]
        )

    def latest_render(self) -> dict[str, Any] | None:
        return self.state["renders"][-1] if self.state["renders"] else None

    # -- conversation -----------------------------------------------------------------

    def add_user_blocks(self, blocks: list[dict[str, Any]]) -> None:
        """Append to the open user turn, or start one. Never edits anything already sent."""
        with self.lock:
            if self.messages and self.messages[-1]["role"] == "user":
                self.messages[-1]["content"].extend(blocks)
            else:
                self.messages.append({"role": "user", "content": list(blocks)})
            self.save()

    def add_user_text(self, text: str) -> None:
        self.add_user_blocks([{"type": "text", "text": text}])

    def add_assistant(self, blocks: list[dict[str, Any]]) -> None:
        with self.lock:
            self.messages.append({"role": "assistant", "content": blocks})
            self.save()

    def api_messages(self) -> list[dict[str, Any]]:
        """Messages as the API expects them: file references become base64 images."""

        def expand(block: dict[str, Any]) -> dict[str, Any]:
            source = block.get("source") if block.get("type") == "image" else None
            if not source or source.get("type") != FILE_REF:
                return block
            data = base64.standard_b64encode(self.path(source["path"]).read_bytes()).decode()
            return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": data}}

        return [{"role": m["role"], "content": [expand(b) for b in m["content"]]} for m in self.messages]


def image_ref(relative: str) -> dict[str, Any]:
    return {"type": "image", "source": {"type": FILE_REF, "path": relative}}


class JobStore:
    """Finds and creates jobs. The newest non-archived job of a chat is its current one."""

    def __init__(self, jobs_dir: Path) -> None:
        self.jobs_dir = jobs_dir
        jobs_dir.mkdir(parents=True, exist_ok=True)

    def all(self) -> list[Job]:
        folders = [p.parent for p in self.jobs_dir.glob("*/job.json")]
        jobs = [Job.load(f) for f in folders]
        return sorted(jobs, key=lambda j: (j.state["created"], j.id))

    def current(self, chat_id: int) -> Job | None:
        mine = [j for j in self.all() if j.chat_id == chat_id and j.status != ARCHIVED]
        return mine[-1] if mine else None

    def create(self, chat_id: int) -> Job:
        return Job.create(self.jobs_dir, chat_id)

    def get(self, job_id: str) -> Job | None:
        if not re.fullmatch(r"[0-9a-f-]{6,40}", job_id):
            return None
        folder = self.jobs_dir / job_id
        return Job.load(folder) if (folder / "job.json").exists() else None
