# Video Agent

A Telegram agent that turns one idea into a finished short video. You send a text or a voice message; the agent writes the story, orders the pictures and the voice, checks its own work, edits the video and sends it back.

It is an agent, not a fixed pipeline: no step order is written in the code. After every result the language model decides what to do next.

Course project for **SENG 456 Agent Orchestration and Multimodal Systems**, December 2026.

- Presentation: [`docs/Video_Agent_Presentation.pptx`](docs/Video_Agent_Presentation.pptx)
- Full guide: [`docs/VIDEO_AGENT_GUIDE.md`](docs/VIDEO_AGENT_GUIDE.md)

## Three design ideas

1. **The LLM decides the path.** `agent.py` is a loop that never mentions "video".
2. **Code enforces the limits.** Money, turns, time and approvals are guarded in code, not in the prompt.
3. **Errors become feedback.** Every failure returns to the model as an `ERROR:` text that says what happened and what to try.

## What it is built with

| Part | Service |
|---|---|
| Lead agent and 4 sub-agents | DeepSeek `deepseek-flash` through the Anthropic SDK (Claude with `PROVIDER=claude`) |
| Voice message to text | Groq Whisper |
| Pictures | Higgsfield, Nano Banana Pro |
| Voice | Higgsfield, Eleven v4: emotional speech, each character with its own voice |
| Editing | FFmpeg and OpenCV |

## Hard limits

| Limit | Value |
|---|---|
| Higgsfield credits, whole test phase | 250 |
| Higgsfield credits, one video | 40 |
| Model turns per run | 40 |
| Model cost per run | $0.05, checked before every turn |
| Time per run | 25 minutes |
| Pictures per run | 20 |

The user approves each video once, before its first paid call. Later corrections to the same video are approved by the program, still inside these limits. A paid request is never repeated automatically.

## Installation (Windows, PowerShell)

You need Python 3.12, Node.js and FFmpeg.

```powershell
git clone https://github.com/19isma2006-olaraq/video-agent.git
cd video-agent
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt

npm install --prefix .\vendor\higgsfield "@higgsfield/cli@1.2.2"
.\vendor\higgsfield\node_modules\@higgsfield\cli\vendor\hf.exe auth login

Copy-Item .env.example .env
```

Then fill in `.env`:

- **Telegram:** create a bot with @BotFather and set `TELEGRAM_BOT_TOKEN` and `TELEGRAM_ALLOWED_CHAT_IDS`. The bot answers only these chats.
- **DeepSeek:** `DEEPSEEK_API_KEY` from platform.deepseek.com.
- **Groq:** `GROQ_API_KEY` from console.groq.com.
- **Language:** `UI_LANGUAGE=en` shows the program's own messages in English.

API keys are not part of this repository. `.env` is ignored by git, so everyone who runs the project uses their own keys and pays for their own usage.

## Usage

```powershell
.\.venv\Scripts\python -m video_agent doctor --online   # check the installation and the keys
.\.venv\Scripts\python -m video_agent telegram          # start the bot and Mission Control
.\.venv\Scripts\python -m video_agent run "..."         # the same agent in the terminal
.\.venv\Scripts\python -m video_agent mission           # only the live page, http://127.0.0.1:8765
.\.venv\Scripts\python -m video_agent demo en           # editing demo without keys; needs Piper voices in models/piper
```

In Telegram, send an idea such as "Make a 25-second video about an old clockmaker". Then ask for changes: "change picture 3", "make the ending shorter", "no captions".

| Command | What it does |
|---|---|
| `/new` | Start a new project |
| `/stop` | Stop after the current step |
| `/status` | Show the state of the project |
| `/credits` | Show the credit limit |

If your network blocks Telegram, use a phone hotspot, a VPN or `TELEGRAM_PROXY`.

## Tests

```powershell
.\.venv\Scripts\python -m pytest
```

235 tests. They never use the network and never spend credits.

## Project structure

```
video_agent/
  agent.py          the loop: model -> tools -> results, stopping conditions
  tools.py          14 tools and the checks around every call
  subagents.py      craft researcher, script fitter, picture critic, video critic
  prompts.py        system prompt
  budget.py         approvals and the credit ledger (SQLite)
  jobs.py           one folder per video, all state on disk
  render.py         camera moves, transitions, captions, loudness, quality checks
  mission.py        Mission Control, the live monitoring page
  telegram_bot.py   the bot
  providers/        Higgsfield, Groq, and offline stand-ins for tests and the demo
.claude/skills/     14 editing skills, loaded on demand
.claude/hooks/      Claude Code hooks that protect keys, credits and finished videos
tests/              offline test suite
docs/               presentation and guide
```

`data/` (projects, logs, ledger), `models/`, `vendor/` and `.env` are created locally and are not in the repository. The paths in `.claude/settings.json` point to the authors' computer; change them if you want to use the hooks.

## Credits

Font: Montserrat (SIL Open Font License). Demo voice: Piper. Some ideas in the skills are adapted from [higgsfield-ai/skills](https://github.com/higgsfield-ai/skills) (MIT).
