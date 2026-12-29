"""ReAct-style trace: one line per Thought/Act/Obs, to the console and data/trace.log.

    [1215-1432-a1b2] Turn 2 | Thought: ... | Act: generate_image({"scene": 1, ...}) | Obs: scene 1 v1 saved
"""

from __future__ import annotations

import json
import sys
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, TextIO


def _one_line(text: str, limit: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 3] + "..."


class Tracer:
    """Writes trace lines to stdout and (optionally) a log file. Thread-safe."""

    def __init__(self, path: Path | None = None, stream: TextIO | None = None) -> None:
        self.stream = stream or sys.stdout
        self._lock = threading.Lock()
        self._fh: TextIO | None = None
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            self._fh = path.open("a", encoding="utf-8")

    def info(self, line: str) -> None:
        with self._lock:
            try:
                print(line, file=self.stream, flush=True)
            except UnicodeEncodeError:  # Windows consoles with a legacy code page
                enc = getattr(self.stream, "encoding", None) or "ascii"
                print(line.encode(enc, "replace").decode(enc), file=self.stream, flush=True)
            if self._fh:
                self._fh.write(f"{datetime.now().isoformat(timespec='seconds')} {line}\n")
                self._fh.flush()

    def turn(self, job_id: str, turn: int, thought: str, actions: list[tuple[str, dict[str, Any], str]]) -> None:
        """One line per tool call; the first carries the Thought."""
        shown = _one_line(thought, 240) or "(none)"
        for i, (name, args, obs) in enumerate(actions):
            arg_text = _one_line(json.dumps(args, ensure_ascii=False), 200)
            self.info(
                f"[{job_id}] Turn {turn} | Thought: {shown if i == 0 else chr(34)} "
                f"| Act: {name}({arg_text}) | Obs: {_one_line(obs, 200)}"
            )

    def final(self, job_id: str, turn: int, text: str) -> None:
        self.info(f"[{job_id}] Turn {turn} | Final: {_one_line(text, 300)}")

    def close(self) -> None:
        if self._fh:
            self._fh.close()
            self._fh = None
