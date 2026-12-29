"""Outbox for running without Telegram: messages go to the terminal, files stay on disk."""

from __future__ import annotations

from pathlib import Path
from typing import Sequence

from .trace import Tracer


class ConsoleOutbox:
    def __init__(self, tracer: Tracer) -> None:
        self.tracer = tracer
        self.last_approval: str | None = None
        self._last_progress = ""

    def text(self, chat_id: int, text: str) -> None:
        self.tracer.info(f"\n>>> {text}\n")

    def progress(self, chat_id: int, text: str) -> None:
        if text != self._last_progress:
            self._last_progress = text
            self.tracer.info(f"... {text}")

    def images(self, chat_id: int, items: Sequence[tuple[Path, str]]) -> None:
        self.tracer.info("\n>>> pictures: " + ", ".join(str(p) for p, _ in items))

    def video(self, chat_id: int, path: Path, caption: str, size: tuple[int, int], seconds: float) -> None:
        self.tracer.info(f"\n>>> VIDEO {path} ({seconds:.1f}s)\n{caption}")

    def approval(self, chat_id: int, approval_id: str, text: str) -> None:
        self.last_approval = approval_id
        self.tracer.info(f"\n>>> {text}\n[approval id {approval_id}]")
