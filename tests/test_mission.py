"""Mission Control: every step is recorded, and the page's data says what happened and what failed."""

from __future__ import annotations

from video_agent.jobs import JobStore
from video_agent.mission import MissionData, events_from_messages, read_events

from .conftest import CHAT, ScriptedLLM, plan_args, response, text, tool_use
from .test_agent import full_video_script


def kinds(events: list[dict]) -> list[str]:
    return [e["kind"] for e in events]


def test_a_whole_run_is_recorded_step_by_step(make_studio) -> None:
    studio = make_studio(ScriptedLLM(full_video_script()))
    studio.on_text(CHAT, "Deniz feneri videosu yap")
    job = studio.jobs.current(CHAT)
    events = read_events(job)
    assert kinds(events)[:3] == ["user_message", "run_start", "model_start"]
    assert events[-1] == {**events[-1], "kind": "run_end", "status": "done"}
    starts = [e for e in events if e["kind"] == "tool_start"]
    ends = {e["id"]: e for e in events if e["kind"] == "tool_end"}
    assert [e["name"] for e in starts][:2] == ["load_skill", "save_plan"]
    assert all(ends[s["id"]]["ok"] for s in starts)  # every call that started also finished
    assert sum(1 for e in events if e["kind"] == "model_end") == 9
    images = [e for e in starts if e["name"] == "generate_image"]
    assert [e["detail"] for e in images] == ["scene 1", "scene 2", "scene 3"]
    assert events[0]["text"] == "Deniz feneri videosu yap"


def test_failures_say_who_stopped_the_call(make_executor) -> None:
    ex = make_executor()
    ex.execute("generate_image", {"scene": "one"})          # wrong arguments
    ex.execute("render_video", {"x": 1})                     # wrong arguments
    ex.execute("inspect_images", {"scenes": [1]})            # no plan yet: the tool refuses
    ends = [e for e in read_events(ex.job) if e["kind"] == "tool_end"]
    assert [(e["name"], e["ok"], e["failure"]) for e in ends] == [
        ("generate_image", False, "input"), ("render_video", False, "input"), ("inspect_images", False, "tool"),
    ]
    assert ends[0]["short"].startswith("ERROR")


def test_the_page_follows_the_newest_project_and_sends_only_new_steps(make_studio, tmp_path) -> None:
    studio = make_studio(ScriptedLLM([response(tool_use("save_plan", plan_args())), response(text("Plan hazır."))]))
    studio.on_text(CHAT, "bir video")
    data = MissionData(studio.jobs, studio.ledger)
    first = data.snapshot()
    assert first["job"]["title"] == plan_args()["title"] and not first["rebuilt"]
    assert first["budget"]["video_cap"] == studio.ledger.video_cap
    again = data.snapshot(first["job"]["id"], after=first["count"])
    assert again["events"] == [] and again["count"] == first["count"]
    assert data.job_list()[0]["id"] == first["job"]["id"]


def test_projects_from_before_the_recorder_are_rebuilt_from_the_conversation(make_executor) -> None:
    ex = make_executor()
    job = ex.job
    job.add_user_text('<user_message source="text">\nmake a &lt;short&gt; video\n</user_message>')
    job.add_assistant([{"type": "text", "text": "Plan first."},
                       {"type": "tool_use", "id": "a", "name": "save_plan", "input": {}},
                       {"type": "tool_use", "id": "b", "name": "load_skill", "input": {"name": "pacing"}}])
    job.add_user_blocks([
        {"type": "tool_result", "tool_use_id": "a", "content": "ERROR: Higgsfield cannot be reached right now.", "is_error": True},
        {"type": "tool_result", "tool_use_id": "b", "content": "ERROR: Not executed. The run is paused until the user answers."},
    ])
    events = events_from_messages(job)
    assert kinds(events) == ["user_message", "model_start", "model_end", "tool_start", "tool_end"]
    assert events[0]["text"] == "make a <short> video"
    assert (events[-1]["name"], events[-1]["ok"], events[-1]["failure"]) == ("save_plan", False, "service")
    assert MissionData(JobStore(job.dir.parent)).snapshot(job.id)["rebuilt"]


def test_a_save_waits_while_the_page_is_reading_the_file(tmp_path, monkeypatch) -> None:
    """2026-12-22: Windows refused job.json.tmp -> job.json because the page had it open; the run crashed."""
    from video_agent import jobs

    real, calls = jobs.os.replace, []

    def busy_twice(src, dst):
        calls.append(dst)
        if len(calls) <= 2:
            raise PermissionError(5, "Access is denied")
        real(src, dst)

    monkeypatch.setattr(jobs.os, "replace", busy_twice)
    monkeypatch.setattr(jobs.time, "sleep", lambda _s: None)
    jobs._write_json(tmp_path / "job.json", {"ok": True})
    assert len(calls) == 3
    assert (tmp_path / "job.json").read_text(encoding="utf-8").strip().startswith("{")