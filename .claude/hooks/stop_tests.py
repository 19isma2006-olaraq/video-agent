"""Claude Code Stop hook: Claude may not finish with failing tests.

If any code, test, hook or skill file changed since the last green run, the offline pytest suite runs
(no network, no credits: tests/conftest.py blocks sockets). Exit code 2 blocks the stop and sends the
failing tail back to Claude, so it has to fix the code first. Exit code 0 lets it stop.

When Claude Code is already continuing because of this hook (stop_hook_active), it exits 0 at once,
so a broken suite can never trap the session in a loop.
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STAMP = Path(__file__).resolve().parent / ".tests_passed"
WATCHED = [("video_agent", "*.py"), ("tests", "*.py"), (".claude/hooks", "*.py"), (".claude/skills", "*.md")]
TIMEOUT_S = 280  # settings.json gives the hook 300 s


def newest_change(root: Path = ROOT) -> float:
    latest = 0.0
    for folder, pattern in WATCHED:
        base = root / folder
        if base.is_dir():
            for f in base.rglob(pattern):
                latest = max(latest, f.stat().st_mtime)
    return latest


def needs_run(root: Path = ROOT, stamp: Path = STAMP) -> bool:
    try:
        last_green = float(stamp.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return True
    return newest_change(root) > last_green


def python_exe(root: Path = ROOT) -> str:
    venv = root / ".venv" / "Scripts" / "python.exe"
    return str(venv) if venv.exists() else sys.executable


def main() -> None:
    raw = sys.stdin.buffer.read().decode("utf-8", "replace")
    try:
        event = json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError:
        event = {}
    if event.get("stop_hook_active"):
        sys.exit(0)
    if not needs_run():
        sys.exit(0)

    seen = newest_change()
    started = time.time()
    try:
        done = subprocess.run(
            [python_exe(), "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider"],
            cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=TIMEOUT_S,
        )
    except subprocess.TimeoutExpired:
        sys.stderr.write(f"Stop hook: pytest did not finish in {TIMEOUT_S} s. Run "
                         "'.\\.venv\\Scripts\\python -m pytest -x' and fix what hangs before finishing.\n")
        sys.exit(2)

    if done.returncode in (0, 5):  # 5 = no tests collected
        STAMP.write_text(str(max(seen, started - 1)), encoding="utf-8")
        sys.exit(0)

    tail = "\n".join((done.stdout + "\n" + done.stderr).strip().splitlines()[-40:])
    sys.stderr.write("Stop hook: the offline test suite fails, so the work is not finished. "
                     "Fix the code (not the tests, unless the test is wrong) and stop again.\n\n" + tail + "\n")
    sys.exit(2)


if __name__ == "__main__":
    main()
