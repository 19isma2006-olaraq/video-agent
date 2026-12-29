"""Claude Code PreToolUse hook: hard rules for developing this project.

Claude Code sends the planned tool call as JSON on stdin. Exit code 2 blocks the call and
stderr goes back to Claude as the reason. Exit code 0 lets it run.

Blocked (CLAUDE.md, "Hard rules"):
  1. reading or printing .env (keys live only there; .env.example is fine)
  2. printing the Higgsfield login token (hf auth token)
  3. running a paid Higgsfield `generate create` by hand (only HiggsfieldCli.submit may, after approval + ledger)
  4. deleting, moving or overwriting data/ledger.db (the lifetime credit ledger)
  5. deleting, moving or overwriting finished renders (each edit is a new rN)

Standard library only. Messages are ASCII so the Windows console never mangles them.
"""
from __future__ import annotations

import json
import os
import re
import sys

FILE_TOOLS = {"Read", "Edit", "MultiEdit", "Write", "NotebookEdit"}
WRITE_TOOLS = {"Edit", "MultiEdit", "Write", "NotebookEdit"}
SHELL_TOOLS = {"Bash", "PowerShell"}

ENV_TOKEN = re.compile(r"(?<![\w.-])\.env(?![\w.-])", re.IGNORECASE)
LEDGER_TOKEN = re.compile(r"ledger\.db", re.IGNORECASE)
RENDER_PATH = re.compile(r"[\\/]renders(?:[\\/]|\b)", re.IGNORECASE)
JOBS_PATH = re.compile(r"data[\\/]jobs", re.IGNORECASE)

DELETE_VERBS = {
    "rm", "del", "erase", "ri", "rmdir", "rd", "remove-item", "mv", "move", "move-item", "mi",
    "ren", "rename-item", "rni", "clear-content", "clc", "set-content", "sc", "out-file",
    "truncate", "shred",
}
COPY_VERBS = {"cp", "copy", "copy-item", "cpi", "ffmpeg", "ffmpeg.exe"}
SEARCH_VERBS = {"select-string", "sls", "rg", "grep", "findstr"}
PY_DELETE = re.compile(r"\b(os\.remove|os\.unlink|unlink\(|shutil\.rmtree|shutil\.move|os\.replace|os\.rename)",
                       re.IGNORECASE)
SQL_WRITE = re.compile(r"\b(delete\s+from|drop\s+table|update\s+\w+\s+set|insert\s+into|vacuum)\b", re.IGNORECASE)


def block(reason: str) -> None:
    sys.stderr.write("BLOCKED by project hook (.claude/hooks/pre_tool_use.py): " + reason + "\n")
    sys.exit(2)


def is_env_file(path: str) -> bool:
    return os.path.basename(path.replace("\\", "/")).lower() == ".env"


def is_ledger(path: str) -> bool:
    low = path.replace("\\", "/").lower()
    return os.path.basename(low).startswith("ledger.db") and "scratchpad" not in low


def is_render(path: str) -> bool:
    low = path.replace("\\", "/").lower()
    return "/jobs/" in low and "/renders/" in low


def segments(command: str) -> list[list[str]]:
    """Split a shell line into commands (on ; | && || newlines), each a list of tokens."""
    out = []
    for part in re.split(r"\|\||&&|[;|\n]", command):
        tokens = [t.strip("'\"()") for t in part.split()]
        while tokens and tokens[0] in {"&", "."}:
            tokens = tokens[1:]
        if tokens:
            out.append(tokens)
    return out


def verb(tokens: list[str]) -> str:
    return os.path.basename(tokens[0].replace("\\", "/")).lower()


def redirect_targets(command: str) -> list[str]:
    return [m.group(1).strip("'\"") for m in re.finditer(r"\d?>>?\s*([^\s;|&]+)", command)]


def check_env_shell(command: str) -> None:
    if not ENV_TOKEN.search(command):
        return
    low = command.lower()
    writes_env = re.search(r"(set-content|add-content|out-file)\b[^;|]*" + ENV_TOKEN.pattern, low)
    prints = re.search(r"\b(write-host|write-output|echo|out-host|format-\w+|print)\b", low)
    if writes_env and not prints:
        return  # line-by-line edit: (Get-Content .env) -replace '^NAME=.*','NAME=v' | Set-Content .env
    if re.search(r"\btest-path\b", low) or ("select-string" in low and "-quiet" in low):
        return  # existence checks print True/False, never a value
    block(".env holds the API keys and must never be read or printed. To check keys run "
          "'.\\.venv\\Scripts\\python -m video_agent doctor'. To change one line without showing values: "
          "(Get-Content .env) -replace '^NAME=.*','NAME=value' | Set-Content .env -Encoding utf8")


def check_shell(command: str) -> None:
    low = command.lower()
    check_env_shell(command)

    if re.search(r"\bauth\s+token\b", low):
        block("never print the Higgsfield login token (hf auth token). Use 'hf auth status' or "
              "'python -m video_agent doctor --online' to see whether the login works.")

    segs = segments(command)
    searching = any(verb(s) in SEARCH_VERBS for s in segs)
    if re.search(r"\bgenerate\s+create\b", low) and not searching:
        block("'generate create' spends Higgsfield credits. It runs only inside HiggsfieldCli.submit, after the "
              "user's approval in Telegram and a ledger hold. 'generate cost' is free if you need a price.")

    for seg in segs:
        v = verb(seg)
        args = seg[1:]
        if v in DELETE_VERBS or (v in {"new-item", "ni"} and any(a.lower() == "-force" for a in args)):
            if any(is_ledger(a) for a in args):
                block("data/ledger.db is the lifetime credit ledger: never delete, move or overwrite it. "
                      "To inspect it, copy it into the scratchpad and read the copy.")
            if any(RENDER_PATH.search(a) or JOBS_PATH.search(a) for a in args):
                block("finished renders and job folders are never deleted, moved or overwritten. "
                      "Each new edit is saved as the next rN.")
        if v in COPY_VERBS:
            paths = [a for a in args if not a.startswith("-")]
            target = paths[-1] if paths else ""
            if is_ledger(target):
                block("do not copy anything onto data/ledger.db. Copy it OUT into the scratchpad instead.")
            if is_render(target) and os.path.exists(target):
                block("that render already exists. Never overwrite an old render; write the next rN.")

    for target in redirect_targets(command):
        if is_ledger(target):
            block("never write into data/ledger.db.")
        if is_render(target):
            block("never write over a render file; each edit is a new rN.")

    if PY_DELETE.search(command) and (LEDGER_TOKEN.search(command) or RENDER_PATH.search(command)):
        block("scripts may not delete, move or replace data/ledger.db or render files.")
    if SQL_WRITE.search(command) and any(is_ledger(t) for s in segs for t in s):
        block("no hand-written SQL changes to data/ledger.db. Only budget.py writes to the ledger.")


def check_file_tool(tool: str, data: dict) -> None:
    path = str(data.get("file_path") or data.get("notebook_path") or "")
    if not path:
        return
    if is_env_file(path):
        block(".env holds the API keys: file tools may not open or write it. Use "
              "'python -m video_agent doctor' to check keys; the user edits values themselves.")
    if tool in WRITE_TOOLS and is_ledger(path):
        block("data/ledger.db is the lifetime credit ledger and may not be written by hand.")
    if tool in WRITE_TOOLS and is_render(path) and os.path.exists(path):
        block("that render already exists. Never overwrite an old render; write the next rN.")


def check_grep(data: dict) -> None:
    path = str(data.get("path") or "")
    glob = str(data.get("glob") or "")
    if is_env_file(path) or glob.strip().lower() in {".env", "**/.env", "*.env"}:
        block("searching .env would print API keys. Use 'python -m video_agent doctor' instead.")


def main() -> None:
    raw = sys.stdin.buffer.read().decode("utf-8", "replace")
    try:
        event = json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError:
        sys.exit(0)
    tool = event.get("tool_name", "")
    data = event.get("tool_input") or {}
    if tool in SHELL_TOOLS:
        check_shell(str(data.get("command", "")))
    elif tool in FILE_TOOLS:
        check_file_tool(tool, data)
    elif tool == "Grep":
        check_grep(data)
    sys.exit(0)


if __name__ == "__main__":
    main()
