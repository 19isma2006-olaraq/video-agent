"""Small wrappers around ffmpeg/ffprobe plus image sheets used for visual checks."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

from PIL import Image, ImageDraw, ImageFont

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0


class MediaError(RuntimeError):
    """ffmpeg/ffprobe failed. The message carries the last useful stderr lines."""


def _tail(stderr: str, lines: int = 6) -> str:
    useful = [ln for ln in stderr.splitlines() if ln.strip() and not ln.startswith("frame=")]
    return " | ".join(useful[-lines:])


@dataclass(frozen=True)
class FFmpeg:
    ffmpeg: str = "ffmpeg"
    ffprobe: str = "ffprobe"

    def _run(self, cmd: Sequence[str], cwd: Path | None, timeout: float) -> subprocess.CompletedProcess[str]:
        try:
            done = subprocess.run(
                cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=timeout, creationflags=_NO_WINDOW, stdin=subprocess.DEVNULL,
            )
        except FileNotFoundError:
            raise MediaError(f"{cmd[0]} was not found. Install FFmpeg or set FFMPEG_PATH/FFPROBE_PATH.") from None
        except subprocess.TimeoutExpired:
            raise MediaError(f"{Path(cmd[0]).name} did not finish within {timeout:.0f}s.") from None
        if done.returncode != 0:
            raise MediaError(f"{Path(cmd[0]).name} failed ({done.returncode}): {_tail(done.stderr)}")
        return done

    def run(self, args: Sequence[str], cwd: Path | None = None, timeout: float = 900) -> str:
        """Run ffmpeg and return its stderr (where filters print their reports)."""
        return self._run([self.ffmpeg, "-hide_banner", "-nostdin", "-y", *args], cwd, timeout).stderr

    def pipe(self, args: Sequence[str], cwd: Path | None = None) -> subprocess.Popen[bytes]:
        """Start ffmpeg reading raw frames from stdin."""
        return subprocess.Popen(
            [self.ffmpeg, "-hide_banner", "-y", "-loglevel", "error", *args], cwd=cwd,
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, creationflags=_NO_WINDOW,
        )

    def probe(self, path: Path) -> dict[str, Any]:
        done = self._run(
            [self.ffprobe, "-v", "error", "-show_entries",
             "stream=codec_type,codec_name,width,height,avg_frame_rate,duration:format=duration,size",
             "-of", "json", str(path)], None, 60,
        )
        return json.loads(done.stdout)

    def duration(self, path: Path) -> float:
        return float(self.probe(path)["format"]["duration"])

    def to_wav(self, source: Path, target: Path, rate: int = 48000, tempo: float = 1.0) -> None:
        """Mono WAV. `tempo` changes the speed but not the pitch."""
        speed = ["-af", f"atempo={tempo:.3f}"] if abs(tempo - 1) > 0.004 else []
        self.run(["-i", str(source), "-vn", *speed, "-ac", "1", "-ar", str(rate), "-c:a", "pcm_s16le", str(target)])

    def silences(self, path: Path, noise_db: float = -38, min_seconds: float = 0.12) -> list[tuple[float, float]]:
        """Quiet passages as (start, end). One that lasts until the end of the file is included."""
        log = self.run(["-i", str(path), "-vn", "-af", f"silencedetect=n={noise_db}dB:d={min_seconds}", "-f", "null", "-"])
        found, start = [], None
        for kind, value in re.findall(r"silence_(start|end): (-?[\d.]+)", log):
            if kind == "start":
                start = max(0.0, float(value))
            elif start is not None:
                found.append((start, float(value)))
                start = None
        if start is not None:
            found.append((start, self.duration(path)))
        return found

    def loudness(self, path: Path) -> dict[str, float]:
        """Integrated loudness, true peak, range and threshold (EBU R128, via loudnorm)."""
        log = self.run(
            ["-i", str(path), "-vn", "-af", "loudnorm=I=-14:TP=-1.5:LRA=11:print_format=json", "-f", "null", "-"]
        )
        match = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", log)
        if not match:
            raise MediaError("loudnorm printed no measurement")
        raw = json.loads(match.group(0))
        return {k: float(raw[k]) for k in ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")}

    def frame(self, path: Path, at: float, target: Path) -> None:
        self.run(["-ss", f"{max(0.0, at):.3f}", "-i", str(path), "-frames:v", "1", "-q:v", "3", str(target)])


def contact_sheet(
    items: Sequence[tuple[str, Image.Image]], target: Path, columns: int = 4, cell: int = 300
) -> None:
    """Tile labelled images into one JPEG, so many pictures cost the model one look."""
    if not items:
        raise ValueError("contact_sheet needs at least one image")
    columns = min(columns, len(items))
    ratio = max(im.height / im.width for _, im in items)
    cell_h, label_h, gap = round(cell * ratio), 30, 8
    rows = -(-len(items) // columns)
    sheet = Image.new("RGB", (columns * (cell + gap) + gap, rows * (cell_h + label_h + gap) + gap), (24, 24, 24))
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.load_default(size=20)
    for i, (label, image) in enumerate(items):
        x = gap + (i % columns) * (cell + gap)
        y = gap + (i // columns) * (cell_h + label_h + gap)
        draw.text((x + 4, y + 2), label, fill=(255, 220, 80), font=font)
        thumb = image.convert("RGB")
        thumb.thumbnail((cell, cell_h), Image.Resampling.LANCZOS)
        sheet.paste(thumb, (x + (cell - thumb.width) // 2, y + label_h))
    target.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(target, "JPEG", quality=82)
