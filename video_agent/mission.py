"""Mission Control: a live page that draws what the agent is doing, step by step.

    python -m video_agent mission            the page alone (live view of the bot, or replays)
    python -m video_agent telegram           starts the page too, on MISSION_PORT (0 = off)

Every model turn and tool call is written to the job's events.jsonl (jobs.Job.event). This module
only reads: it never touches the agent, the ledger's rules or Telegram. It listens on 127.0.0.1, so
the page is visible on this computer only. Jobs made before events.jsonl existed are rebuilt from
their conversation (messages.json), without real times.
"""

from __future__ import annotations

import html
import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from .budget import Ledger
from .jobs import Job, JobStore

PAGE = Path(__file__).parent / "web" / "mission.html"
USER_MESSAGE = re.compile(r"<user_message[^>]*>\n?(.*?)\n?</user_message>", re.S)


class MissionData:
    def __init__(self, jobs: JobStore, ledger: Ledger | None = None) -> None:
        self.jobs = jobs
        self.ledger = ledger
        self._listed: dict[str, tuple[float, dict[str, Any]]] = {}  # job id -> (job.json time, row)

    # -- what the page asks for -------------------------------------------------------------

    def job_list(self) -> list[dict[str, Any]]:
        """Only jobs whose job.json changed since the last call are opened again. Every file read is
        a moment in which Windows refuses the bot's save, so the page reads as little as it can."""
        listed = []
        for folder in _folders_newest_first(self.jobs.jobs_dir):
            stamp = _stamp(folder / "job.json")
            cached = self._listed.get(folder.name)
            if cached is None or cached[0] != stamp:
                job = _load(folder)
                if job is None:
                    continue
                cached = (stamp, {
                    "id": job.id, "title": (job.plan or {}).get("title") or _request(job)[:60] or job.id,
                    "status": job.status, "created": job.state["created"],
                })
                self._listed[folder.name] = cached
            listed.append({**cached[1], "live": (folder / "events.jsonl").exists()})
        return listed

    def snapshot(self, job_id: str | None = None, after: int = 0) -> dict[str, Any]:
        job = None
        for _ in range(3):  # the asked-for job may be in the middle of a save: try again shortly
            try:
                job = self.jobs.get(job_id) if job_id else None
                break
            except (OSError, ValueError):
                time.sleep(0.05)
        if job is None:
            # the newest job is found from file times alone; only that one is opened
            newest = next(iter(_folders_newest_first(self.jobs.jobs_dir)), None)
            job = _load(newest) if newest is not None else None
        if job is None:
            return {"job": None, "events": [], "count": 0, "now": time.time()}
        events = read_events(job)
        rebuilt = not events
        if rebuilt:
            events = events_from_messages(job)
        return {
            "job": summary(job), "events": events[max(0, after):], "count": len(events), "rebuilt": rebuilt,
            "budget": self._budget(job), "now": time.time(),
        }

    def _budget(self, job: Job) -> dict[str, float] | None:
        if self.ledger is None:
            return None
        totals = self.ledger.totals()
        return {"video": self.ledger.used_for(job.id), "video_cap": self.ledger.video_cap,
                "total": round(totals.charged + totals.held, 2), "cap": self.ledger.cap}


def _stamp(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def _folders_newest_first(jobs_dir: Path) -> list[Path]:
    folders = [p.parent for p in jobs_dir.glob("*/job.json")]
    return sorted(folders, key=lambda f: max(_stamp(f / "events.jsonl"), _stamp(f / "job.json")), reverse=True)


def _load(folder: Path) -> Job | None:
    """A job the bot is saving at this very moment can be unreadable for a few milliseconds: skip it this time."""
    try:
        return Job.load(folder)
    except (OSError, ValueError):
        return None


def _request(job: Job) -> str:
    for message in job.messages:
        if message["role"] != "user":
            continue
        for block in message["content"]:
            found = USER_MESSAGE.search(block.get("text") or "") if block.get("type") == "text" else None
            if found:
                return html.unescape(found.group(1)).strip()
    return ""


def summary(job: Job) -> dict[str, Any]:
    plan = job.plan or {}
    return {
        "id": job.id, "status": job.status, "title": plan.get("title") or "", "request": _request(job)[:500],
        "scenes": len(plan.get("scenes") or []), "pictures": len(job.state["images"]),
        "voice": bool(job.state["voiceover"]) and job.voiceover_is_current(),
        "renders": [
            {"id": r["id"], "seconds": r["seconds"], "sent": r["sent"],
             "passed": bool(r.get("report")) and not r["report"].get("failures")}
            for r in job.state["renders"]
        ],
        "turns": job.state["counters"]["turns"], "llm_usd": job.state["counters"]["llm_usd"],
    }


def read_events(job: Job) -> list[dict[str, Any]]:
    path = job.dir / "events.jsonl"
    if not path.exists():
        return []
    events = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            continue  # a line being written right now
    return events


def _failure(text: str) -> str:
    """For rebuilt jobs only: the same labels the live recorder takes from the exception type."""
    if text.startswith("ERROR: Invalid input") or text.startswith("ERROR: Unknown tool"):
        return "input"
    if "failed the automatic check" in text:
        return "check"
    if re.search(r"cannot be reached|no response|request failed|not certain whether credits|timed out|connection",
                 text, re.I):
        return "service"
    if re.search(r"already open|not approved|has not approved|credit limit|would exceed|limit of", text, re.I):
        return "guard"
    return "tool"


def events_from_messages(job: Job) -> list[dict[str, Any]]:
    """A replay for jobs recorded before events.jsonl: same steps, but times are only spaced evenly."""
    from datetime import datetime

    try:
        clock = datetime.fromisoformat(job.state["created"]).timestamp()
    except (KeyError, ValueError):
        clock = 0.0
    events: list[dict[str, Any]] = []
    open_calls: dict[str, tuple[str, float]] = {}
    turn = 0

    def add(kind: str, step: float, **data: Any) -> None:
        nonlocal clock
        events.append({"t": round(clock, 3), "kind": kind, "rebuilt": True, **data})
        clock += step

    for message in job.messages:
        blocks = message["content"]
        if message["role"] == "assistant":
            turn += 1
            calls = [b for b in blocks if b.get("type") == "tool_use"]
            thought = "\n".join(
                (b.get("thinking") or b.get("text") or "") for b in blocks if b.get("type") in ("thinking", "text")
            ).strip()
            add("model_start", 2.0, turn=turn)
            add("model_end", 0.0, turn=turn, thought=thought[:600], calls=[b["name"] for b in calls])
            for b in calls:
                open_calls[b["id"]] = (b["name"], clock)
                add("tool_start", 0.0, id=b["id"], name=b["name"], detail=_rebuilt_detail(b))
            clock += 1.5
            continue
        for b in blocks:
            if b.get("type") == "tool_result" and b.get("tool_use_id") in open_calls:
                name, _ = open_calls.pop(b["tool_use_id"])
                content = b.get("content") if isinstance(b.get("content"), str) else json.dumps(b.get("content"))
                if content.startswith("ERROR: Not executed"):  # skipped, never run: the live recorder shows nothing
                    events[:] = [e for e in events if not (e["kind"] == "tool_start" and e["id"] == b["tool_use_id"])]
                    continue
                failed = bool(b.get("is_error")) or content.startswith("ERROR")
                add("tool_end", 0.2, id=b["tool_use_id"], name=name, ok=not failed,
                    failure=_failure(content) if failed else "", short=content[:300], seconds=1.5)
            elif b.get("type") == "text":
                text = b.get("text") or ""
                found = USER_MESSAGE.search(text)
                if found:
                    add("user_message", 1.0, text=html.unescape(found.group(1)).strip()[:800], source="text")
                elif "APPROVED" in text:
                    add("user_decision", 1.0, action="yes")
                elif "REJECTED" in text:
                    add("user_decision", 1.0, action="no")
    return events


def _rebuilt_detail(block: dict[str, Any]) -> str:
    from .tools import _detail

    try:
        return _detail(block["name"], block.get("input") or {})
    except Exception:  # an old call with arguments the current schema no longer has
        return ""


# -- the web server ----------------------------------------------------------------------------


def make_handler(data: MissionData) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 (the standard library's name)
            url = urlparse(self.path)
            query = {k: v[0] for k, v in parse_qs(url.query).items()}
            try:
                if url.path in ("/", "/index.html"):
                    self._send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
                elif url.path == "/api/jobs":
                    self._json(data.job_list())
                elif url.path == "/api/state":
                    self._json(data.snapshot(query.get("job") or None, int(query.get("after") or 0)))
                else:
                    self._send(404, b"not found", "text/plain")
            except Exception as exc:  # the page must never take the bot down
                self._send(500, f"{type(exc).__name__}: {exc}".encode(), "text/plain; charset=utf-8")

        def _json(self, payload: Any) -> None:
            self._send(200, json.dumps(payload, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

        def _send(self, code: int, body: bytes, kind: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_: Any) -> None:  # keep the bot's console readable
            pass

    return Handler


def start(data: MissionData, port: int) -> ThreadingHTTPServer:
    """Serve the page in a background thread on this computer only."""
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(data))
    threading.Thread(target=server.serve_forever, name="mission-control", daemon=True).start()
    return server
