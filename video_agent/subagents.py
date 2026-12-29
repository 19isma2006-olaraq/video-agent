"""Sub-agents: separate model calls with a clean context and a written brief.

The lead agent never talks to a sub-agent directly. It calls a tool (research_craft, fit_narration, inspect_images,
inspect_video) and that tool hands one piece of work to a sub-agent. The sub-agent sees only what the tool gives it,
has exactly one tool of its own (`report`, whose schema is the output contract), cannot call other tools or other
agents, and returns a short report. Heavy material (skill texts, pictures, frame sheets) stays in the sub-agent's
context, so the lead's conversation stays small. The lead decides what to do with the report.

Every brief states the four parts of a delegation contract: objective, output, sources and boundaries.
"""

from __future__ import annotations

import base64
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Protocol

from jsonschema import Draft202012Validator

from .config import Settings
from .jobs import Job

MAX_REPORT_ATTEMPTS = 2  # a sub-agent that does not deliver a valid report after this is reported as failed


class SubAgentError(Exception):
    """A sub-agent could not deliver a usable report. The message says what to try instead."""


class LLM(Protocol):
    def create(self, *, system: str, tools: list[dict], messages: list[dict]) -> Any: ...


@dataclass(frozen=True)
class Contract:
    """The written brief of one sub-agent: objective, output, sources, boundaries."""

    name: str  # machine name, used in events.jsonl and on the Mission Control page
    label: str  # what people read
    objective: str
    output: str  # in words; the exact shape is `schema`
    sources: str
    boundaries: str
    schema: dict[str, Any]
    attempts: int = MAX_REPORT_ATTEMPTS

    def system(self) -> str:
        return (
            f"You are the {self.label}, a sub-agent of a video director agent. You work in your own clean context: "
            "you see only the material below, and only your report goes back to the director, who decides what to do "
            "with it.\n\n"
            f"OBJECTIVE\n{self.objective}\n\n"
            f"OUTPUT\nCall the `report` tool exactly once, and write nothing else. {self.output}\n\n"
            f"SOURCES\n{self.sources}\n\n"
            f"BOUNDARIES\n{self.boundaries}"
        )

    def report_tool(self) -> dict[str, Any]:
        return {"name": "report", "description": f"Return your result. {self.output}", "strict": True,
                "input_schema": self.schema}


def _obj(properties: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


_TEXTS = {"type": "array", "items": {"type": "string"}}

RESEARCHER = Contract(
    name="researcher",
    label="Craft researcher",
    objective="Read the craft skills you are given and distil what matters for this one video into a short brief "
    "the director can follow while working.",
    output="`rules`: 3 to 10 concrete, checkable rules for this video, most important first. `warnings`: up to 3 "
    "mistakes the skills warn about that fit this video. `skills_used`: names of the skills you took rules from.",
    sources="Only the skill texts and the director's question below. You have no other tools and no internet.",
    boundaries="Do not write the story, the narration or picture prompts. Do not invent rules that are not in the "
    "skills. Never more than 10 rules. Name only options that the skills name.",
    schema=_obj({"rules": _TEXTS, "warnings": _TEXTS, "skills_used": _TEXTS}),
)

SCRIPT_FITTER = Contract(
    name="script_fitter",
    label="Script fitter",
    objective="Rewrite the narration so that the recording fits the target length, keeping the story, the emotion "
    "and the strongest lines.",
    output="`scenes`: every scene with its new `narration`. `changes`: one sentence on what you shortened or added.",
    sources="The scenes below with their narration and delivery, the target length and, after each attempt, the "
    "program's measurement of your version. The program measures: never count characters or calculate seconds "
    "yourself.",
    boundaries="Keep every scene number and the order. Keep the language. Keep each '@name:' speaker prefix and every "
    "[tag]; change only the words. A silent scene stays empty and a spoken scene stays spoken. Do not touch "
    "pictures, style or characters, and do not add or remove scenes.",
    schema=_obj({
        "scenes": {"type": "array", "items": _obj({"scene": {"type": "integer"}, "narration": {"type": "string"}})},
        "changes": {"type": "string"},
    }),
    attempts=3,  # each try is measured by the program and the number goes back to the fitter
)

PICTURE_CRITIC = Contract(
    name="picture_critic",
    label="Picture critic",
    objective="Judge whether each scene picture shows what the plan asks for, and whether all pictures look like one "
    "film.",
    output="`scenes`: one entry per scene on the sheet: `verdict` keep or redo, `problem` (empty for keep) and "
    "`prompt_fix`, a short English change for the picture prompt (empty for keep). `consistent`: whether the "
    "pictures share one style and the same characters. `summary`: one sentence.",
    sources="One numbered contact sheet of the pictures, the plan's visual line for each scene, the style text, the "
    "characters and simple brightness and contrast measurements.",
    boundaries="You only advise: do not plan, do not write narration and do not decide to spend credits. Mark redo "
    "only for a real fault: wrong subject, broken anatomy, stray lettering, a style break, a character who does not "
    "match, or unusable light. Taste alone is not a fault.",
    schema=_obj({
        "scenes": {"type": "array", "items": _obj({
            "scene": {"type": "integer"}, "verdict": {"type": "string", "enum": ["keep", "redo"]},
            "problem": {"type": "string"}, "prompt_fix": {"type": "string"},
        })},
        "consistent": {"type": "boolean"},
        "summary": {"type": "string"},
    }),
)

VIDEO_CRITIC = Contract(
    name="video_critic",
    label="Video critic",
    objective="Watch the frame sheet of a finished edit and say whether it is ready for the viewer.",
    output="`ready`: true if you see nothing that must be fixed. `problems`: up to 5, each with `where` (scene or "
    "transition), `issue` and `fix` (an edit the director can make). `summary`: one sentence.",
    sources="A sheet of frames from every scene and transition, the timeline (scene, start, seconds) and the "
    "program's automatic check report (silence, loudness, sync, frozen or black pictures, captions).",
    boundaries="You only advise; the automatic check alone decides whether the video may be sent. Judge what the "
    "frames show: ghosting, a jarring cut, unreadable captions, a picture that does not fit the words. Do not invent "
    "sound problems you cannot see, and do not repeat passed automatic checks as problems.",
    schema=_obj({
        "ready": {"type": "boolean"},
        "problems": {"type": "array", "items": _obj({
            "where": {"type": "string"}, "issue": {"type": "string"}, "fix": {"type": "string"},
        })},
        "summary": {"type": "string"},
    }),
)

CONTRACTS = (RESEARCHER, SCRIPT_FITTER, PICTURE_CRITIC, VIDEO_CRITIC)


def image_block(path: Path) -> dict[str, Any]:
    data = base64.standard_b64encode(path.read_bytes()).decode()
    return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": data}}


def _block(block: Any) -> dict[str, Any]:
    if isinstance(block, dict):
        return block
    return block.to_dict() if hasattr(block, "to_dict") else dict(vars(block))


@dataclass
class Delegation:
    """What one sub-agent run produced."""

    report: dict[str, Any]
    attempts: int
    usd: float
    tokens_in: int
    problem: str | None = None  # set when the program's own check still disagreed after the last attempt


class SubAgents:
    """Runs sub-agents for one job and records each run for Mission Control."""

    def __init__(self, llm: LLM, settings: Settings, job: Job) -> None:
        self.llm = llm
        self.settings = settings
        self.job = job
        self._unbilled = 0.0  # cost the agent loop has not yet added to the run's budget

    def drain_usd(self) -> float:
        spent, self._unbilled = self._unbilled, 0.0
        return spent

    def run(
        self, contract: Contract, content: list[dict[str, Any]], *, parent: str, task: str,
        check: Callable[[dict[str, Any]], str | None] | None = None,
    ) -> Delegation:
        """One delegation. `check` is the program's own test of a report; its message goes back to the sub-agent.

        A report that fails the schema is never returned. A report that only fails `check` is returned after the last
        attempt, with `problem` set, so the lead can decide.
        """
        run_id = uuid.uuid4().hex[:8]
        started = time.monotonic()
        validator = Draft202012Validator(contract.schema)
        messages: list[dict[str, Any]] = [{"role": "user", "content": content}]
        usd, tokens_in, tokens_out = 0.0, 0, 0
        best: dict[str, Any] | None = None
        problem: str | None = "no report"
        self.job.event("subagent_start", id=run_id, name=contract.name, label=contract.label, parent=parent, task=task)
        attempt = 0
        try:
            for attempt in range(1, contract.attempts + 1):
                response = self.llm.create(system=contract.system(), tools=[contract.report_tool()], messages=messages)
                usage = getattr(response, "usage", None)
                usd += self.settings.llm_cost(usage)
                tokens_in += int(getattr(usage, "input_tokens", 0) or 0)
                tokens_out += int(getattr(usage, "output_tokens", 0) or 0)
                blocks = [_block(b) for b in getattr(response, "content", None) or []]
                calls = [b for b in blocks if b.get("type") == "tool_use" and b.get("name") == "report"]
                if getattr(response, "stop_reason", None) == "refusal":
                    problem = "the model declined"
                    break
                if not calls:
                    problem = "it answered without calling report"
                    note = "You must answer by calling the `report` tool once. Do it now."
                    messages += [{"role": "assistant", "content": blocks or [{"type": "text", "text": "(empty)"}]},
                                 {"role": "user", "content": [{"type": "text", "text": note}]}]
                    continue
                report = calls[0].get("input") or {}
                wrong = next(iter(validator.iter_errors(report)), None)
                if wrong is not None:
                    problem = f"its report did not match the contract ({wrong.message[:160]})"
                    feedback = f"ERROR: {problem}. Call report again with the exact shape."
                else:
                    best = report
                    problem = check(report) if check else None
                    if problem is None:
                        break
                    feedback = f"ERROR: {problem}"
                messages += [{"role": "assistant", "content": blocks},
                             {"role": "user", "content": [{"type": "tool_result", "tool_use_id": calls[0]["id"],
                                                           "content": feedback, "is_error": True}]}]
        except Exception as exc:  # the model service failed: the lead gets an error it can react to
            problem = f"its model call failed ({type(exc).__name__}: {str(exc)[:160]})"
            best = None
        finally:
            self._bill(usd)
            ok = best is not None
            self.job.event(
                "subagent_end", id=run_id, name=contract.name, label=contract.label, parent=parent, ok=ok,
                attempts=attempt, seconds=round(time.monotonic() - started, 2), usd=round(usd, 6),
                tokens_in=tokens_in, tokens_out=tokens_out,
                summary=_summary(contract, best) if ok else f"failed: {problem}",
                **({"note": problem} if ok and problem else {}),
            )
        if best is None:
            raise SubAgentError(
                f"The {contract.label} could not finish: {problem}. Nothing was changed. Try once more, or decide "
                "without its report."
            )
        return Delegation(best, attempt, usd, tokens_in, problem)

    def _bill(self, usd: float) -> None:
        self._unbilled += usd
        with self.job.lock:
            counters = self.job.state["counters"]
            counters["llm_usd"] = round(counters["llm_usd"] + usd, 6)
            counters["subagent_runs"] = counters.get("subagent_runs", 0) + 1
            counters["subagent_usd"] = round(counters.get("subagent_usd", 0.0) + usd, 6)
            self.job.save()


def _summary(contract: Contract, report: dict[str, Any]) -> str:
    """One line for the live page."""
    if contract is PICTURE_CRITIC:
        redo = [s["scene"] for s in report["scenes"] if s["verdict"] == "redo"]
        keep = len(report["scenes"]) - len(redo)
        return f"{keep} keep, {len(redo)} redo{f' {redo}' if redo else ''}" + ("" if report["consistent"] else " · style differs")
    if contract is VIDEO_CRITIC:
        return "ready" if report["ready"] else f"{len(report['problems'])} problem(s): {report['summary'][:140]}"
    if contract is RESEARCHER:
        return f"{len(report['rules'])} rules from {', '.join(report['skills_used'])[:120]}"
    if contract is SCRIPT_FITTER:
        return report["changes"][:200]
    return ""
