# Telegram video agent

An LLM agent that turns a Telegram voice message into a finished short video: story, pictures, narration, editing.
The **model** decides which tool to use next. The code runs tools, enforces limits and stores state.

## Hard rules

- **Credits:** at most 250 Higgsfield credits for the whole test phase, our own tests included (raised by the user:
  30 -> 100 on 2026-12-21, 100 -> 150 on 2026-12-22 when 94.79 were used, 150 -> 250 on 2026-12-23 when 133.07 were
  used). The user approves each video once in Telegram before its first paid call; after that, redos for the same
  video are approved automatically (`request_batch(auto=True)`, user's rule 2026-12-23), still inside both caps.
  `budget.py` enforces this; `TEST_PHASE_CAP` may not be raised, and no paid call may bypass `Ledger.hold()`. Never reset or delete `data/ledger.db`.
- **One video: at most 40 credits**, pictures and voice together (`VIDEO_CAP`, was 15), inside the 250.
  Only the user raises these numbers. Tests keep using 30/15 through the `ledger` fixture.
- **One approval, several items:** `request_approval` asks once for named pictures plus the voice. Each item is bought at
  most once, at no more than the approved price. All service calls go through `ToolExecutor._buy()`. `doctor` never generates.
- **Pictures and voice come from Higgsfield** (user's decision). The voice must carry emotion and must not sound
  robotic: characters speak with their own voices (`@name:` lines + `cast`, sent as one Eleven v4 dialogue), and a
  stretched recording stays within 0.95-1.05 (`STRETCH_RANGE`). Placeholder pictures and
  the Piper voice are for `demo` and tests only; `providers/__init__.py` refuses them in real runs. Do not propose
  other voice services.
- **Higgsfield is connected through its official CLI** (`providers/higgsfield.py`, program in `vendor/`, version pinned to 1.2.2).
  `generate cost` is free and is the only source of prices. `generate create` runs in exactly one place
  (`HiggsfieldCli.submit`) and is never retried. Never run `create` by hand without the user's approval and a ledger entry.
  Never print `hf auth token`. Without the program or login, `providers/offline.py` stands in and the paid tools are hidden.
- **No dead air (user's rule, 2026-12-21).** Every recording passes `pauses.py` before editing, whatever the agent
  chose: pauses over 0.25 s are cut to the lengths in `config.SOUND` (0.15 in a sentence, 0.18 between, 0.22 scene
  change, 0.35 `dramatic_pause`, 0.40 end), only silence is removed, the voice is never sped up. Spoken scenes may not
  have `hold_seconds`. `render_video` runs the checks itself (narration gap <= 0.40 s, mix never below -60 dB, no
  freeze/black > 0.5 s, A/V within 1 frame, captions = spoken words, no speech lost, length within 10% of the user's `target_seconds`, never of the program's own estimate);
  a failed edit cannot be sent. Re-edit from the pictures, never cut a finished mp4. Room tone always runs under the
  voice; music from `assets/music/` if present. Never overwrite an old render: each edit is a new `rN`.
- **Keep it an agent.** No fixed step order and no per-request `if/else` in `agent.py`. Behaviour belongs in
  `prompts.py` (goals, standards, boundaries), in skills (craft) or in `tools.py` (guards).
- **Never commit or print `.env`.** Telegram errors must never contain the URL, because it holds the token.
- Tests never use the network or spend anything (`tests/conftest.py` blocks sockets).

## Commands (PowerShell, from this folder)

```powershell
.\.venv\Scripts\python -m video_agent doctor            # installation check; --online also tests the keys
.\.venv\Scripts\python -m video_agent demo tr           # voice + captions + editing, no keys and no model
.\.venv\Scripts\python -m video_agent run "..."         # the agent in the terminal (--voice FILE, --new)
.\.venv\Scripts\python -m video_agent telegram          # the bot
.\.venv\Scripts\python -m video_agent mission           # only the live page: http://127.0.0.1:8765 (?job=ID&replay=8)
.\.venv\Scripts\python -m pytest
npm install --prefix .\vendor\higgsfield "@higgsfield/cli@1.2.2"      # on a new machine
.\vendor\higgsfield\node_modules\@higgsfield\cli\vendor\hf.exe auth login   # then: workspace list, workspace set <id>
```

## Structure

```
video_agent/
  agent.py         the loop: model -> tools -> results, stopping conditions
  tools.py         tool schemas + ToolExecutor (all guards that involve project state)
  subagents.py     4 sub-agents (craft researcher, script fitter, picture critic, video critic): contracts + runner
  prompts.py       system prompt; wraps user text so it cannot pose as a program note
  skills.py        names and descriptions always loaded, bodies through load_skill
  budget.py        approvals and the lifetime credit ledger (SQLite)
  jobs.py          one folder per video: job.json, messages.json, images/ audio/ renders/ checks/
  studio.py        chat events -> agent runs
  texts.py         everything the program itself says to the user (az / en)
  mission.py       Mission Control page (127.0.0.1:MISSION_PORT, starts with `telegram`); reads events.jsonl only
  web/mission.html the page: architecture graph, tiles, failures + reactions, timeline, live activity, replay
  telegram_bot.py  listening thread + one worker thread, buttons, uploads
  render.py        camera moves (OpenCV), transitions, captions, loudness (ffmpeg), quality check
  timing.py captions.py media.py llm.py trace.py config.py doctor.py selftest.py console.py
  providers/       base.py (interfaces), higgsfield.py (pictures + Eleven v4 voice), Groq speech-to-text, Cloudflare images, Piper + mock (demo only)
.claude/skills/    14 editing skills, read by this agent and by Claude Code
```

## Conventions

- Every model turn and tool call is recorded with `Job.event()` into the job's `events.jsonl` (agent.py, tools.py
  `_execute`, studio.py). Failure labels: input (schema), guard (BudgetError), service (provider/ffmpeg/Telegram),
  check (automatic check), tool. Mission Control only reads these; it must never influence the agent.
- **Sub-agents (depth 2, never deeper).** Each is one separate model call with a clean context, started from inside
  a lead tool (`research_craft`, `fit_narration`, `inspect_images`, `render_video`/`inspect_video`). Its brief has
  OBJECTIVE / OUTPUT / SOURCES / BOUNDARIES, its only tool is `report` (schema = output contract, checked in code, a
  wrong report is sent back). Sub-agents never call other tools or agents and never spend credits; they advise, the
  lead decides, and only the automatic checks decide whether a video may be sent. Their cost goes into the job
  counters and the run's `max_usd`. Events: `subagent_start` / `subagent_end`. Without a helper model
  (`Studio.helpers=None`, the test default) the sub-agent tools are hidden and the old behaviour applies.
- **Claude Code hooks** (`.claude/settings.json`, scripts in `.claude/hooks/`, tested in `tests/test_hooks.py`):
  `pre_tool_use.py` exits 2 (blocks the call) on reading/printing `.env`, `hf auth token`, a hand-run
  `generate create`, and deleting/moving/overwriting `data/ledger.db`, renders or job folders. `stop_tests.py`
  runs the offline suite when code, tests, hooks or skills changed since the last green run and exits 2 while it
  fails (exits 0 at once when `stop_hook_active`). They guard the development sessions, not the bot.
- Message history is append-only; assistant blocks, including thinking, go back unchanged. `tool_choice` stays auto.
- A reply cut off at `max_tokens` with no tool call gets a program note and the loop goes on (`MAX_CUT_OFFS`), instead
  of asking the user to type "continue".
- Tool errors start with `ERROR:` (DeepSeek ignores `is_error`) and say what happened and what to try.
- A skill may only mention options that exist in the tool schemas (`test_skills_only_mention_options_that_exist`).
- New paid provider (voice or pictures): set `is_paid = True`, implement `quote()` (None = unknown = blocked), raise
  `ProviderError(maybe_charged=True)` whenever it is unclear if a request was billed, and never retry on its own.
- The agent answers in the language of the user's message. Fixed program messages (help, approval card, progress,
  buttons, warnings) live only in `texts.py`, in Azerbaijani and English; `UI_LANGUAGE=en|az` in `.env` picks one
  (en since 2026-12-22, for the English presentation). Add a new message in both languages.
