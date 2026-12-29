"""Tool definitions (JSON schemas sent to the model) and their executor.

The model decides which tool to use and when. Whatever must hold regardless of that decision
(credits, stale narration, unchecked videos, run limits) is enforced here in code. Errors
say what happened and what to try, because the model reads them.
"""

from __future__ import annotations

import io
import json
import re
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Protocol, Sequence

import numpy as np
from jsonschema import Draft202012Validator
from PIL import Image

from . import captions, render, timing
from .budget import BudgetError, Item, Ledger, fingerprint
from .config import Settings
from . import pauses
from .config import SOUND
from .jobs import (
    ASPECTS, NARRATOR, SPEAKER_LINE, VOICE_TAG, WAITING_APPROVAL, WAITING_USER, Job, narration_lines, normalise, spoken,
)
from .media import FFmpeg, MediaError, contact_sheet
from .providers.base import ImageProvider, Picture, ProviderError, Speech, SpeechToText, VoiceProvider
from .skills import SkillLibrary
from .subagents import (
    LLM, PICTURE_CRITIC, RESEARCHER, SCRIPT_FITTER, VIDEO_CRITIC, SubAgentError, SubAgents, image_block,
)
from .texts import t
from .trace import Tracer

NEW_PROJECT = "new_project"
MAX_SCENES = 16
MAX_NARRATION = 1400
MAX_VIDEO_BYTES = 48_000_000
MAX_PROMPT = 3000
REFERENCE_NOTE = (
    "Match the reference image's visual style, palette, lighting and the look of any recurring character. "
    "New picture content:"
)
LANGUAGES = ("tr", "en", "ru", "az")
MUSIC_TYPES = (".mp3", ".m4a", ".wav", ".ogg", ".flac")
SPEED_RANGE = (0.8, 1.25)  # the voice service records at this speed
STRETCH_RANGE = (0.95, 1.05)  # the program stretches a finished recording: beyond 5 percent it sounds artificial


class Outbox(Protocol):
    """Everything the program can show the user. Telegram, the console and tests implement it."""

    def text(self, chat_id: int, text: str) -> None: ...
    def progress(self, chat_id: int, text: str) -> None: ...
    def images(self, chat_id: int, items: Sequence[tuple[Path, str]]) -> None: ...
    def video(self, chat_id: int, path: Path, caption: str, size: tuple[int, int], seconds: float) -> None: ...
    def approval(self, chat_id: int, approval_id: str, text: str) -> None: ...


class DeliveryError(RuntimeError):
    """The outbox could not deliver something."""


class ToolError(Exception):
    """A problem the model can react to. The message says what happened and what to try."""


@dataclass
class VoiceRequest:
    """Exactly what one recording covers. The fingerprint changes with any of it, so does the approval."""

    segments: list[tuple[int, str]]
    voice: str  # the narrator
    speed: float
    fingerprint: str
    script: list[tuple[int, str, str]]  # (scene, speaker, words with voice tags)
    cast: dict[str, str]  # character -> voice id


@dataclass
class ToolResult:
    content: str
    is_error: bool = False
    short: str = ""
    images: list[str] = field(default_factory=list)  # paths inside the job folder


def _tool(
    name: str, description: str, properties: dict[str, Any], optional: Sequence[str] = ()
) -> dict[str, Any]:
    return {
        "name": name,
        "description": description,
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": properties,
            "required": [key for key in properties if key not in optional],
            "additionalProperties": False,
        },
    }


def _scene_number(text: str) -> dict[str, Any]:
    return {"type": "integer", "description": text}


NEEDS_IMAGES = {"generate_image", "inspect_images", "render_video", "inspect_video"}
NEEDS_VOICE = {"generate_voiceover", "render_video", "inspect_video"}


FIT_TOLERANCE = 0.05  # the script fitter aims closer than the 10% check, because the estimate is only an estimate
MAX_RESEARCH_SKILLS = 6


def build_schemas(
    voice: VoiceProvider, images: ImageProvider | None = None, helpers: bool = False
) -> list[dict[str, Any]]:
    """Tool list for this configuration: only what can really be used right now."""
    voice_ids = [v.id for v in voice.voices()]
    low, high = SPEED_RANGE if voice.native_speed else STRETCH_RANGE
    speed = {"type": "number", "description": f"Speaking speed, {low:g} to {high:g}. 1.0 is normal."}
    voice_arg = {"type": "string", "enum": voice_ids, "description": "Narrator voice. Must match the plan's language."}
    cast_arg = {
        "type": ["array", "null"],
        "description": "The voice of every character who speaks in the narration with an @name: line. "
        "Leave out or null when only the narrator speaks.",
        "items": {
            "type": "object",
            "properties": {"speaker": {"type": "string"}, "voice": {"type": "string", "enum": voice_ids}},
            "required": ["speaker", "voice"],
            "additionalProperties": False,
        },
    }
    paid_pictures = images is not None and images.is_paid
    tools = [
        _tool(
            "load_skill",
            "Open one of your editing skills and read its full instructions. You only see names and descriptions "
            "until you load one. Load a skill before doing the kind of work it covers; there is no need to load "
            "the same one twice in a project.",
            {"name": {"type": "string"}},
        ),
        _tool(
            "save_plan",
            "Write or replace the project plan: the scenes in playing order and the exact narration. Everything "
            "else (images, voiceover, editing) refers to these scene numbers. Existing images keep their scene "
            "number. Changing any narration or delivery makes an existing voiceover outdated, so do not resend the plan for a "
            "change that only concerns pictures or editing.",
            {
                "title": {"type": "string"},
                "language": {"type": "string", "enum": list(LANGUAGES), "description": "Language of the narration."},
                "aspect": {"type": "string", "enum": list(ASPECTS), "description": "9:16 for TikTok, Reels, Shorts."},
                "target_seconds": {
                    "type": ["number", "null"],
                    "description": "The length the user asked for, in seconds; null if they named none. The finished "
                    "video must land within 10% of it. The program measures every length for you: never count "
                    "characters or calculate timings yourself.",
                },
                "style": {
                    "type": "string",
                    "description": "English style text (look, light, colour, level of detail). The program adds it "
                    "word for word to every picture prompt, so write it once and keep scene content out of it.",
                },
                "characters": {
                    "type": "array",
                    "description": "Recurring people, animals or objects. Empty if there are none. Write [name] in a "
                    "picture prompt and the program inserts the description, identical every time.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string", "description": "Short key: letters, digits, underscore."},
                            "description": {"type": "string", "description": "Visible traits only, in English."},
                        },
                        "required": ["name", "description"],
                        "additionalProperties": False,
                    },
                },
                "scenes": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "scene": _scene_number("Unique number, 1 or higher."),
                            "narration": {
                                "type": "string",
                                "description": "The words spoken during this picture. Empty for a silent scene. "
                                + (
                                    "A line written as '@name: text' is spoken by that character's own voice, every "
                                    "other line by the narrator. Short English acting tags in square brackets, such "
                                    "as [excited], [whispers] or [laughs], may stand inside the text; they are "
                                    "performed, not spoken, and never shown in captions."
                                    if voice.speaks_dialogue else
                                    "The current voice service has one voice: write everything as narration."
                                ),
                            },
                            "delivery": {
                                "type": "string",
                                "description": "How the scene's first line is spoken: one to three short English "
                                "words the voice model knows, such as 'excited', 'sad, quiet' or 'whispers'. "
                                "Empty for a silent scene.",
                            },
                            "visual": {"type": "string", "description": "What the picture shows, in one sentence."},
                            "hold_seconds": {
                                "type": "number",
                                "description": "Only for a silent scene (empty narration): 1 to 5 seconds of picture "
                                "without words. Always 0 for a spoken scene, because dead air in the narration is "
                                "refused.",
                            },
                            "dramatic_pause": {
                                "type": "boolean",
                                "description": "true keeps a slightly longer pause (0.35 s instead of 0.22 s) after "
                                "this scene's last line, for a moment that needs to land. At most 3 per video; usually "
                                "false.",
                            },
                        },
                        "required": ["scene", "narration", "delivery", "visual", "hold_seconds", "dramatic_pause"],
                        "additionalProperties": False,
                    },
                },
            },
        ),
        _tool(
            "generate_image",
            "Create the picture for one scene of the plan, or a new version of it. "
            + (
                "This COSTS CREDITS: each picture, also a new version, is refused unless it was approved (request_approval). "
                if paid_pictures else "Free. "
            )
            + "Several scenes can be requested in the same turn and run in parallel. The image model sees only this prompt plus the plan's "
            "style text, nothing else about the project.",
            {
                "scene": _scene_number("Scene number from the plan."),
                "prompt": {
                    "type": "string",
                    "description": "What is in this picture, in English: subject, action, place, framing, light. "
                    "Use [name] for a character of the plan. Do not repeat the style text.",
                },
                "reference_scene": {
                    "type": ["integer", "null"],
                    "description": "A finished scene whose style or character this picture must match, or null.",
                },
            },
        ),
        _tool(
            "inspect_images",
            (
                "Have finished scene pictures judged before you edit with them. The picture critic, a sub-agent, looks "
                "at them as one numbered contact sheet next to the plan and reports keep or redo for each scene, with a "
                "prompt fix; you get its report and basic measurements, not the pictures. Its verdict is advice: you "
                "decide what to redo."
                if helpers else
                "Look at finished scene pictures (as one numbered contact sheet) and get basic measurements. Use it to "
                "judge whether they show the right thing and belong together before you edit the video."
            ),
            {"scenes": {"type": "array", "items": {"type": "integer"}, "description": "Scene numbers to look at."}},
        ),
        _tool(
            "generate_voiceover",
            "Record the narration of the current plan in one take and return when each scene starts and ends. "
            + (
                "This COSTS CREDITS: it is refused unless exactly this narration, voice and speed was approved (request_approval)."
                if voice.is_paid
                else "Free with the current voice service. Repeating the same request returns the existing recording."
            )
            + ("" if voice.native_speed else " Changing only `speed` afterwards is free, also for an approved recording."),
            {"voice": voice_arg, "speed": speed, **({"cast": cast_arg} if voice.speaks_dialogue else {})},
            optional=("cast",),
        ),
        _tool(
            "render_video",
            "Edit the finished pictures and the voiceover into a video. Scene lengths follow the narration "
            "automatically; long pauses in the recording are shortened first, a quiet room tone runs under "
            "everything, and a picture held longer than 5 seconds cuts to a closer shot of itself at a new sentence. "
            "Needs a picture for every scene, and a voiceover that matches the plan. The automatic check runs right "
            "after the edit; if it fails, the result is an error that names each problem and its second. "
            "Rendering takes a while, so decide on the edit first.",
            {
                "scenes": {
                    "type": "array",
                    "description": "One entry for every scene of the plan.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "scene": _scene_number("Scene number."),
                            "motion": {"type": "string", "enum": list(render.MOTIONS)},
                            "transition": {
                                "type": "string",
                                "enum": list(render.TRANSITIONS),
                                "description": "How this scene changes into the next one. Ignored for the last scene.",
                            },
                        },
                        "required": ["scene", "motion", "transition"],
                        "additionalProperties": False,
                    },
                },
                "transition_seconds": {"type": "number", "description": "0.2 to 0.8. Does not affect cuts."},
                "caption_style": {
                    "type": "string",
                    "enum": list(captions.STYLES),
                    "description": "highlight colours the spoken word, clean shows plain phrases.",
                },
                "caption_position": {"type": "string", "enum": list(captions.POSITIONS)},
                "color": {"type": "string", "enum": list(render.COLORS)},
                "vignette": {"type": "boolean"},
                "music": {
                    "type": ["string", "null"],
                    "description": "File name of an available track (see get_project_status), or null for no music.",
                },
                "music_level": {"type": "string", "enum": list(render.MUSIC_LEVELS)},
            },
        ),
        _tool(
            "inspect_video",
            "Check a render again: duration, sync, loudness, dead air in the narration, silent mix, frozen or black "
            "pictures, captions against the spoken words, plus "
            + (
                "the video critic's report: a sub-agent that watches a sheet of frames from every scene and transition "
                "and says what it would fix. "
                if helpers else "a sheet of frames from every scene and transition. "
            )
            + "render_video already runs it once; a video can only be delivered after the automatic check passed.",
            {"render_id": {"type": "string"}},
        ),
        _tool(
            "send_to_user",
            "Send something to the user's chat. kind=video delivers a checked render, kind=images sends scene "
            "pictures, kind=text sends an interim message. Your final answer is delivered automatically, so do not "
            "send it with this tool.",
            {
                "kind": {"type": "string", "enum": ["video", "images", "text"]},
                "text": {"type": "string", "description": "Caption or message, in the user's language."},
                "render_id": {"type": ["string", "null"], "description": "For kind=video."},
                "scenes": {
                    "type": ["array", "null"], "items": {"type": "integer"}, "description": "For kind=images.",
                },
            },
        ),
        _tool(
            "ask_user",
            "Ask the user one question and stop until they answer. Use it when a wrong guess would waste real work "
            "or credits and the answer is not already in the conversation. For small details, decide yourself.",
            {"question": {"type": "string", "description": "One short question in the user's language."}},
        ),
        _tool(
            "get_project_status",
            "Current state from disk: plan, pictures, voiceover timing, renders, available music, remaining limits "
            "and the credit budget. Useful after a break, or when you are unsure what already exists.",
            {},
        ),
        _tool(
            "start_new_project",
            "Put the current project aside and begin a separate one with the user's latest message. Use it when that "
            "message asks for a different video, not for a change to the current one.",
            {"reason": {"type": "string"}},
        ),
    ]
    if helpers:
        tools.insert(1, _tool(
            "research_craft",
            "Hand several skills to the craft researcher, a sub-agent that reads them in its own context and returns a "
            "short brief of rules for this video. Their full texts never enter your conversation, so this is the "
            "cheap way to learn the craft for a task; use load_skill only when you need one skill word for word.",
            {
                "skills": {"type": "array", "items": {"type": "string"}, "description": "1 to 6 skill names."},
                "question": {
                    "type": "string",
                    "description": "What this video needs from the skills, in one or two sentences.",
                },
            },
        ))
        tools.insert(3, _tool(
            "fit_narration",
            "Hand the saved plan's narration to the script fitter, a sub-agent that rewrites the words until the "
            "program's measurement fits the target length (it tries up to 3 times and the program measures each "
            "try). It changes nothing by itself: you get the proposed narration and its measured length, and you "
            "decide whether to save it with save_plan.",
            {
                "target_seconds": {"type": "number", "description": "The length the narration must fit."},
                "note": {"type": "string", "description": "What must stay or be stressed; empty for nothing special."},
            },
        ))
    if voice.is_paid or paid_pictures:
        tools.insert(4 if helpers else 2, _tool(
            "request_approval",
            "Ask the user to approve paid work for the current plan, with one button. Put everything the video needs "
            "into one request. The program adds the exact text and prices itself. Your run pauses until the user "
            "decides. Finalise the plan first: a changed narration, emotion or voice needs a new approval, and an "
            "approved picture can be made once. The user is asked once per video: after the first yes, a new request "
            "for the same video is approved at once without a card.",
            {
                "pictures": {
                    "type": "array", "items": {"type": "integer"},
                    "description": "Scenes that need a new paid picture. Empty for none.",
                },
                "voice": {
                    "type": ["string", "null"], "enum": [*voice_ids, None],
                    "description": "Narrator voice, or null if no new recording is needed.",
                },
                "speed": speed,
                "note": {"type": "string", "description": "One or two sentences for the user, in their language."},
                **({"cast": cast_arg} if voice.speaks_dialogue else {}),
            },
            optional=("cast",),
        ))
    hidden = (set() if voice.available else NEEDS_VOICE) | (NEEDS_IMAGES if images and not images.available else set())
    return [t for t in tools if t["name"] not in hidden]


def _detail(name: str, args: dict[str, Any]) -> str:
    """A few words about a call, for the live page."""
    if name == "generate_image":
        return f"scene {args.get('scene')}"
    if name == "inspect_images":
        return f"scenes {args.get('scenes')}"
    if name == "load_skill":
        return str(args.get("name", ""))
    if name == "research_craft":
        return ", ".join(str(s) for s in args.get("skills") or [])[:120]
    if name == "fit_narration":
        return f"target {args.get('target_seconds')}s"
    if name == "save_plan":
        return f"{args.get('title', '')} · {len(args.get('scenes') or [])} scenes"
    if name == "request_approval":
        voice = " + voice" if args.get("voice") else ""
        return f"pictures {args.get('pictures') or []}{voice}"
    if name == "generate_voiceover":
        return f"{args.get('voice')} · speed {args.get('speed')}"
    if name in ("send_to_user", "inspect_video"):
        return str(args.get("kind") or args.get("render_id") or "")
    if name == "ask_user":
        return str(args.get("question", ""))[:120]
    return ""


PROGRESS = ("load_skill", "research_craft", "save_plan", "fit_narration", "generate_image", "inspect_images",
            "generate_voiceover", "render_video", "inspect_video")  # tools that show a progress line; words in texts.py


class ToolExecutor:
    """Executes tool calls for one agent run on one job."""

    def __init__(
        self, *, job: Job, settings: Settings, ledger: Ledger, skills: SkillLibrary, images: ImageProvider,
        voice: VoiceProvider, stt: SpeechToText | None, ff: FFmpeg, outbox: Outbox, tracer: Tracer,
        helpers: LLM | None = None,
    ) -> None:
        self.job = job
        self.settings = settings
        self.ledger = ledger
        self.skills = skills
        self.image_provider = images
        self.voice_provider = voice
        self.stt = stt
        self.ff = ff
        self.outbox = outbox
        self.tracer = tracer
        # Sub-agents need a model of their own to call; without one their tools are hidden and the inspections
        # show the pictures to the lead agent itself, as before.
        self.subagents = SubAgents(helpers, settings, job) if helpers is not None else None
        self.schemas = build_schemas(voice, images, helpers=self.subagents is not None)
        self._validators = {t["name"]: Draft202012Validator(t["input_schema"]) for t in self.schemas}
        self._handlers: dict[str, Callable[[dict[str, Any]], ToolResult]] = {
            name: getattr(self, f"_{name}") for name in self._validators
        }
        self.images_this_run = 0
        self._unreported = False  # credits were spent and the user has not been told yet
        self.pause: str | None = None  # set when the run must stop and wait for the user

    # -- entry points -----------------------------------------------------------------

    def execute_all(self, calls: Sequence[tuple[str, dict[str, Any]]]) -> list[ToolResult]:
        """Run one turn's calls in order; neighbouring image requests run in parallel."""
        results: list[ToolResult] = []
        i = 0
        while i < len(calls):
            j = i
            while not self.pause and j < len(calls) and calls[j][0] == "generate_image":
                j += 1
            if j - i > 1:
                with ThreadPoolExecutor(max_workers=4) as pool:
                    results += pool.map(lambda c: self._execute(*c), calls[i:j])
                self._report_spending()
                i = j
                continue
            if self.pause:
                results.append(ToolResult(
                    "ERROR: Not executed. The run is paused until the user answers.", True, "skipped: paused"
                ))
            else:
                results.append(self.execute(*calls[i]))
            i += 1
        return results

    def execute(self, name: str, args: dict[str, Any]) -> ToolResult:
        result = self._execute(name, args)
        self._report_spending()
        return result

    def drain_subagent_usd(self) -> float:
        """Model cost of sub-agents since the last call, so the agent loop counts it against the run's limit."""
        return self.subagents.drain_usd() if self.subagents else 0.0

    def _execute(self, name: str, args: dict[str, Any]) -> ToolResult:
        """Run a tool and record it for Mission Control: start, end, and what kind of failure it was."""
        call_id = uuid.uuid4().hex[:8]
        started = time.monotonic()
        self.job.event("tool_start", id=call_id, name=name, detail=_detail(name, args))
        result, kind = self._run_tool(name, args)
        if not result.is_error:
            kind = ""
        elif name == "render_video" and "failed the automatic check" in result.content:
            kind = "check"
        end: dict[str, Any] = {}
        if name in ("generate_image", "generate_voiceover", "request_approval"):
            end["credits"] = {"video": self.ledger.used_for(self.job.id), "video_cap": self.ledger.video_cap,
                              "total": self.ledger.totals().charged + self.ledger.totals().held, "cap": self.ledger.cap}
        self.job.event(
            "tool_end", id=call_id, name=name, ok=not result.is_error, failure=kind, short=result.short[:400],
            seconds=round(time.monotonic() - started, 2), **end,
        )
        return result

    def _run_tool(self, name: str, args: dict[str, Any]) -> tuple[ToolResult, str]:
        """Problems the model can fix come back as error results, never as exceptions.

        The second value says who stopped the call: input (bad arguments), guard (credit and approval rules),
        service (Higgsfield, ffmpeg, Telegram) or tool (any other refusal).
        """
        handler = self._handlers.get(name)
        if handler is None:
            return self._error(f"Unknown tool {name!r}. Available: {', '.join(self._handlers)}."), "input"
        problem = next(iter(sorted(self._validators[name].iter_errors(args), key=lambda e: list(e.path))), None)
        if problem:
            where = ".".join(str(p) for p in problem.path) or "arguments"
            return self._error(f"Invalid input at {where}: {problem.message[:300]}. Correct it and call again."), "input"
        if name in PROGRESS:
            self._notify(t(f"progress.{name}"))
        try:
            return handler(args), "tool"
        except BudgetError as exc:
            return self._error(str(exc)), "guard"
        except (ProviderError, MediaError, DeliveryError, SubAgentError) as exc:
            return self._error(str(exc)), "service"
        except ToolError as exc:
            return self._error(str(exc)), "tool"

    @staticmethod
    def _error(message: str) -> ToolResult:
        # The text starts with ERROR because DeepSeek's endpoint ignores the is_error flag.
        return ToolResult(f"ERROR: {message}", is_error=True, short=f"ERROR {message}")

    @staticmethod
    def _ok(payload: dict[str, Any], short: str, images: list[str] | None = None) -> ToolResult:
        return ToolResult(json.dumps(payload, ensure_ascii=False), short=short, images=images or [])

    def _notify(self, text: str) -> None:
        try:
            self.outbox.progress(self.job.chat_id, text)
        except DeliveryError as exc:
            self.tracer.info(f"[{self.job.id}] progress message failed: {exc}")

    # -- helpers ------------------------------------------------------------------------

    def _plan(self) -> dict[str, Any]:
        if not self.job.plan:
            raise ToolError("There is no plan yet. Call save_plan first.")
        return self.job.plan

    def _scene(self, number: int) -> dict[str, Any]:
        for scene in self._plan()["scenes"]:
            if scene["scene"] == number:
                return scene
        have = [s["scene"] for s in self._plan()["scenes"]]
        raise ToolError(f"Scene {number} is not in the plan. Existing scenes: {have}.")

    def _image_path(self, number: int) -> Path:
        self._scene(number)
        entry = self.job.state["images"].get(str(number))
        if not entry:
            raise ToolError(f"Scene {number} has no picture yet. Call generate_image for it.")
        return self.job.path(entry["file"])

    def _music_tracks(self) -> dict[str, Path]:
        folder = self.settings.music_dir
        return {p.name: p for p in sorted(folder.glob("*")) if p.suffix.lower() in MUSIC_TYPES} if folder.exists() else {}

    # -- thinking and planning ------------------------------------------------------------

    def _load_skill(self, args: dict[str, Any]) -> ToolResult:
        skill = self.skills.get(args["name"])
        if skill is None:
            raise ToolError(f"No skill named {args['name']!r}. Available: {', '.join(self.skills.skills)}.")
        return ToolResult(skill.body, short=f"skill {skill.name} loaded ({len(skill.body)} chars)")

    def _research_craft(self, args: dict[str, Any]) -> ToolResult:
        names = list(dict.fromkeys(n.strip().lower() for n in args["skills"] if n.strip()))
        if not 1 <= len(names) <= MAX_RESEARCH_SKILLS:
            raise ToolError(f"Name 1 to {MAX_RESEARCH_SKILLS} skills, got {len(names)}.")
        unknown = [n for n in names if self.skills.get(n) is None]
        if unknown:
            raise ToolError(f"No skill named {unknown}. Available: {', '.join(self.skills.skills)}.")
        skills = [self.skills.get(n) for n in names]
        context = f"The director's question: {args['question'].strip() or 'What matters most for this video?'}"
        plan = self.job.plan
        if plan:
            context += (
                f"\nThe video: {plan['title']} · narration in {plan['language']} · {plan['aspect']} · target "
                f"{plan.get('target_seconds') or 'not set'} s · {len(plan['scenes'])} scenes · style: {plan['style'][:300]}"
            )
        material = "\n\n".join(f'<skill name="{s.name}">\n{s.body}\n</skill>' for s in skills if s)

        def check(report: dict[str, Any]) -> str | None:
            if not 1 <= len(report["rules"]) <= 10:
                return "Give 3 to 10 rules."
            strange = [n for n in report["skills_used"] if n.strip().lower() not in names]
            return f"skills_used may only name the skills you were given: {names}." if strange else None

        done = self.subagents.run(  # type: ignore[union-attr]  (the tool exists only with sub-agents)
            RESEARCHER, [{"type": "text", "text": f"{context}\n\n{material}"}], parent="research_craft",
            task=f"read {len(names)} skill(s): {', '.join(names)}", check=check,
        )
        kept_out = sum(len(s.body) for s in skills if s)
        return self._ok(
            {"brief": done.report["rules"], "warnings": done.report["warnings"], "skills_read": names,
             "kept_out_of_your_context": f"{kept_out} characters of skill text"},
            f"brief: {len(done.report['rules'])} rules from {len(names)} skill(s), {kept_out} chars kept out",
        )

    def _fit_narration(self, args: dict[str, Any]) -> ToolResult:
        plan, target = self._plan(), float(args["target_seconds"])
        if not 3 <= target <= 600:
            raise ToolError("target_seconds must be between 3 and 600.")
        if not any(s["narration"].strip() for s in plan["scenes"]):
            raise ToolError("The plan has no narration to fit.")
        before = self._estimate(plan)
        lines = "\n".join(
            f"Scene {s['scene']} (delivery: {s['delivery'] or '-'}): {s['narration'].strip() or '(silent)'}"
            for s in plan["scenes"]
        )
        note = args["note"].strip()
        text = (
            f"Language: {plan['language']}. Target: {target:g} s. The program measures the current narration at "
            f"{before:.1f} s.\n" + (f"The director's note: {note}\n" if note else "") + f"\nScenes:\n{lines}"
        )

        def check(report: dict[str, Any]) -> str | None:
            problem = self._narration_problem(plan, report["scenes"])
            if problem:
                return f"{problem} Send all scenes again."
            seconds = self._estimate({**plan, "scenes": self._with_narration(plan, report["scenes"])})
            if abs(seconds - target) / target <= FIT_TOLERANCE:
                return None
            change = "Shorten" if seconds > target else "Lengthen"
            return (
                f"The program measures your version at {seconds:.1f} s; the target is {target:g} s (within 5%). "
                f"{change} it by about {abs(seconds - target):.1f} s and send all scenes again."
            )

        done = self.subagents.run(  # type: ignore[union-attr]
            SCRIPT_FITTER, [{"type": "text", "text": text}], parent="fit_narration",
            task=f"fit {before:.1f} s of narration to {target:g} s", check=check,
        )
        problem = self._narration_problem(plan, done.report["scenes"])
        if problem:
            raise ToolError(f"The script fitter broke a boundary: {problem} Keep your narration or fit it yourself.")
        scenes = self._with_narration(plan, done.report["scenes"])
        seconds = self._estimate({**plan, "scenes": scenes})
        fits = abs(seconds - target) / target <= FIT_TOLERANCE
        return self._ok(
            {
                "narration": [{"scene": s["scene"], "narration": s["narration"]} for s in scenes],
                "measured_seconds": round(seconds, 1), "before_seconds": round(before, 1), "target_seconds": target,
                "fits": fits, "tries": done.attempts, "changes": done.report["changes"],
                "next": "The plan is not changed yet. If you agree, call save_plan with this narration and everything "
                "else unchanged." if fits else "It did not fit within 5% after the tries. Save it if it is close "
                "enough, or adjust the words yourself.",
            },
            f"{before:.1f}s → {seconds:.1f}s for {target:g}s ({done.attempts} tr{'y' if done.attempts == 1 else 'ies'})",
        )

    @staticmethod
    def _speakers(narration: str) -> list[str]:
        return [line.split(":", 1)[0].strip() for line in narration.splitlines() if line.strip().startswith("@")]

    def _narration_problem(self, plan: dict[str, Any], scenes: list[dict[str, Any]]) -> str | None:
        """The script fitter's boundaries, checked by the program."""
        wanted = [s["scene"] for s in plan["scenes"]]
        given = {s["scene"]: s["narration"] for s in scenes}
        if sorted(given) != sorted(wanted) or len(given) != len(scenes):
            return f"Return exactly the scenes {wanted}, once each."
        for s in plan["scenes"]:
            new = given[s["scene"]]
            if bool(s["narration"].strip()) != bool(new.strip()):
                return f"Scene {s['scene']} must stay {'spoken' if s['narration'].strip() else 'silent'}."
            if sorted(set(self._speakers(s["narration"]))) != sorted(set(self._speakers(new))):
                return f"Scene {s['scene']} must keep its speakers {self._speakers(s['narration']) or 'none (narrator only)'}."
        return None

    @staticmethod
    def _with_narration(plan: dict[str, Any], scenes: list[dict[str, Any]]) -> list[dict[str, Any]]:
        new = {s["scene"]: s["narration"].strip() for s in scenes}
        return [{**s, "narration": new.get(s["scene"], s["narration"])} for s in plan["scenes"]]

    def _save_plan(self, args: dict[str, Any]) -> ToolResult:
        scenes = args["scenes"]
        numbers = [s["scene"] for s in scenes]
        if not 1 <= len(scenes) <= MAX_SCENES:
            raise ToolError(f"A plan needs 1 to {MAX_SCENES} scenes, got {len(scenes)}.")
        if len(set(numbers)) != len(numbers) or min(numbers) < 1:
            raise ToolError(f"Scene numbers must be unique and 1 or higher, got {numbers}.")
        for s in scenes:
            if not 0 <= s["hold_seconds"] <= 6:
                raise ToolError(f"Scene {s['scene']}: hold_seconds must be between 0 and 6.")
            if not s["narration"].strip() and s["hold_seconds"] < 0.8:
                raise ToolError(f"Scene {s['scene']} is silent, so it needs hold_seconds of at least 0.8.")
            if s["narration"].strip() and s["hold_seconds"]:
                raise ToolError(
                    f"Scene {s['scene']} is spoken, so hold_seconds must be 0: it would leave dead air in the "
                    "narration. For a moment that needs to land, set dramatic_pause; to make the video longer, add words."
                )
            if s["narration"].strip() and len(s["delivery"].strip()) < 3:
                raise ToolError(f"Scene {s['scene']}: describe in `delivery` with which emotion this line is spoken.")
            for line in s["narration"].splitlines():
                if line.strip().startswith("@") and not SPEAKER_LINE.match(line.strip()):
                    raise ToolError(
                        f"Scene {s['scene']}: {line.strip()[:40]!r} is not a speaker line. Write '@name: words' "
                        "with a one-word name, or leave out the @."
                    )
            if s["narration"].strip() and not spoken(s["narration"]):
                raise ToolError(f"Scene {s['scene']} has only voice tags and no words. Add words or empty it.")
        for c in args["characters"]:
            if not re.fullmatch(r"\w{1,30}", c["name"]) or not c["description"].strip():
                raise ToolError(f"Character {c['name']!r}: use a one-word name and a description of visible traits.")
        total = sum(len(normalise(s["narration"])) for s in scenes)
        if total > MAX_NARRATION:
            raise ToolError(f"The narration has {total} characters; the limit is {MAX_NARRATION}. Shorten it.")
        dramatic = [s["scene"] for s in scenes if s.get("dramatic_pause")]
        if len(dramatic) > SOUND.max_dramatic_pauses:
            raise ToolError(
                f"{len(dramatic)} dramatic pauses ({dramatic}); at most {SOUND.max_dramatic_pauses} per video. Keep "
                "only the moments that need them."
            )
        before = self.job.plan
        with self.job.lock:
            self.job.state["plan"] = dict(args)
            self.job.save()
        seconds = self._estimate(args)
        payload = {
            "saved": True,
            "scenes": len(scenes),
            "estimated_seconds": round(seconds, 1),
            "estimate_note": "A rough guess. The recording gives the real length; do not tune the text to this number.",
            "scenes_without_picture": [n for n in numbers if str(n) not in self.job.state["images"]],
        }
        if self.job.speakers():
            payload["speakers"] = self.job.speakers()
            if not self.voice_provider.speaks_dialogue:
                payload["speakers_note"] = "The current voice service has one voice, so the narrator reads these lines."
        notes = []
        if self.job.state["voiceover"] and not self.job.voiceover_is_current():
            notes.append("Narration or delivery changed, so the existing voiceover no longer matches the plan.")
        if before and self.job.state["images"] and any(before[k] != args[k] for k in ("style", "characters", "aspect")):
            notes.append("Style, characters or aspect changed: existing pictures still have the old look.")
        if notes:
            payload["note"] = " ".join(notes)
        return self._ok(payload, f"{len(scenes)} scenes, about {seconds:.0f}s")

    @staticmethod
    def _estimate(plan: dict[str, Any]) -> float:
        """Planned length at speed 1.0, with the pauses that remain after pauses.py has shortened them.

        Speaker changes and audible tags take time too: the 2026-12-21 dialogue was planned at 39 s and ran 51 s.
        """
        scenes = plan["scenes"]
        lines = [line for s in scenes for line in narration_lines(s["narration"])]
        seconds = timing.estimate_lines(lines, plan["language"]) + sum(s["hold_seconds"] for s in scenes)
        return seconds + (SOUND.dramatic - SOUND.scene_change) * sum(1 for s in scenes if s.get("dramatic_pause"))

    def _get_project_status(self, args: dict[str, Any]) -> ToolResult:
        state, plan, totals = self.job.state, self.job.plan, self.ledger.totals()
        voice = state["voiceover"]
        payload = {
            "plan": plan,
            "pictures": {n: {"version": i["version"], "inspected": i["inspected"]} for n, i in state["images"].items()},
            "voiceover": voice and {
                "voice": voice["voice"], "cast": voice.get("cast") or {}, "speed": voice["speed"],
                "seconds": voice["seconds"], "matches_plan": self.job.voiceover_is_current(),
                "scene_times": voice["scene_times"],
            },
            "renders": [
                {"render_id": r["id"], "seconds": r["seconds"], "checked": bool(r["report"]), "sent": r["sent"]}
                for r in state["renders"]
            ],
            "music_tracks": list(self._music_tracks()),
            "images_left_this_run": self.settings.max_images_per_run - self.images_this_run,
            "credits": {
                "voice_is_paid": self.voice_provider.is_paid, "pictures_are_paid": self.image_provider.is_paid,
                "price_per_picture": self.image_provider.quote(plan["aspect"] if plan else "9:16"),
                "this_video": round(self.ledger.used_for(self.job.id), 2), "video_cap": self.ledger.video_cap,
                "lifetime_cap": totals.cap, "spent_or_held": round(totals.charged + totals.held, 2),
                "remaining": round(totals.remaining, 2),
            },
        }
        return self._ok(payload, "status read")

    def _start_new_project(self, args: dict[str, Any]) -> ToolResult:
        if not self.job.plan:  # what the agent wants is already true: not a failure, nothing to switch
            return self._ok(
                {"started": False, "already_new": True, "next": "This project is still empty, so it already is a new "
                 "project. Continue here."},
                "already a fresh project: continue here",
            )
        self.pause = NEW_PROJECT
        return self._ok({"started": True}, f"new project: {args['reason'][:80]}")

    # -- pictures -------------------------------------------------------------------------

    def _generate_image(self, args: dict[str, Any]) -> ToolResult:
        number, prompt = args["scene"], args["prompt"].strip()
        self._scene(number)
        reference = None
        if args["reference_scene"] is not None and self.image_provider.supports_reference:
            reference = self._image_path(args["reference_scene"])
        prompt = self._full_prompt(prompt, reference is not None)
        with self.job.lock:
            if self.images_this_run >= self.settings.max_images_per_run:
                raise ToolError(
                    f"The limit of {self.settings.max_images_per_run} pictures per run is reached. Work with what "
                    "you have, or tell the user what is missing."
                )
            self.images_this_run += 1
        made: Picture = self._buy(
            self.image_provider, self._picture_item(number),
            lambda submitted, **resume: self.image_provider.generate(
                prompt, self._plan()["aspect"], reference, submitted, **resume
            ),
        )
        try:
            with Image.open(io.BytesIO(made.data)) as opened:
                picture = opened.convert("RGB")
        except OSError:
            raise ToolError("The service returned a broken picture. Try again.") from None
        with self.job.lock:
            entry = self.job.state["images"].get(str(number))
            version = entry["version"] + 1 if entry else 1
            relative = f"images/scene{number:02d}_v{version}.jpg"
            picture.save(self.job.path(relative), "JPEG", quality=94)
            self.job.state["images"][str(number)] = {
                "file": relative, "version": version, "prompt": prompt, "inspected": False,
            }
            self.job.state["counters"]["images"] += 1
            self.job.save()
        return self._ok(
            {"scene": number, "version": version, "size": f"{picture.width}x{picture.height}"},
            f"scene {number} v{version} saved",
        )

    def _picture_item(self, number: int) -> Item:
        """What an approval for a picture covers: one picture, for this scene, as its next version."""
        entry, aspect = self.job.state["images"].get(str(number)), self._plan()["aspect"]
        version = entry["version"] + 1 if entry else 1
        fp = fingerprint(
            kind="picture", provider=self.image_provider.name, scene=number, version=version, aspect=aspect
        )
        return Item(fp, f"picture {number} v{version}", self.image_provider.quote(aspect))

    def _full_prompt(self, prompt: str, has_reference: bool) -> str:
        """Scene text first (image models weigh the beginning most), then the shared style."""
        plan = self._plan()
        known = {c["name"].lower(): c["description"].strip() for c in plan["characters"]}

        def describe(match: re.Match[str]) -> str:
            if match.group(1).lower() not in known:
                raise ToolError(f"[{match.group(1)}] is not a character of the plan. Known: {list(known) or 'none'}.")
            return known[match.group(1).lower()]

        text = re.sub(r"\[(\w+)\]", describe, prompt)
        if has_reference:
            text = f"{REFERENCE_NOTE} {text}"
        if plan["style"].strip():
            text += f"\n\nStyle: {plan['style'].strip()}"
        if not 20 <= len(text) <= MAX_PROMPT:
            raise ToolError(f"Prompt and style together have {len(text)} characters; use 20 to {MAX_PROMPT}.")
        return text

    def _inspect_images(self, args: dict[str, Any]) -> ToolResult:
        numbers = list(dict.fromkeys(args["scenes"]))
        if not numbers:
            raise ToolError("Pass at least one scene number.")
        items, measures = [], {}
        for n in numbers:
            with Image.open(self._image_path(n)) as opened:
                picture = opened.convert("RGB")
            grey = np.asarray(picture.convert("L").resize((128, 128)), dtype=np.float32)
            notes = []
            if grey.mean() < 35:
                notes.append("very dark")
            if grey.mean() > 225:
                notes.append("very bright")
            if grey.std() < 14:
                notes.append("almost no contrast, possibly blank")
            measures[str(n)] = {"brightness": round(float(grey.mean())), "contrast": round(float(grey.std())), "notes": notes}
            items.append((f"scene {n}", picture))
        sheet = f"checks/images_{int(time.time() * 1000)}.jpg"
        cell = {1: 640, 2: 480, 3: 360, 4: 360}.get(len(items), 270)  # fewer pictures, closer look
        contact_sheet(items, self.job.path(sheet), columns=4, cell=cell)
        payload: dict[str, Any] = {"measurements": measures}
        critic = self._picture_critic(numbers, measures, sheet) if self.subagents and self.settings.vision else None
        with self.job.lock:
            for n in numbers:
                self.job.state["images"][str(n)]["inspected"] = True
            self.job.save()
        if critic is not None:  # the pictures stayed in the critic's context; only its report comes back
            redo = [s["scene"] for s in critic["scenes"] if s["verdict"] == "redo"]
            payload["critic"] = critic
            payload["note"] = "This verdict comes from the picture critic, a sub-agent. It is advice: you decide."
            return self._ok(payload, f"critic: {len(critic['scenes']) - len(redo)} keep, {len(redo)} redo"
                            + (f" {redo}" if redo else ""))
        if not self.settings.vision:
            payload["note"] = "The current model cannot see pictures; judge by the measurements."
        return self._ok(payload, f"looked at scenes {numbers}", [sheet] if self.settings.vision else [])

    def _picture_critic(self, numbers: list[int], measures: dict[str, Any], sheet: str) -> dict[str, Any]:
        plan = self._plan()
        wanted = "\n".join(f"Scene {n}: {self._scene(n)['visual']}" for n in numbers)
        cast = "; ".join(f"{c['name']}: {c['description']}" for c in plan["characters"]) or "none"
        text = (
            f"Pictures on the sheet, labelled by scene: {numbers}.\nWhat each must show:\n{wanted}\n"
            f"Style for all pictures: {plan['style'].strip() or '-'}\nCharacters: {cast}\n"
            f"Measurements (brightness 0-255, contrast): {json.dumps(measures, ensure_ascii=False)}"
        )

        def check(report: dict[str, Any]) -> str | None:
            got = sorted(s["scene"] for s in report["scenes"])
            return None if got == sorted(numbers) else f"Report exactly the scenes {numbers}, one entry each."

        done = self.subagents.run(  # type: ignore[union-attr]
            PICTURE_CRITIC, [{"type": "text", "text": text}, image_block(self.job.path(sheet))],
            parent="inspect_images", task=f"judge {len(numbers)} picture(s): scenes {numbers}", check=check,
        )
        return done.report

    # -- voice --------------------------------------------------------------------------------

    def _voice_request(self, args: dict[str, Any]) -> VoiceRequest:
        plan = self._plan()
        segments = self.job.segments()
        if not segments:
            raise ToolError("The plan has no narration to record.")
        speed = round(float(args["speed"]), 2)
        native = self.voice_provider.native_speed
        low, high = SPEED_RANGE if native else STRETCH_RANGE
        if not low <= speed <= high:
            raise ToolError(
                f"speed must be between {low:g} and {high:g}."
                + ("" if native else " The program stretches the finished recording, and more than that sounds "
                   "artificial. Fix the length by changing the text instead.")
            )
        voices = {v.id: v for v in self.voice_provider.voices()}

        def check(voice_id: str) -> str:
            if voices[voice_id].language not in ("*", plan["language"]):
                fitting = [v.id for v in voices.values() if v.language in ("*", plan["language"])]
                raise ToolError(f"{voice_id} does not speak {plan['language']}. Use one of {fitting}.")
            return voice_id

        narrator = check(args["voice"])
        script = [tuple(line) for line in self.job.voice_lines()]
        cast: dict[str, str] = {}
        if self.voice_provider.speaks_dialogue:
            given = {c["speaker"].strip().lstrip("@").lower(): c["voice"] for c in args.get("cast") or []}
            speakers = self.job.speakers()
            missing = [s for s in speakers if s not in given]
            if missing:
                raise ToolError(
                    f"No voice for {', '.join(missing)}. Pass `cast` with a voice for every character who speaks: "
                    f"{speakers}."
                )
            cast = {s: check(given[s]) for s in speakers}
            narrator_speaks = any(who == NARRATOR for _, who, _ in script)
            taken = ([narrator] if narrator_speaks else []) + list(cast.values())
            if len(set(taken)) < len(taken):
                raise ToolError(
                    "Two speakers share a voice, so listeners cannot tell them apart. Give the narrator and every "
                    "character a different voice."
                )
        # A recording of plain narration keeps its old fingerprint, so nothing already paid for is bought again.
        plain = not cast and not any(VOICE_TAG.search(words) for _, _, words in script)
        extra = {} if plain else {"lines": script, "cast": cast}
        fp = fingerprint(
            provider=self.voice_provider.name, voice=narrator, segments=segments, deliveries=self.job.deliveries(),
            speed=speed if native else 1.0, **extra,
        )
        return VoiceRequest(segments, narrator, speed, fp, script, cast)

    def _voice_extras(self, request: VoiceRequest) -> dict[str, Any]:
        """What a voice service that acts out dialogue also receives: every line with its speaker and tags."""
        return {"script": request.script, "cast": request.cast} if self.voice_provider.speaks_dialogue else {}

    def _voice_quote(self, request: VoiceRequest) -> float | None:
        return self.voice_provider.quote(
            request.segments, request.voice, self.job.deliveries(), **self._voice_extras(request)
        )

    def _voice_names(self, request: VoiceRequest) -> str:
        label = {v.id: v.label.split(",")[0] for v in self.voice_provider.voices()}
        if not request.cast:
            return label[request.voice]
        parts = [f"{t('approval.narrator')} — {label[request.voice]}"] if any(w == NARRATOR for _, w, _ in request.script) else []
        return " · ".join(parts + [f"{who.capitalize()} — {label[v]}" for who, v in request.cast.items()])

    def _request_approval(self, args: dict[str, Any]) -> ToolResult:
        """One question for everything that costs credits. Text and prices come from the program, not the model."""
        pictures, wants_voice = args["pictures"], args["voice"] is not None
        if pictures and not self.image_provider.is_paid:
            raise ToolError("Pictures are free with the current service, so leave `pictures` empty.")
        if wants_voice and not self.voice_provider.is_paid:
            raise ToolError("The voice is free with the current service, so pass null.")
        if not pictures and not wants_voice:
            raise ToolError("Name the pictures or the voice that the user should approve.")
        for number in pictures:
            self._scene(number)
        items, lines = [self._picture_item(n) for n in pictures], []
        if pictures:
            prices = [item.quote for item in items]
            cost = "?" if None in prices else f"{sum(prices):g}"
            lines.append(t(
                "approval.pictures", count=len(pictures), scenes=", ".join(map(str, pictures)),
                service=self.image_provider.name, cost=cost,
            ))
        if wants_voice:
            request = self._voice_request(args)
            if self._recording(request.fingerprint):
                raise ToolError("This exact voiceover already exists and is paid for. Use it with generate_voiceover.")
            price = self._voice_quote(request)
            items.append(Item(request.fingerprint, f"voiceover {request.voice}", price))
            lines += [
                t("approval.voices" if request.cast else "approval.voice", names=self._voice_names(request),
                  service=self.voice_provider.name, cost="?" if price is None else f"{price:g}"),
                f"\n{t('approval.script')}\n{self.job.script()}\n",
            ]
        if self.ledger.approved_by_user(self.job.id):
            # The user approves once per video; a redo inside the same video is not asked again (user, 2026-12-23).
            approval = self.ledger.request_batch(self.job.id, self.job.chat_id, items, auto=True)
            what = " · ".join(
                ([t("approval.pictures", count=len(pictures), scenes=", ".join(map(str, pictures)),
                    service=self.image_provider.name, cost=f"{sum(i.quote for i in items[:len(pictures)]):g}")]
                 if pictures else [])
                + ([t("approval.voices" if request.cast else "approval.voice", names=self._voice_names(request),
                      service=self.voice_provider.name,
                      cost=f"{items[-1].quote:g}")] if wants_voice else [])
            )
            self.outbox.text(self.job.chat_id, "\n".join([
                t("approval.auto", what=what, credits=f"{approval.max_credits:g}"), self._budget_line(),
            ]))
            return self._ok(
                {"approved": True, "credits": approval.max_credits,
                 "next": "Approved automatically, because the user already approved this video. Make it now; do not "
                 "ask the user again."},
                f"approval {approval.id} auto-approved for {approval.max_credits:g} credits",
            )
        approval = self.ledger.request_batch(self.job.id, self.job.chat_id, items)
        self.outbox.approval(self.job.chat_id, approval.id, "\n".join([
            f"{t('approval.title')}\n\n{args['note'].strip()}\n", *lines,
            t("approval.total", credits=f"{approval.max_credits:g}"), self._budget_line(),
        ]))
        self.pause = WAITING_APPROVAL
        return self._ok(
            {"requested": True, "credits": approval.max_credits, "next": "The user's decision arrives as a message."},
            f"approval {approval.id} requested for {approval.max_credits:g} credits",
        )

    def _budget_line(self) -> str:
        return t(
            "budget", video=f"{self.ledger.used_for(self.job.id):g}", video_cap=f"{self.ledger.video_cap:g}",
            total=self.ledger.totals().line(),
        )

    def _generate_voiceover(self, args: dict[str, Any]) -> ToolResult:
        request = self._voice_request(args)
        segments, voice, speed, fp = request.segments, request.voice, request.speed, request.fingerprint
        existing = self.job.state["voiceover"]
        if (
            existing and existing["fingerprint"] == fp and existing["speed"] == speed
            and self.job.path(existing.get("untrimmed", existing["file"])).exists()
        ):
            existing = self._ensure_short_pauses()
            return self._ok(
                {"reused": True, "seconds": existing["seconds"], "scene_times": existing["scene_times"],
                 "pauses": existing["pauses"], **self._fit(existing["seconds"])},
                "existing voiceover reused",
            )
        native = self.voice_provider.native_speed
        speech = self._recording(fp)
        if speech is None:
            raw = self.job.path(f"audio/raw_{fp[:10]}.wav")
            speech = self._buy(
                self.voice_provider,
                Item(fp, "voiceover", self._voice_quote(request)),
                lambda submitted, **resume: self.voice_provider.synthesize(
                    segments, voice, speed if native else 1.0, raw, submitted, self.job.deliveries(),
                    **resume, **self._voice_extras(request),
                ),
            )
            if self.voice_provider.is_paid:
                self._keep_recording(fp, speech)
        relative = f"audio/voice_{fp[:10]}_{round(speed * 100)}.wav"
        tempo = 1.0 if native else speed
        self.ff.to_wav(speech.path, self.job.path(relative), tempo=tempo)
        seconds = self.ff.duration(self.job.path(relative))
        exact = speech.words and [timing.Word(w.text, w.start / tempo, w.end / tempo, w.scene) for w in speech.words]
        words, method = self._word_times(exact, segments, self.job.path(relative), seconds)
        times = timing.segment_times(segments, words)
        with self.job.lock:
            self.job.state["voiceover"] = {
                "file": relative, "seconds": round(seconds, 2), "voice": voice, "speed": speed, "fingerprint": fp,
                "segments": [list(s) for s in segments], "deliveries": self.job.deliveries(), "scene_times": times,
                "lines": [list(line) for line in request.script], "cast": request.cast,
                "timing": method,
                "words": [w.to_dict() for w in words],
            }
            self.job.save()
        short = self._ensure_short_pauses()
        return self._ok(
            {"reused": False, "seconds": short["seconds"], "scene_times": short["scene_times"], "pauses": short["pauses"],
             **self._fit(short["seconds"])},
            f"{short['seconds']:.1f}s voiceover ({method}), pauses: {seconds:.1f}s -> {short['seconds']:.1f}s",
        )

    def _fit(self, voice_seconds: float) -> dict[str, Any]:
        """The measured length against the user's target, so the agent never has to calculate it."""
        plan = self.job.plan or {}
        target = plan.get("target_seconds")
        if not target:
            return {}
        video = voice_seconds + sum(s.get("hold_seconds") or 0 for s in plan.get("scenes", []))
        ok = abs(video - target) <= SOUND.max_length_error * target
        return {
            "target_seconds": target, "video_seconds_about": round(video, 1), "length_ok": ok,
            "length_note": "Fits the target: keep this recording." if ok else (
                f"About {abs(video - target):.1f}s {'short' if video < target else 'long'} of the target. Fix it once: "
                + ("add one short sentence or a silent picture of 1 to 3 seconds." if video < target
                   else "remove one sentence.")
            ),
        }

    def _ensure_short_pauses(self) -> dict[str, Any]:
        """The mandatory pause step (pauses.py), whatever the agent asked for.

        It always starts from the untouched recording, so it can run again when the plan's dramatic
        pauses change, and older voiceovers are brought up to date before editing.
        """
        voice = self.job.state["voiceover"]
        dramatic = sorted(s["scene"] for s in self._plan()["scenes"] if s.get("dramatic_pause"))
        if voice.get("pauses", {}).get("dramatic") == dramatic and self.job.path(voice["file"]).exists():
            return voice
        source = voice.get("untrimmed", voice["file"])
        raw_words = captions.words_from_state(voice.get("untrimmed_words", voice["words"]))
        target = source[: -len(".wav")] + "_tight.wav"
        silences = self.ff.silences(self.job.path(source), SOUND.noise_db, SOUND.untouched_below)
        result = pauses.shorten(
            self.job.path(source), self.job.path(target), silences, raw_words, self._line_ends(voice, len(raw_words)),
            set(dramatic),
        )
        moved = pauses.move_words(raw_words, result)
        segments = [(int(n), text) for n, text in voice["segments"]]
        updated = {
            **voice, "file": target, "untrimmed": source, "untrimmed_words": [w.to_dict() for w in raw_words],
            "seconds": round(result.seconds_after, 2), "words": [w.to_dict() for w in moved],
            "scene_times": timing.segment_times(segments, moved),
            "pauses": {**result.report(), "dramatic": dramatic, "seconds_before": round(result.seconds_before, 2)},
        }
        with self.job.lock:
            self.job.state["voiceover"] = updated
            self.job.save()
        return updated

    @staticmethod
    def _line_ends(voice: dict[str, Any], word_count: int) -> set[int]:
        """Indexes of the words after which a speaker stops: a pause there is between sentences, not inside one."""
        ends, at = set(), -1
        for _, _, words in voice.get("lines") or []:
            at += len(VOICE_TAG.sub(" ", words).split())
            ends.add(at)
        return ends if at == word_count - 1 else set()

    def _recording(self, fp: str) -> Speech | None:
        """A paid recording of exactly this text, voice and emotion is never bought twice."""
        kept = self.job.state.get("recordings", {}).get(fp)
        if not kept or not self.job.path(kept["file"]).exists():
            return None
        return Speech(self.job.path(kept["file"]), captions.words_from_state(kept["words"]) or None)

    def _keep_recording(self, fp: str, speech: Speech) -> None:
        with self.job.lock:
            self.job.state.setdefault("recordings", {})[fp] = {
                "file": f"audio/{speech.path.name}", "words": [w.to_dict() for w in speech.words or []],
            }
            self.job.save()

    def _buy(self, provider: VoiceProvider | ImageProvider, item: Item, call: Callable[..., Any]) -> Any:
        """Every service call goes through here. Paid: hold -> call -> settle; anything unclear stays on hold.

        If the same purchase was sent before and only its result is missing, the result is collected
        instead (`resume`), without buying again.
        """
        if not provider.is_paid:
            return call(lambda external_id: None)
        resume = {}
        spend = self.ledger.open_spend(item.fingerprint) if provider.can_resume else None
        if spend and spend.external_id and spend.job_id == self.job.id:
            resume = {"resume": spend.external_id}
        else:
            spend = self.ledger.hold(self.job.id, item.fingerprint, item.quote, provider.name)
        try:
            made = call(lambda external_id: self.ledger.set_external_id(spend.id, external_id), **resume)
        except ProviderError as exc:
            if exc.finished:
                self.ledger.settle(spend.id)
                self._unreported = True
                raise ToolError(
                    f"{exc} Its price is counted as spent, to be safe. Change the prompt; a new attempt needs a new "
                    "approval."
                ) from None
            if exc.maybe_charged:
                self.ledger.mark_unknown(spend.id, str(exc))
                if provider.can_resume and self.ledger.open_spend(item.fingerprint).external_id:
                    raise ToolError(
                        f"{exc} It is already paid for. Call the same tool again with the same scene: the program then "
                        "collects the result without paying again."
                    ) from None
                raise ToolError(
                    f"{exc} It is not certain whether credits were charged, so they stay reserved and the request "
                    "will not be repeated. Tell the user."
                ) from None
            self.ledger.release(spend.id, str(exc))
            raise ToolError(f"{exc} Nothing was charged. A new attempt needs a new approval.") from None
        except BaseException as exc:
            self.ledger.mark_unknown(spend.id, type(exc).__name__)
            raise
        self.ledger.settle(spend.id, made.charged)
        self._unreported = True
        return made

    def _report_spending(self) -> None:
        """One message per step, not one per picture."""
        if not self._unreported:
            return
        self._unreported = False
        try:
            self.outbox.text(self.job.chat_id, t("spent", budget=self._budget_line()))
        except DeliveryError as exc:
            self.tracer.info(f"[{self.job.id}] spend notice failed: {exc}")

    def _word_times(
        self, exact: list[timing.Word] | None, segments: list[tuple[int, str]], audio: Path, seconds: float
    ) -> tuple[list[timing.Word], str]:
        if self.stt is not None:
            try:
                heard = self.stt.transcribe(audio, self._plan()["language"]).words
                aligned = timing.align_words(segments, heard, seconds)
                if aligned:
                    return aligned, "measured"
            except ProviderError as exc:
                self.tracer.info(f"[{self.job.id}] word timing without speech-to-text: {exc}")
        if exact:
            return exact, "sentence-exact"
        paused = timing.align_to_pauses(segments, self.ff.silences(audio), seconds)
        if paused:
            return paused, "from pauses"
        return timing.estimate_words(segments, seconds), "estimated"

    # -- editing --------------------------------------------------------------------------------

    def _render_video(self, args: dict[str, Any]) -> ToolResult:
        plan = self._plan()
        numbers = [s["scene"] for s in plan["scenes"]]
        given = [s["scene"] for s in args["scenes"]]
        if sorted(given) != sorted(numbers):
            raise ToolError(f"List every plan scene exactly once. Plan: {numbers}; you sent: {given}.")
        if not 0.2 <= args["transition_seconds"] <= 0.8:
            raise ToolError("transition_seconds must be between 0.2 and 0.8.")
        images = {n: self._image_path(n) for n in numbers}
        voice = self.job.state["voiceover"]
        if self.job.segments() and not self.job.voiceover_is_current():
            raise ToolError(
                "The voiceover does not match the plan's narration. Record it again, or restore the old narration."
                if voice else "There is no voiceover yet. Record it first, because scene lengths follow it."
            )
        held = [s["scene"] for s in plan["scenes"] if s["narration"].strip() and s["hold_seconds"]]
        if held:
            raise ToolError(
                f"Scenes {held} are spoken but have hold_seconds, which leaves dead air in the narration. Save the plan "
                "with hold_seconds 0 for them (dramatic_pause for a moment that must land); the voiceover stays valid."
            )
        narrated = bool(self.job.segments())
        if narrated:
            voice = self._ensure_short_pauses()  # never edit a recording with its original long pauses
        music = None
        if args["music"] is not None:
            music = self._music_tracks().get(args["music"])
            if music is None:
                raise ToolError(f"No such track. Available: {list(self._music_tracks()) or 'none, use null'}.")

        edits = {s["scene"]: s for s in args["scenes"]}
        clips = render.build_clips(
            plan["scenes"], images, edits, voice["scene_times"] if narrated else [], voice["seconds"] if narrated else 0.0
        )
        voice_words = captions.words_from_state(voice["words"]) if narrated else []
        clips = render.split_long_shots(clips, voice_words)
        words = render.retime_words(voice_words, clips) if narrated else []
        spec = render.EditSpec(
            args["caption_style"], args["caption_position"], args["color"], args["vignette"],
            args["transition_seconds"], music, args["music_level"],
        )
        render_id = f"r{len(self.job.state['renders']) + 1}"
        relative = f"renders/{render_id}.mp4"
        seconds = render.render(
            self.ff, clips, words, self.job.path(voice["file"]) if narrated else None, spec, self.job.size,
            self.settings.caption_font, self.job.path(f"renders/{render_id}_work"), self.job.path(relative),
        )
        table = [
            {"scene": c.scene, "start": round(c.start_s, 2), "seconds": round(c.seconds, 2),
             **({"closer_shot": True} if c.framing > 1 else {})}
            for c in clips
        ]
        work = f"renders/{render_id}_work"
        quiet = [(c.start_s, c.start_s + c.seconds) for c in clips
                 if not spoken(next(s for s in plan["scenes"] if s["scene"] == c.scene)["narration"])]
        checks = {
            "speech_track": f"{work}/voice.wav" if narrated else None, "quiet_spans": quiet,
            "clips": [[f"{work}/clip{i:02d}.mp4", round(c.start_s, 3), round(c.seconds, 3)] for i, c in enumerate(clips)],
            "has_sound": narrated or music is not None,
            "caption_problem": self._caption_problem(words) if narrated and args["caption_style"] != "none" else None,
            "other_problems": self._edit_problems(plan, voice, seconds) if narrated else [],
        }
        with self.job.lock:
            self.job.state["renders"].append({
                "id": render_id, "file": relative, "seconds": round(seconds, 3), "edit": args, "timeline": table,
                "report": None, "sent": False, "checks": checks,
                "pauses": voice.get("pauses") if narrated else None,
            })
            self.job.save()
        # The check runs by itself after every edit: a video that fails it can never be sent.
        checked = self._inspect_video({"render_id": render_id}, parent="render_video")
        report = json.loads(checked.content)
        payload: dict[str, Any] = {
            "render_id": render_id, "seconds": round(seconds, 2), "timeline": table, "passed": report["passed"],
            "failures": report["failures"],
        }
        for key in ("critic", "critic_error"):
            if key in report:
                payload[key] = report[key]
        critic_note = ""
        if "critic" in report:
            critic_note = " · critic: " + ("ready" if report["critic"]["ready"] else f"{len(report['critic']['problems'])} to fix")
        unseen = [n for n in numbers if not self.job.state["images"][str(n)]["inspected"]]
        if unseen:
            payload["note"] = f"You have not looked at the pictures of scenes {unseen} yet."
        if not report["passed"]:
            return ToolResult(
                "ERROR: The edit was made but failed the automatic check, so it cannot be sent. "
                + json.dumps(payload, ensure_ascii=False),
                is_error=True, short=f"ERROR {render_id} failed: {'; '.join(report['failures'])[:300]}",
                images=checked.images,
            )
        return ToolResult(
            json.dumps(payload, ensure_ascii=False),
            short=f"{render_id}: {seconds:.1f}s, {len(clips)} shots, checks passed{critic_note}", images=checked.images,
        )

    def _edit_problems(self, plan: dict[str, Any], voice: dict[str, Any], seconds: float) -> list[str]:
        """Checks that need the plan: no word lost in the pause step, and the length the plan promised."""
        problems = []
        kept = (voice.get("pauses") or {}).get("speech_kept", 1.0)
        if kept < SOUND.min_speech_kept:
            problems.append(
                f"the pause step removed sound, not only silence ({(1 - kept) * 100:.1f}% of the speech): a word may be "
                "cut. Tell the user; do not send this edit."
            )
        # Measured against the length the user asked for, not against the program's own estimate of the narration:
        # the estimate is a guess, and chasing it cost the 2026-12-23 clock video three recordings and an hour.
        target = plan.get("target_seconds")
        if target and abs(seconds - target) > SOUND.max_length_error * target:
            problems.append(
                f"length {seconds:.1f}s, but the user asked for {target:g}s (more than {SOUND.max_length_error:.0%} "
                "off). Add or remove a short sentence, or add a silent picture of 1 to 3 seconds if it is too short."
            )
        return problems

    def _caption_problem(self, words: Sequence[timing.Word]) -> str | None:
        """Captions must show exactly the words that are spoken."""
        heard = " ".join(text for _, text in self.job.segments()).split()
        shown = [w.text for w in words]
        if shown == heard:
            return None
        at = next((i for i, (a, b) in enumerate(zip(shown, heard)) if a != b), min(len(shown), len(heard)))
        moment = f" at {words[at].start:.2f}s" if at < len(words) else ""
        return (
            f"captions differ from the narration{moment}: word {at + 1} shows "
            f"{shown[at] if at < len(shown) else 'nothing'!r}, the voice says {heard[at] if at < len(heard) else 'nothing'!r}"
        )

    def _find_render(self, render_id: str | None) -> dict[str, Any]:
        for entry in self.job.state["renders"]:
            if entry["id"] == render_id:
                return entry
        raise ToolError(f"No render {render_id!r}. Existing: {[r['id'] for r in self.job.state['renders']]}.")

    def _inspect_video(self, args: dict[str, Any], parent: str = "inspect_video") -> ToolResult:
        entry = self._find_render(args["render_id"])
        times: list[float] = []
        for row in entry["timeline"]:
            times.append(row["start"] + row["seconds"] * 0.55)
        for row in entry["timeline"][1:]:
            times.append(row["start"] + entry["edit"]["transition_seconds"] / 2)
        sheet = f"checks/{entry['id']}_sheet.jpg"
        stored = entry.get("checks")
        checks = stored and render.CheckInput(
            speech_track=self.job.path(stored["speech_track"]) if stored["speech_track"] else None,
            quiet_spans=[tuple(q) for q in stored["quiet_spans"]],
            clips=[(self.job.path(p), start, length) for p, start, length in stored["clips"]],
            has_sound=stored["has_sound"], caption_problem=stored["caption_problem"],
            other_problems=stored.get("other_problems", []),
        )
        report = render.inspect(
            self.ff, self.job.path(entry["file"]), self.job.size, entry["seconds"], bool(self.job.segments()),
            sorted(times)[:30], self.job.path(f"checks/{entry['id']}"), self.job.path(sheet), checks or None,
        )
        with self.job.lock:
            entry["report"] = report
            self.job.save()
        verdict = "passed" if not report["failures"] else f"FAILED: {'; '.join(report['failures'])}"
        payload: dict[str, Any] = {"render_id": entry["id"], **report, "passed": not report["failures"]}
        images = [sheet] if self.settings.vision else []
        short = f"{entry['id']} {verdict}"
        if self.subagents and self.settings.vision:
            try:
                critic = self._video_critic(entry, report, sheet, parent)
            except SubAgentError as exc:  # the edit and its automatic check stand; the lead looks at the frames itself
                payload["critic_error"] = str(exc)
            else:
                payload["critic"], images = critic, []
                short += " · critic: " + ("ready" if critic["ready"] else f"{len(critic['problems'])} to fix")
        return self._ok(payload, short, images)

    def _video_critic(self, entry: dict[str, Any], report: dict[str, Any], sheet: str, parent: str) -> dict[str, Any]:
        automatic = "passed" if not report["failures"] else "FAILED: " + "; ".join(report["failures"])
        text = (
            f"Render {entry['id']}, {entry['seconds']} s. Timeline (scene, start, seconds): "
            f"{json.dumps(entry['timeline'], ensure_ascii=False)}\nAutomatic check: {automatic}\n"
            f"Full automatic report: {json.dumps(report, ensure_ascii=False, default=str)[:3000]}"
        )
        done = self.subagents.run(  # type: ignore[union-attr]
            VIDEO_CRITIC, [{"type": "text", "text": text}, image_block(self.job.path(sheet))],
            parent=parent, task=f"watch {entry['id']} ({entry['seconds']} s)",
        )
        return done.report

    # -- talking to the user ------------------------------------------------------------------------

    def _send_to_user(self, args: dict[str, Any]) -> ToolResult:
        kind, text, chat = args["kind"], args["text"].strip(), self.job.chat_id
        if kind == "text":
            if not text:
                raise ToolError("text is empty.")
            self.outbox.text(chat, text)
            return self._ok({"sent": True}, "text sent")
        if kind == "images":
            numbers = args["scenes"] or [s["scene"] for s in self._plan()["scenes"]]
            items = [(self._image_path(n), f"{n}") for n in numbers]
            self.outbox.images(chat, items)
            if text:
                self.outbox.text(chat, text)
            return self._ok({"sent": True, "scenes": numbers}, f"{len(items)} pictures sent")

        entry = self._find_render(args["render_id"])
        if not entry["report"]:
            raise ToolError(f"{entry['id']} has not been checked. Call inspect_video first.")
        if entry["report"]["failures"]:
            raise ToolError(f"{entry['id']} failed its check: {entry['report']['failures']}. Fix it and render again.")
        path = self.job.path(entry["file"])
        if path.stat().st_size > MAX_VIDEO_BYTES:
            raise ToolError("The video is larger than 48 MB, which Telegram refuses. Make it shorter.")
        self.outbox.video(chat, path, text, self.job.size, entry["seconds"])
        with self.job.lock:
            entry["sent"] = True
            self.job.save()
        return self._ok({"sent": True, "render_id": entry["id"]}, f"{entry['id']} delivered")

    def _ask_user(self, args: dict[str, Any]) -> ToolResult:
        question = args["question"].strip()
        if not question:
            raise ToolError("The question is empty.")
        self.outbox.text(self.job.chat_id, f"❓ {question}")
        self.pause = WAITING_USER
        return self._ok({"asked": True, "next": "The answer arrives as the user's next message."}, "question sent")
