"""The agent loop.

Send the conversation to the model, run whatever tools it asks for, feed the results back,
repeat until it stops asking, pauses for the user, or reaches a limit. Nothing here knows
what a "video" is or which tool comes next: the model decides the path from what it sees.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

from .config import Settings
from .jobs import DONE, RUNNING, STOPPED, Job, image_ref
from .prompts import program_note
from .tools import NEW_PROJECT, ToolExecutor, ToolResult
from .trace import Tracer

CUT_OFF = "ERROR: Not executed, because your message was cut off at the length limit. Make fewer or shorter calls."
# A reply that is all thinking and hits the length limit used to stop the run and ask the user to type "continue"
# (three times in a row on 2026-12-23). The loop now hands that back to the model itself, a few times at most.
THOUGHT_CUT_OFF = (
    "Your last reply was cut off at the length limit before you acted: it was all thinking. Do not calculate or "
    "count by hand, because the tools measure lengths and prices for you. Decide briefly and call the next tool now."
)
MAX_CUT_OFFS = 3


class LLM(Protocol):
    def create(self, *, system: str, tools: list[dict], messages: list[dict]) -> Any: ...


@dataclass
class RunOutcome:
    """`status` is set by the loop from facts, never taken from the model's words."""

    status: str = DONE  # done | waiting_approval | waiting_user | new_project | stopped
    reason: str = ""  # why it stopped, for status "stopped"
    final_text: str = ""
    turns: int = 0
    usd: float = 0.0
    tool_path: list[str] = field(default_factory=list)


def block_dict(block: Any) -> dict[str, Any]:
    """A response block as plain JSON, unchanged, so it can be stored and sent back."""
    if isinstance(block, dict):
        return block
    return block.to_dict() if hasattr(block, "to_dict") else dict(vars(block))


def _texts(content: list[dict[str, Any]], kind: str, key: str) -> str:
    return "\n".join(b.get(key) or "" for b in content if b.get("type") == kind).strip()


def repair_open_turn(job: Job) -> None:
    """After a crash between a tool call and its result, every call still needs an answer."""
    if not job.messages or job.messages[-1]["role"] != "assistant":
        return
    open_calls = [b for b in job.messages[-1]["content"] if b.get("type") == "tool_use"]
    if open_calls:
        job.add_user_blocks([
            {
                "type": "tool_result", "tool_use_id": b["id"], "is_error": True,
                "content": "ERROR: The program restarted before this finished. Check get_project_status first.",
            }
            for b in open_calls
        ])


def run_agent(
    job: Job,
    llm: LLM,
    executor: ToolExecutor,
    system: str,
    settings: Settings,
    tracer: Tracer,
    cancelled: Callable[[], bool] = lambda: False,
    clock: Callable[[], float] = time.monotonic,
) -> RunOutcome:
    """Run until the model is finished or something stops it. The job must end with a user turn."""
    outcome = RunOutcome()
    started = clock()
    cut_offs = 0
    job.set_status(RUNNING)

    job.event("run_start", max_turns=settings.max_turns, max_usd=settings.max_usd_per_run)

    def stop(reason: str) -> RunOutcome:
        outcome.status, outcome.reason = STOPPED, reason
        tracer.info(f"[{job.id}] STOP after {outcome.turns} turns: {reason}")
        job.set_status(STOPPED)
        job.event("run_end", status=STOPPED, reason=reason, turns=outcome.turns, usd=round(outcome.usd, 5))
        return outcome

    while True:
        if cancelled():
            return stop("cancelled")
        if outcome.turns >= settings.max_turns:
            return stop("max_turns")
        if outcome.usd >= settings.max_usd_per_run:
            return stop("max_usd")
        if clock() - started > settings.max_run_seconds:
            return stop("max_time")

        job.event("model_start", turn=outcome.turns + 1)
        asked = clock()
        response = llm.create(system=system, tools=executor.schemas, messages=job.api_messages())
        outcome.turns += 1
        outcome.usd += settings.llm_cost(getattr(response, "usage", None))
        with job.lock:
            job.state["counters"]["turns"] += 1
            job.state["counters"]["llm_usd"] = round(
                job.state["counters"]["llm_usd"] + settings.llm_cost(getattr(response, "usage", None)), 6
            )
        stop_reason = getattr(response, "stop_reason", None)
        content = [block_dict(b) for b in getattr(response, "content", None) or []]
        content = [b for b in content if not (b.get("type") == "text" and not (b.get("text") or "").strip())]
        if stop_reason == "refusal":
            job.save()
            return stop("refusal")
        calls = [b for b in content if b.get("type") == "tool_use"]
        job.event(
            "model_end", turn=outcome.turns, seconds=round(clock() - asked, 2), usd=round(outcome.usd, 5),
            thought=(_texts(content, "thinking", "thinking") or _texts(content, "text", "text"))[:600],
            calls=[b["name"] for b in calls],
        )
        if not content or (not calls and stop_reason == "end_turn" and not _texts(content, "text", "text")):
            job.save()
            return stop("empty_response")  # nothing said, nothing done: never report that as success

        job.add_assistant(content)  # append-only: thinking blocks go back unchanged
        if not calls:
            if stop_reason == "pause_turn":
                continue
            if stop_reason == "max_tokens":
                cut_offs += 1
                if cut_offs > MAX_CUT_OFFS:
                    return stop("max_tokens")
                job.add_user_blocks([{"type": "text", "text": program_note(THOUGHT_CUT_OFF)}])
                continue
            outcome.final_text = _texts(content, "text", "text")
            tracer.final(job.id, outcome.turns, outcome.final_text)
            job.set_status(DONE)
            job.event("run_end", status=DONE, turns=outcome.turns, usd=round(outcome.usd, 5))
            return outcome

        if stop_reason == "max_tokens":  # the last call may be cut off, so none of them is trusted
            results = [ToolResult(CUT_OFF, is_error=True, short="not executed: cut off") for _ in calls]
        else:
            results = executor.execute_all([(b["name"], b.get("input") or {}) for b in calls])
        outcome.usd += executor.drain_subagent_usd()  # sub-agents spend from the same per-run limit
        thought =_texts(content, "thinking", "thinking") or _texts(content, "text", "text")
        tracer.turn(
            job.id, outcome.turns, thought,
            [(b["name"], b.get("input") or {}, r.short) for b, r in zip(calls, results)],
        )
        outcome.tool_path += [b["name"] for b in calls]

        blocks: list[dict[str, Any]] = [
            {"type": "tool_result", "tool_use_id": b["id"], "content": r.content, "is_error": r.is_error}
            for b, r in zip(calls, results)
        ]
        # Pictures follow as normal user blocks: every provider that can see accepts them there.
        for call, result in zip(calls, results):
            for path in result.images:
                blocks += [
                    {"type": "text", "text": program_note(f"Picture returned by {call['name']}:")}, image_ref(path)
                ]
        left = settings.max_turns - outcome.turns
        if left == 5:
            blocks.append({"type": "text", "text": program_note("5 turns left in this run. Wrap up now.")})
        job.add_user_blocks(blocks)

        if executor.pause:
            outcome.status = executor.pause
            tracer.info(f"[{job.id}] PAUSE: {executor.pause}")
            job.event("run_end", status=executor.pause, turns=outcome.turns, usd=round(outcome.usd, 5))
            if executor.pause != NEW_PROJECT:
                job.set_status(executor.pause)
            return outcome
