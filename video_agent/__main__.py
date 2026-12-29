"""Command line.

    python -m video_agent telegram            listen to the bot (the normal way to run)
    python -m video_agent run "make a video"  the same agent, in the terminal
    python -m video_agent run --voice a.ogg   the same, from a recording
    python -m video_agent demo [tr|en|ru]     voice + captions + editing test, no keys, no model
    python -m video_agent doctor [--online]   check the installation (and the keys)
    python -m video_agent mission [--port N]  the live Mission Control page (also starts with telegram)
"""

from __future__ import annotations

import argparse
import os
import sys
import threading
from dataclasses import replace
from pathlib import Path

from . import mission, providers, texts
from .budget import Ledger
from .config import Settings, load_settings
from .console import ConsoleOutbox
from .doctor import run_doctor
from .jobs import JobStore
from .llm import LLMClient
from .providers.base import ProviderError
from .selftest import DEMOS, run_demo
from .skills import SkillLibrary
from .studio import Studio
from .telegram_bot import Bot, TelegramAPI, TelegramOutbox, parse_allowed
from .tools import Outbox
from .trace import Tracer

SUBAGENT_MAX_TOKENS = 6000  # a report is short; thinking included, this is plenty and caps a runaway reply


def build_studio(settings: Settings, outbox: Outbox, tracer: Tracer) -> Studio:
    if not settings.is_claude and not (os.getenv(settings.api_key_env) or "").strip():
        raise ProviderError(f"{settings.api_key_env} must be set in .env.")
    return Studio(
        settings=settings,
        llm=LLMClient(settings, on_retry=lambda n, wait, exc: tracer.info(
            f"model call failed ({type(exc).__name__}), attempt {n}, waiting {wait:.1f}s"
        )),
        ledger=Ledger(settings.ledger_file, settings.credit_cap, settings.video_credit_cap),
        skills=SkillLibrary(settings.skills_dir),
        images=providers.build_images(settings),
        voice=providers.build_voice(settings),
        stt=providers.build_stt(settings),
        outbox=outbox,
        tracer=tracer,
        jobs=JobStore(settings.jobs_dir),
        # Sub-agents: same model, own clean context, short single-purpose calls (see subagents.py).
        helpers=LLMClient(replace(settings, max_tokens=SUBAGENT_MAX_TOKENS, effort="low"), on_retry=lambda n, wait, exc:
                          tracer.info(f"sub-agent call failed ({type(exc).__name__}), attempt {n}, waiting {wait:.1f}s")),
    )


def _read_ledger(settings: Settings) -> Ledger | None:
    """The page shows credits; it only reads them."""
    return Ledger(settings.ledger_file, settings.credit_cap, settings.video_credit_cap) if settings.ledger_file.exists() else None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="video_agent", description="Telegram video agent")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("telegram", help="listen to the Telegram bot")
    run = sub.add_parser("run", help="give the agent one message from the terminal")
    run.add_argument("text", nargs="?")
    run.add_argument("--voice", type=Path, help="a recording instead of text")
    run.add_argument("--new", action="store_true", help="start a new project first")
    demo = sub.add_parser("demo", help="editing test without keys and without the model")
    demo.add_argument("language", nargs="?", default="tr", choices=list(DEMOS))
    doctor = sub.add_parser("doctor", help="check the installation")
    doctor.add_argument("--online", action="store_true", help="also test every key with a tiny real request")
    page = sub.add_parser("mission", help="the live Mission Control page in the browser")
    page.add_argument("--port", type=int, default=None)
    args = parser.parse_args(argv)

    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    settings = load_settings()
    texts.use(settings.ui_language)
    tracer = Tracer(settings.trace_file)
    console = ConsoleOutbox(tracer)
    try:
        if args.command == "doctor":
            return run_doctor(settings, tracer, args.online)
        if args.command == "mission":
            port = args.port or settings.mission_port or 8765
            server = mission.start(mission.MissionData(JobStore(settings.jobs_dir), _read_ledger(settings)), port)
            tracer.info(f"Mission Control: http://127.0.0.1:{port}  (Ctrl+C stops)")
            try:
                threading.Event().wait()
            except KeyboardInterrupt:
                server.shutdown()
                return 0
        if args.command == "demo":
            run_demo(settings, args.language, console, tracer)
            return 0
        if args.command == "run":
            if bool(args.text) == bool(args.voice):
                parser.error("run needs either a text or --voice FILE")
            studio = build_studio(settings, console, tracer)
            if args.new:
                studio.on_command(0, "/yeni")
            studio.on_voice(0, args.voice) if args.voice else studio.on_text(0, args.text)
            return 0

        token = (os.getenv("TELEGRAM_BOT_TOKEN") or "").strip()
        allowed = parse_allowed(os.getenv("TELEGRAM_ALLOWED_CHAT_IDS"))
        if not token or not allowed:
            raise ProviderError("TELEGRAM_BOT_TOKEN and TELEGRAM_ALLOWED_CHAT_IDS must be set in .env.")
        api = TelegramAPI(token, (os.getenv("TELEGRAM_PROXY") or "").strip() or None)
        studio = build_studio(settings, TelegramOutbox(api, tracer), tracer)
        if settings.mission_port:
            try:
                mission.start(mission.MissionData(studio.jobs, studio.ledger), settings.mission_port)
                tracer.info(f"Mission Control: http://127.0.0.1:{settings.mission_port}")
            except OSError as exc:  # the port is taken: the bot works without the page
                tracer.info(f"Mission Control not started on port {settings.mission_port}: {exc}")
        return Bot(studio, api, allowed, settings.data_dir / "inbox", tracer).serve()
    except ProviderError as exc:
        tracer.info(f"ERROR: {exc}")
        return 1
    finally:
        tracer.close()


if __name__ == "__main__":
    sys.exit(main())
