"""Connects chat events to agent runs. Knows nothing about Telegram itself.

Program messages come from texts.py (UI_LANGUAGE); the agent answers in the user's language.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from pathlib import Path

from .agent import LLM, RunOutcome, repair_open_turn, run_agent
from .budget import Ledger
from .config import Settings
from .jobs import ARCHIVED, DONE, RUNNING, STOPPED, WAITING_APPROVAL, WAITING_USER, Job, JobStore
from .llm import FatalAPIError
from .media import FFmpeg
from .prompts import build_system_prompt, program_note, user_message
from .providers.base import ImageProvider, ProviderError, SpeechToText, VoiceProvider
from .skills import SkillLibrary
from .texts import t
from .tools import NEW_PROJECT, DeliveryError, Outbox, ToolExecutor
from .trace import Tracer

@dataclass
class Studio:
    settings: Settings
    llm: LLM
    ledger: Ledger
    skills: SkillLibrary
    images: ImageProvider
    voice: VoiceProvider
    stt: SpeechToText | None
    outbox: Outbox
    tracer: Tracer
    jobs: JobStore
    helpers: LLM | None = None  # the model the sub-agents call; None hides the sub-agent tools
    cancel: threading.Event = field(default_factory=threading.Event)

    def __post_init__(self) -> None:
        self.ff = FFmpeg(self.settings.ffmpeg, self.settings.ffprobe)
        self.system = build_system_prompt(
            self.settings, self.skills, self.voice, self.images, hears=self.stt is not None,
            helpers=self.helpers is not None,
        )

    # -- incoming events ----------------------------------------------------------------

    def on_voice(self, chat_id: int, audio: Path) -> None:
        if self.stt is None:
            self._say(chat_id, t("no_stt"))
            return
        try:
            heard = self.stt.transcribe(audio)
        except ProviderError as exc:
            self.tracer.info(f"speech-to-text failed: {exc}")
            self._say(chat_id, t("stt_failed", error=exc))
            return
        if not heard.text:
            self._say(chat_id, t("no_words"))
            return
        # Always show what was understood, so a misheard request is noticed early.
        self._say(chat_id, t("heard", language=heard.language, text=heard.text))
        self.on_text(chat_id, heard.text, "voice", heard.language)

    def on_text(self, chat_id: int, text: str, source: str = "text", language: str | None = None) -> None:
        job = self.jobs.current(chat_id) or self.jobs.create(chat_id)
        repair_open_turn(job)
        if job.status == WAITING_APPROVAL and self.ledger.supersede_pending(job.id):
            job.add_user_text(program_note(
                "The user answered with a message instead of approving. The open approval request is cancelled."
            ))
        message = user_message(text, source, language)
        job.add_user_text(message)
        job.event("user_message", text=text[:800], source=source)
        outcome = self._run(job)
        if outcome and outcome.status == NEW_PROJECT:
            job.set_status(ARCHIVED)
            job.event("new_project")
            fresh = self.jobs.create(chat_id)
            fresh.add_user_text(message)
            fresh.event("user_message", text=text[:800], source=source)
            self._run(fresh)

    def on_decision(self, chat_id: int, approval_id: str, action: str) -> None:
        """A button click: yes, no or edit. Only the first click on a fresh request counts."""
        approval = self.ledger.decide(approval_id, chat_id, approved=action == "yes")
        job = self.jobs.get(approval.job_id) if approval else None
        if approval is None or job is None or job.status == ARCHIVED:
            self._say(chat_id, t("stale_approval"))
            return
        job.event("user_decision", action=action, credits=approval.max_credits)
        if action == "edit":
            job.add_user_text(program_note(
                "The user did not approve and wants changes. Their next message says what to change."
            ))
            job.set_status(WAITING_USER)
            self._say(chat_id, t("what_to_change"))
            return
        job.add_user_text(program_note(
            f"The user APPROVED spending up to {approval.max_credits:g} credits for exactly the items of your request."
            if action == "yes"
            else "The user REJECTED this spending. Do not ask for the same thing again; ask what they prefer."
        ))
        self._run(job)

    def on_command(self, chat_id: int, command: str) -> None:
        if command == "/yeni":
            job = self.jobs.current(chat_id)
            if job:
                self.ledger.supersede_pending(job.id)
                job.set_status(ARCHIVED)
            self._say(chat_id, t("new_project"))
        elif command == "/durum":
            self._say(chat_id, self._status_text(chat_id))
        elif command == "/kredit":
            totals = self.ledger.totals()
            self._say(
                chat_id,
                t("credits", line=totals.line(), remaining=f"{totals.remaining:g}", video_cap=f"{self.ledger.video_cap:g}"),
            )
        else:
            self._say(chat_id, t("help"))

    def recover(self) -> None:
        """After a restart: tell users about work that was cut off. Nothing resumes by itself."""
        for spend in self.ledger.open_spends():
            if spend.status == "held":
                self.ledger.mark_unknown(spend.id, "program restarted")
        for job in self.jobs.all():
            if job.status == RUNNING:
                job.set_status(STOPPED)
                self._say(job.chat_id, t("restarted"))

    # -- running ----------------------------------------------------------------------------

    def _run(self, job: Job) -> RunOutcome | None:
        executor = ToolExecutor(
            job=job, settings=self.settings, ledger=self.ledger, skills=self.skills, images=self.images,
            voice=self.voice, stt=self.stt, ff=self.ff, outbox=self.outbox, tracer=self.tracer, helpers=self.helpers,
        )
        try:
            outcome = run_agent(
                job, self.llm, executor, self.system, self.settings, self.tracer, cancelled=self.cancel.is_set
            )
        except FatalAPIError as exc:
            job.set_status(STOPPED)
            job.event("run_end", status="error", reason=f"model API error: {str(exc)[:200]}")
            self.tracer.info(f"[{job.id}] model API error: {exc}")
            hint = t("balance_empty") if exc.status_code == 402 else ""
            self._say(job.chat_id, t("model_failed", hint=hint, detail=str(exc)[:300]))
            return None
        except Exception as exc:
            job.set_status(STOPPED)
            job.event("run_end", status="error", reason=f"{type(exc).__name__}: {str(exc)[:200]}")
            self.tracer.info(f"[{job.id}] unexpected {type(exc).__name__}: {exc}")
            self._say(job.chat_id, t("unexpected", name=type(exc).__name__))
            raise
        self.tracer.info(
            f"[{job.id}] run ended: {outcome.status} {outcome.reason} | turns={outcome.turns} "
            f"| usd={outcome.usd:.4f} | path={' > '.join(outcome.tool_path) or '-'}"
        )
        if outcome.status == STOPPED:
            self._say(job.chat_id, t(f"stop.{outcome.reason}"))
        elif outcome.status == DONE and outcome.final_text:
            self._say(job.chat_id, outcome.final_text)
        return outcome

    def _say(self, chat_id: int, text: str) -> None:
        try:
            self.outbox.text(chat_id, text)
        except DeliveryError as exc:
            self.tracer.info(f"message to {chat_id} not delivered: {exc}")

    def _status_text(self, chat_id: int) -> str:
        job = self.jobs.current(chat_id)
        if not job or not job.plan:
            return t("no_project")
        counters = job.state["counters"]
        state = t(f"state.{job.status}") if job.status in (RUNNING, WAITING_APPROVAL, WAITING_USER, DONE, STOPPED) else job.status
        return t(
            "status", title=job.plan["title"], state=state, images=len(job.state["images"]),
            scenes=len(job.plan["scenes"]), voice=t("voice.yes" if job.voiceover_is_current() else "voice.no"),
            renders=len(job.state["renders"]), usd=f"{counters['llm_usd']:.3f}",
        )
