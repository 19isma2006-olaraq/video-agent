"""Claude Code hooks in .claude/hooks: blocked calls exit 2, allowed calls exit 0. No network, no credits."""
import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HOOKS = ROOT / ".claude" / "hooks"
PRE = HOOKS / "pre_tool_use.py"
STOP = HOOKS / "stop_tests.py"


def run_hook(script: Path, event: dict) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(script)], input=json.dumps(event).encode("utf-8"),
                          capture_output=True, timeout=30, cwd=ROOT)


def shell(command: str, tool: str = "PowerShell") -> dict:
    return {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": {"command": command}}


def file_tool(tool: str, path: str) -> dict:
    return {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": {"file_path": path}}


@pytest.mark.parametrize("event, hint", [
    (file_tool("Read", r"C:\Users\x\video-agent\.env"), ".env"),
    (file_tool("Edit", "/home/x/video-agent/.env"), ".env"),
    (shell("Get-Content .env"), "doctor"),
    (shell("cat .env", tool="Bash"), "doctor"),
    (shell("type C:\\Users\\x\\video-agent\\.env"), "doctor"),
    (shell(r".\vendor\higgsfield\node_modules\@higgsfield\cli\vendor\hf.exe auth token"), "auth token"),
    (shell(r".\vendor\higgsfield\hf.exe generate create --model nano_banana_pro --prompt x"), "credits"),
    (shell(r"Remove-Item data\ledger.db"), "ledger"),
    (shell(r"del data\ledger.db -Force"), "ledger"),
    (shell(r"Move-Item data\ledger.db old.db"), "ledger"),
    (shell(r"Copy-Item C:\tmp\empty.db data\ledger.db"), "ledger"),
    (shell("python -c \"import sqlite3; sqlite3.connect('data/ledger.db').execute('DELETE FROM holds')\""),
     "ledger"),
    (shell(r"Remove-Item data\jobs\1224-1433-ab0a\renders\r3.mp4"), "rN"),
    (shell(r"Remove-Item -Recurse data\jobs\1224-1433-ab0a"), "rN"),
])
def test_dangerous_calls_are_blocked_with_a_reason(event, hint):
    done = run_hook(PRE, event)
    assert done.returncode == 2
    assert "BLOCKED" in done.stderr.decode() and hint in done.stderr.decode()


@pytest.mark.parametrize("event", [
    file_tool("Read", r"C:\Users\x\video-agent\.env.example"),
    file_tool("Read", r"C:\Users\x\video-agent\video_agent\agent.py"),
    file_tool("Read", r"C:\Users\x\video-agent\data\ledger.db"),
    shell(r".\.venv\Scripts\python -m pytest"),
    shell(r".\.venv\Scripts\python -m video_agent doctor --online"),
    shell("Test-Path .env"),
    shell("(Get-Content .env) -replace '^UI_LANGUAGE=.*','UI_LANGUAGE=en' | Set-Content .env -Encoding utf8"),
    shell(r".\vendor\higgsfield\hf.exe generate cost --model nano_banana_pro"),
    shell(r"Select-String 'generate create' video_agent\providers\higgsfield.py"),
    shell(r"Copy-Item data\ledger.db C:\Users\x\scratchpad\ledger_copy.db"),
    shell(r"Get-ChildItem data\jobs\1224-1433-ab0a\renders"),
    shell("ls .venv", tool="Bash"),
    {"hook_event_name": "PreToolUse", "tool_name": "Glob", "tool_input": {"pattern": "**/*.py"}},
])
def test_normal_work_is_allowed(event):
    done = run_hook(PRE, event)
    assert done.returncode == 0, done.stderr.decode()


def test_an_existing_render_cannot_be_overwritten_but_a_new_one_can(tmp_path):
    renders = tmp_path / "data" / "jobs" / "1224-0000-test" / "renders"
    renders.mkdir(parents=True)
    old = renders / "r1.mp4"
    old.write_bytes(b"x")
    assert run_hook(PRE, file_tool("Write", str(old))).returncode == 2
    assert run_hook(PRE, file_tool("Write", str(renders / "r2.mp4"))).returncode == 0
    assert run_hook(PRE, shell(f'ffmpeg -y -i in.mp4 "{old}"')).returncode == 2


def test_broken_input_never_blocks():
    done = subprocess.run([sys.executable, str(PRE)], input=b"not json", capture_output=True, timeout=30)
    assert done.returncode == 0


def test_stop_hook_lets_go_when_it_already_blocked_once():
    done = run_hook(STOP, {"hook_event_name": "Stop", "stop_hook_active": True})
    assert done.returncode == 0


def _stop_module():
    spec = importlib.util.spec_from_file_location("stop_tests_hook", STOP)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_stop_hook_runs_the_suite_only_after_a_change(tmp_path):
    hook = _stop_module()
    (tmp_path / "video_agent").mkdir()
    code = tmp_path / "video_agent" / "agent.py"
    code.write_text("x = 1\n", encoding="utf-8")
    stamp = tmp_path / ".tests_passed"
    assert hook.needs_run(tmp_path, stamp)                 # never green before

    stamp.write_text(str(time.time() + 1), encoding="utf-8")
    assert not hook.needs_run(tmp_path, stamp)             # nothing changed since the green run

    later = time.time() + 10
    os.utime(code, (later, later))
    assert hook.needs_run(tmp_path, stamp)                 # code changed: run again


def test_settings_wire_both_hooks():
    settings = json.loads((ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
    pre = settings["hooks"]["PreToolUse"][0]
    assert {"Bash", "PowerShell", "Read", "Write", "Edit"} <= set(pre["matcher"].split("|"))
    assert pre["hooks"][0]["args"][-1].endswith("pre_tool_use.py")
    stop = settings["hooks"]["Stop"][0]["hooks"][0]
    assert stop["args"][-1].endswith("stop_tests.py") and stop["timeout"] >= 300
