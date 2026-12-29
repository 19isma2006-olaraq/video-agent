"""Sub-agents: clean context, a written contract, a validated report, and a record on the live page."""

from __future__ import annotations

import copy
import json
from typing import Any, Callable

from video_agent.mission import read_events
from video_agent.prompts import build_system_prompt
from video_agent.providers.mock import MockImages
from video_agent.skills import SkillLibrary
from video_agent.subagents import CONTRACTS
from video_agent.tools import ToolExecutor

from .conftest import CHAT, VOICE, FakeVoice, ScriptedLLM, image_args, plan_args, render_args, response, text, tool_use


class HelperLLM:
    """The sub-agents' model: plays prepared reports and records every request in full."""

    def __init__(self, replies: list[Any] | Callable[[dict[str, Any]], Any]) -> None:
        self.replies = replies
        self.requests: list[dict[str, Any]] = []

    def create(self, *, system: str, tools: list[dict], messages: list[dict]) -> Any:
        request = {"system": system, "tools": tools, "messages": copy.deepcopy(messages)}
        self.requests.append(request)
        if callable(self.replies):
            return self.replies(request)
        if not self.replies:
            raise AssertionError("HelperLLM ran out of replies")
        return self.replies.pop(0)


def report(payload: dict[str, Any], output_tokens: int = 20) -> Any:
    return response(tool_use("report", payload, id="rep"), output_tokens=output_tokens)


def keep_all(*scenes: int, redo: tuple[int, ...] = ()) -> dict[str, Any]:
    return {
        "scenes": [
            {"scene": n, "verdict": "redo" if n in redo else "keep", "problem": "wrong subject" if n in redo else "",
             "prompt_fix": "show the lighthouse keeper" if n in redo else ""}
            for n in scenes
        ],
        "consistent": True, "summary": "One film.",
    }


def body(result: Any) -> dict[str, Any]:
    assert not result.is_error, result.content
    return json.loads(result.content)


def ready_project(ex: ToolExecutor) -> None:
    body(ex.execute("save_plan", plan_args()))
    ex.execute_all([("generate_image", image_args(n)) for n in (1, 2, 3)])


def kinds(ex: ToolExecutor, kind: str) -> list[dict[str, Any]]:
    return [e for e in read_events(ex.job) if e["kind"] == kind]


def test_every_brief_states_the_four_parts_of_a_delegation_contract() -> None:
    assert len(CONTRACTS) == 4
    for contract in CONTRACTS:
        brief = contract.system()
        for part in ("OBJECTIVE\n", "OUTPUT\n", "SOURCES\n", "BOUNDARIES\n"):
            assert part in brief, (contract.name, part)
        assert contract.report_tool()["input_schema"] is contract.schema


def test_sub_agent_tools_exist_only_when_there_is_a_model_for_them(make_executor) -> None:
    plain = {t["name"] for t in make_executor().schemas}
    helped = {t["name"] for t in make_executor(helpers=HelperLLM([])).schemas}
    assert {"research_craft", "fit_narration"} & plain == set()
    assert helped - plain == {"research_craft", "fit_narration"}


def test_the_lead_is_told_about_sub_agents_only_when_they_exist(settings) -> None:
    skills = SkillLibrary(settings.skills_dir)
    assert "# Sub-agents" in build_system_prompt(settings, skills, FakeVoice(), MockImages(), helpers=True)
    assert "# Sub-agents" not in build_system_prompt(settings, skills, FakeVoice(), MockImages())


def test_picture_critic_sees_the_pictures_and_the_lead_only_its_report(make_executor) -> None:
    helper = HelperLLM([report(keep_all(1, 2, 3, redo=(2,)))])
    ex = make_executor(helpers=helper)
    ready_project(ex)
    result = ex.execute("inspect_images", {"scenes": [1, 2, 3]})
    payload = body(result)
    assert result.images == []  # no picture enters the lead's conversation
    assert [s["verdict"] for s in payload["critic"]["scenes"]] == ["keep", "redo", "keep"]
    assert result.short == "critic: 2 keep, 1 redo [2]"
    (request,) = helper.requests
    assert len(request["messages"]) == 1  # a clean context: no history of the lead
    content = request["messages"][0]["content"]
    assert content[1]["type"] == "image" and content[1]["source"]["type"] == "base64"
    assert "Scene 2: picture 2" in content[0]["text"] and "Picture critic" in request["system"]
    assert [t["name"] for t in request["tools"]] == ["report"]  # it cannot call tools or other agents
    assert all(ex.job.state["images"][n]["inspected"] for n in ("1", "2", "3"))


def test_each_sub_agent_run_is_recorded_inside_the_tool_call_that_started_it(make_executor) -> None:
    ex = make_executor(helpers=HelperLLM([report(keep_all(1))]))
    ready_project(ex)
    ex.execute("inspect_images", {"scenes": [1]})
    order = [(e["kind"], e.get("name")) for e in read_events(ex.job) if e.get("name") in ("inspect_images", "picture_critic")]
    assert order == [("tool_start", "inspect_images"), ("subagent_start", "picture_critic"),
                     ("subagent_end", "picture_critic"), ("tool_end", "inspect_images")]
    (end,) = kinds(ex, "subagent_end")
    assert end["ok"] and end["parent"] == "inspect_images" and end["attempts"] == 1
    assert end["tokens_in"] == 100 and end["summary"] == "1 keep, 0 redo"


def test_sub_agent_cost_counts_for_the_project_and_the_run(make_executor) -> None:
    ex = make_executor(helpers=HelperLLM([report(keep_all(1), output_tokens=5000)]))
    ready_project(ex)
    before = ex.job.state["counters"]["llm_usd"]
    ex.execute("inspect_images", {"scenes": [1]})
    spent = ex.drain_subagent_usd()
    assert spent > 0 and ex.drain_subagent_usd() == 0.0
    assert abs(ex.job.state["counters"]["llm_usd"] - before - spent) < 1e-6
    assert ex.job.state["counters"]["subagent_runs"] == 1


def test_a_report_in_the_wrong_shape_is_sent_back_once(make_executor) -> None:
    helper = HelperLLM([report({"scenes": []}), report(keep_all(1))])
    ex = make_executor(helpers=helper)
    ready_project(ex)
    body(ex.execute("inspect_images", {"scenes": [1]}))
    second = helper.requests[1]["messages"]
    assert second[-1]["content"][0]["type"] == "tool_result"
    assert "did not match the contract" in second[-1]["content"][0]["content"]
    assert kinds(ex, "subagent_end")[0]["attempts"] == 2


def test_a_sub_agent_that_fails_is_an_error_the_lead_can_react_to(make_executor) -> None:
    ex = make_executor(helpers=HelperLLM([response(text("Looks fine.")), response(text("All good."))]))
    ready_project(ex)
    result = ex.execute("inspect_images", {"scenes": [1]})
    assert result.is_error and "Picture critic could not finish" in result.content
    assert kinds(ex, "tool_end")[-1]["failure"] == "service"
    assert not kinds(ex, "subagent_end")[0]["ok"]
    assert not ex.job.state["images"]["1"]["inspected"]


def test_script_fitter_is_measured_by_the_program_and_changes_nothing_itself(make_executor) -> None:
    long_lines = ("Fırtına gece boyunca köprüyü yıktı ve köyü karanlıkta bıraktı.",
                  "Ama yaşlı bekçinin ışığı bir an bile sönmedi, saatlerce yandı.",
                  "Sabah olduğunda kırk denizci sağ salim eve döndü.")
    short_lines = ("Fırtına köprüyü yıktı.", "Ama ışık sönmedi.", "Kırk denizci döndü.")
    ex = make_executor(helpers=None)
    body(ex.execute("save_plan", plan_args(lines=short_lines)))
    target = round(ToolExecutor._estimate(ex.job.plan), 1)
    scenes = lambda lines: {"scenes": [{"scene": i, "narration": t} for i, t in enumerate(lines, 1)], "changes": "cut"}
    helper = HelperLLM([report(scenes(long_lines)), report(scenes(short_lines))])
    ex = make_executor(helpers=helper)
    body(ex.execute("save_plan", plan_args(lines=long_lines)))
    payload = body(ex.execute("fit_narration", {"target_seconds": target, "note": ""}))
    assert payload["fits"] and payload["tries"] == 2
    assert [s["narration"] for s in payload["narration"]] == list(short_lines)
    feedback = helper.requests[1]["messages"][-1]["content"][0]["content"]
    assert "The program measures your version" in feedback and "Shorten" in feedback
    assert [s["narration"] for s in ex.job.plan["scenes"]] == list(long_lines)  # the lead decides what to save


def test_script_fitter_may_not_silence_a_spoken_scene(make_executor) -> None:
    broken = {"scenes": [{"scene": 1, "narration": "Fırtına."}, {"scene": 2, "narration": ""},
                         {"scene": 3, "narration": "Döndüler."}], "changes": "cut"}
    helper = HelperLLM([report(broken) for _ in range(3)])
    ex = make_executor(helpers=helper)
    body(ex.execute("save_plan", plan_args()))
    result = ex.execute("fit_narration", {"target_seconds": 4, "note": ""})
    assert result.is_error and "Scene 2 must stay spoken" in result.content
    assert len(helper.requests) == 3


def test_craft_researcher_keeps_skill_texts_out_of_the_lead_context(make_executor, settings) -> None:
    pacing = SkillLibrary(settings.skills_dir).get("pacing")
    helper = HelperLLM([report({"rules": ["Cut every 2 to 5 seconds."], "warnings": [], "skills_used": ["pacing"]})])
    ex = make_executor(helpers=helper)
    refused = ex.execute("research_craft", {"skills": ["no-such-skill"], "question": "?"})
    assert refused.is_error and not helper.requests  # checked before any model is asked
    result = ex.execute("research_craft", {"skills": ["pacing", "story-hook"], "question": "A 25 s story."})
    payload = body(result)
    assert payload["brief"] == ["Cut every 2 to 5 seconds."]
    assert pacing.body in helper.requests[0]["messages"][0]["content"][0]["text"]
    assert pacing.body not in result.content


def test_video_critic_watches_every_render_and_its_failure_never_undoes_the_edit(make_executor) -> None:
    critic = {"ready": False, "problems": [{"where": "scene 2 → 3", "issue": "ghosting", "fix": "use a cut"}],
              "summary": "One transition ghosts."}
    ex = make_executor(helpers=HelperLLM([report(critic)]))
    ready_project(ex)
    body(ex.execute("generate_voiceover", VOICE))
    rendered = ex.execute("render_video", render_args())
    made = body(rendered)
    assert made["passed"] and made["critic"]["problems"][0]["fix"] == "use a cut"
    assert rendered.images == [] and rendered.short.endswith("critic: 1 to fix")
    assert kinds(ex, "subagent_end")[0]["parent"] == "render_video"

    ex.subagents.llm = HelperLLM([response(text("?")), response(text("?"))])  # the critic now fails
    again = ex.execute("inspect_video", {"render_id": made["render_id"]})
    payload = body(again)
    assert payload["passed"] and "Video critic could not finish" in payload["critic_error"]
    assert len(again.images) == 1  # the lead can still look at the frames itself


def test_sub_agent_cost_can_stop_the_run(make_studio, outbox) -> None:
    lead = ScriptedLLM([
        response(tool_use("save_plan", plan_args())),
        response(*[tool_use("generate_image", image_args(n), id=f"g{n}") for n in (1, 2, 3)]),
        response(tool_use("inspect_images", {"scenes": [1, 2, 3]})),
        response(text("Hazırdır.")),
    ])
    helper = HelperLLM([report(keep_all(1, 2, 3), output_tokens=20000)])
    studio = make_studio(lead, helpers=helper, max_usd_per_run=0.002)
    studio.on_text(CHAT, "Deniz feneri videosu")
    job = studio.jobs.current(CHAT)
    assert read_events(job)[-1]["reason"] == "max_usd"
    assert len(lead.responses) == 1  # the fourth turn never happened
