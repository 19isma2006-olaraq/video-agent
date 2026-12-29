# Video Agent: the complete guide

**Course:** SENG 456 Agent Orchestration and Multimodal Systems · **Date:** December 2026
**Project folder:** `C:\Users\19ism\video-agent\` · **Presentation:** `docs\Video_Agent_Presentation.pptx` (15 slides)

This document explains the whole system — what it does, how it is built, how it stays safe, what happened in
real runs — and then walks through the presentation slide by slide, with speaking points and prepared answers
for questions. Every number here comes from the code, the job logs (`events.jsonl`) or the credit ledger, as of
24 December 2026.

---

## Contents

1. [What the agent does](#1-what-the-agent-does)
2. [The project in numbers](#2-the-project-in-numbers)
3. [An agent, not a workflow](#3-an-agent-not-a-workflow)
4. [Architecture](#4-architecture)
5. [The agent loop](#5-the-agent-loop)
6. [The 14 tools](#6-the-14-tools)
7. [The 4 sub-agents](#7-the-4-sub-agents)
8. [Skills](#8-skills)
9. [Services and models](#9-services-and-models)
10. [Hard limits](#10-hard-limits)
11. [Credits, approvals and the ledger](#11-credits-approvals-and-the-ledger)
12. [The four gates every tool call passes](#12-the-four-gates-every-tool-call-passes)
13. [Automatic quality checks](#13-automatic-quality-checks)
14. [Error handling](#14-error-handling)
15. [Crashes and recovery](#15-crashes-and-recovery)
16. [Fixing a stuck run: before and after](#16-fixing-a-stuck-run-before-and-after)
17. [Tokens and cost](#17-tokens-and-cost)
18. [Observability: events.jsonl and Mission Control](#18-observability-eventsjsonl-and-mission-control)
19. [Claude Code hooks (development guardrails)](#19-claude-code-hooks-development-guardrails)
20. [Testing](#20-testing)
21. [Real runs](#21-real-runs)
22. [Security rules](#22-security-rules)
23. [How to run it](#23-how-to-run-it)
24. [File structure](#24-file-structure)
25. [The presentation, slide by slide](#25-the-presentation-slide-by-slide)
26. [Presenting: timing, live demo, checklist](#26-presenting-timing-live-demo-checklist)
27. [Prepared answers for questions](#27-prepared-answers-for-questions)
28. [How the project covers the course rubric](#28-how-the-project-covers-the-course-rubric)
29. [Known limitations (honest list)](#29-known-limitations-honest-list)
30. [Glossary](#30-glossary)

---

## 1. What the agent does

You send **one idea** to a Telegram bot, as text or as a voice message. An AI agent then works on its own:

1. writes the story and splits it into scenes,
2. shows you **one approval card** with the price (pictures + voice),
3. after your ✅, orders the pictures (Higgsfield **Nano Banana Pro**) and the voice (**Eleven v4**, emotional,
   characters with their own voices),
4. looks at its own pictures and redoes the bad ones,
5. edits the video (camera moves, transitions, captions, room tone, music, loudness) with **FFmpeg / OpenCV**,
6. checks the result automatically and watches its own frames,
7. sends the finished vertical video (9:16) back to Telegram.

Three ideas run through the whole design:

- **The LLM decides the path.** No step order is written in the code.
- **Code enforces the limits.** Money, turns, time and approvals are guarded in code, not in the prompt.
- **Errors become feedback.** Every failure returns to the model as text it can act on.

---

## 2. The project in numbers

| What | Value |
|---|---|
| Video projects run | **14** (8 delivered) |
| Model turns, all projects | **302** |
| Tool calls, all projects | **415** |
| Total language-model cost, all projects | **$0.4464** (44.64 US cents, sub-agents included) |
| Model cost per delivered video | **5.58 ¢** |
| Failures recorded | **30** (guard 16 · check 7 · service 4 · tool 2 · input 1) |
| Double payments | **0** |
| Failed videos sent to the user | **0** |
| Automated tests | **235** (no network, no credits), 32 of them for the hooks |
| Tools | **14** |
| Sub-agents | **4** |
| Skills | **14** |
| Higgsfield credits counted against the 250 cap | **200.80** (196.80 charged + 4.00 held where billing was unclear) |
| Paid requests in the ledger | **102** (98 charged, 2 released, 2 unknown) |

---

## 3. An agent, not a workflow

This is the core argument of the project and of the course.

**A workflow** is a script written by the programmer:

```
plan()
make_images()
record_voice()
render()
send()
```

The order is fixed, one failure stops the whole pipeline, it cannot ask, re-plan or skip, and every new situation
needs new code.

**Our agent** is a loop (`agent.py`, simplified):

```python
while True:
    if over_limit(turns, usd, time): stop()
    reply = llm.create(system, tools, history)
    if no tool calls: return DONE
    history += executor.execute_all(calls)
    if executor.pause: return WAITING
```

The loop never mentions "video". The model picks the next tool every turn from what it sees. It can ask the user,
re-plan, retry or stop.

**Project rule (CLAUDE.md):** no fixed step order and no per-request `if/else` in `agent.py`. Behaviour belongs in
the prompt (goals, standards, boundaries), in skills (craft knowledge) or in tool guards (`tools.py`).

**Proof from the logs:** the same code and tools gave four completely different paths:

| Request | Turns | Calls | What the agent decided on its own |
|---|---|---|---|
| Bench · 15 s, English | 23 | 37 | Cut its own script three times (17.3 → 16.0 → 15.6 s) to hit 15 s; one picture failed, so it made the others first and retried |
| Zeekr car | 36 | 60 | The image service went down: it stopped retrying, re-planned 12 → 10 scenes and still delivered 40.47 s |
| Clockmaker · 25 s, photo-real | 24 | 39 | Set the look with one picture first, rejected 2 of its own pictures and redid them, swapped a cross-fade it judged ugly for a cut |
| Tea · 15 s, English | 5 | 7 | Saw that the credit balance was too low, stopped and asked the user |

Tool usage over all 14 projects is also uneven, which a fixed pipeline would not produce:
`load_skill` 103 · `generate_image` 92 · `save_plan` 51 · `inspect_images` 33 · `request_approval` 29 ·
`generate_voiceover` 26 · `get_project_status` 25 · `render_video` 20.

---

## 4. Architecture

### Topology: supervisor–worker

```
You (Telegram) ──► AGENT LOOP (DeepSeek via the Anthropic SDK, tool_choice: auto)
                        │  decides every next tool
                        ▼
   ┌──────────────┬──────────────┬──────────────────┐
   │ Skill library│ Planner      │ Approval gate    │
   │ load_skill   │ save_plan    │ request_approval │
   │ ⤷ Craft      │ ⤷ Script     │                  │
   │   researcher │   fitter     │                  │
   ├──────────────┼──────────────┼──────────────────┤
   │ Artist       │ Picture      │ Voice actor      │
   │ generate_    │ reviewer     │ generate_        │
   │ image        │ inspect_     │ voiceover        │
   │              │ images       │                  │
   │              │ ⤷ Picture    │                  │
   │              │   critic     │                  │
   ├──────────────┼──────────────┼──────────────────┤
   │ Editor       │ Video        │ Delivery         │
   │ render_video │ reviewer     │ send_to_user,    │
   │              │ inspect_video│ ask_user         │
   │              │ ⤷ Video      │                  │
   │              │   critic     │                  │
   └──────────────┴──────────────┴──────────────────┘
   + research_craft, fit_narration, get_project_status, start_new_project

GUARDRAILS in code: credit ledger · approval fingerprints · strict JSON schemas ·
                    automatic video checks · turn, cost and time limits
STATE ON DISK: job.json · messages.json · events.jsonl · ledger.db
```

The design follows the course principle **separate deciding, doing and checking**:

- **Deciding:** one lead agent. It keeps the whole plan in one context, because making a video is sequential and
  every step needs the earlier results.
- **Doing:** worker tools (planner, artist, voice actor, editor, delivery).
- **Checking:** reviewer tools (picture reviewer, video reviewer) plus automatic checks in code.

### Orchestration patterns used

| Pattern | Where |
|---|---|
| Orchestrator–workers | The lead agent hands work to tools |
| Parallelisation | Up to 4 pictures generated at once (4 slots) |
| Evaluator–optimizer | Pictures and video are reviewed; failures are redone |
| Blackboard (shared state) | The job folder on disk: plan, pictures, renders, history |
| Sub-agents with clean context | 4 narrow advisers, each a separate model call |

### State on disk

| File | Holds |
|---|---|
| `data/jobs/<id>/job.json` | plan, pictures, renders, counters, cost |
| `data/jobs/<id>/messages.json` | the full model conversation |
| `data/jobs/<id>/events.jsonl` | every turn, tool call and sub-agent run |
| `data/ledger.db` | every credit: approvals and spends (SQLite) |

Because all state is on disk, a crash never loses work.

---

## 5. The agent loop

A **turn** is one model reply plus the tools it asked for. A **run** repeats turns until a stop condition.

1. **Model turn:** reads the history, thinks, writes one or more `tool_use` blocks.
2. **Gate and run:** schema check → guard → execute (see section 12).
3. **tool_result:** output, `ERROR:` text or pictures are appended to the history.
4. **Stop or loop:** limits are checked, then the next turn starts.

**How a run ends** — decided from facts in code, never from the model's words:

| Status | When |
|---|---|
| DONE | the model answers with text and no tool calls |
| WAITING | an approval card (once per video) or a question; the user's reply resumes the run |
| LIMIT | `max_turns`, `max_usd` or `max_time` reached |
| CUT OFF | reply hit `max_tokens`: its calls are not run; the model gets a note and continues (≤ 3 times, `MAX_CUT_OFFS`) |
| STOPPED | empty reply or refusal: never reported as success |

Other loop rules:

- **Parallel calls:** in one turn the Bench run fired 4 × `generate_image` at once; results come back together,
  matched by `tool_use_id`.
- **History is append-only:** assistant blocks, including thinking blocks, go back unchanged.
- **Wrap-up note:** with 5 turns left, a program note tells the model to finish.
- **After a crash:** every open tool call is answered with "the program restarted, check the status first".

---

## 6. The 14 tools

All tool schemas are `strict: true` with `additionalProperties: false`, checked in code before running.

| # | Tool | Role | What it does |
|---|---|---|---|
| 1 | `load_skill` | Skill library | Loads the full text of one craft skill |
| 2 | `research_craft` | Skill library | Starts the **craft researcher** sub-agent (reads up to 6 skills, returns rules) |
| 3 | `save_plan` | Planner | Saves story, scenes, narration, style, characters, cast to `job.json` |
| 4 | `fit_narration` | Planner | Starts the **script fitter** sub-agent to fit the target length |
| 5 | `request_approval` | Approval gate | One card: named pictures + voice + price; the user approves once per video |
| 6 | `generate_image` | Artist | Buys one scene picture (paid, needs approval) |
| 7 | `inspect_images` | Picture reviewer | Shows the pictures; the **picture critic** sub-agent judges them |
| 8 | `generate_voiceover` | Voice actor | Records narration / dialogue with Eleven v4 (paid, needs approval) |
| 9 | `render_video` | Editor | Edits the video and runs all automatic checks; the **video critic** advises |
| 10 | `inspect_video` | Video reviewer | Frame sheet + check report of a render; video critic again |
| 11 | `send_to_user` | Delivery | Sends the video (only a render that passed the checks) |
| 12 | `ask_user` | Delivery | Asks the user a question and waits |
| 13 | `get_project_status` | Status | Current state of the job: what exists, what was paid |
| 14 | `start_new_project` | Status | Opens a new job folder for a new idea |

Without the helper model (tests, `helpers=None`) the two sub-agent tools are hidden and 12 tools remain. Without
Higgsfield login the paid tools are hidden (`providers/offline.py`).

---

## 7. The 4 sub-agents

**What a sub-agent is here:** one separate model call with a **clean context**, started from inside a lead tool.
It reads a narrow, heavy input (skill texts, pictures, frames), and only a short structured report comes back
to the lead. This is context isolation in practice.

**Delegation contract.** Every brief has four parts:

> **sub-agent brief = objective · output · sources · boundaries**

- Its only tool is `report`. The report's JSON schema is the output contract and is checked in code; a report in
  the wrong shape is sent back (at most 2 attempts; the script fitter gets 3).
- **Depth 2, never deeper:** sub-agents cannot call tools or other agents, so no further level can start.
- They **advise**; the lead decides; only the automatic checks decide whether a video may be sent.
- They **never spend credits**. Their model cost goes into the job counters and into the run's `max_usd` cap.
- Events `subagent_start` / `subagent_end` are written, so Mission Control shows them live.
- Helper model: DeepSeek at low effort, 6,000 max output tokens.

| Sub-agent | Started by | Objective | Output (report) | Boundaries |
|---|---|---|---|---|
| **Craft researcher** | `research_craft` | Distil the given skills into a short brief for this one video | `rules` (3–10), `warnings` (≤ 3), `skills_used` | No story, narration or prompts; no invented rules; ≤ 10 rules |
| **Script fitter** | `fit_narration` | Rewrite narration so the recording fits the target length, keeping story and emotion | `scenes` with new narration, `changes` | Keep scene numbers, order, language, `@name:` prefixes, `[tags]`; silent stays silent, spoken stays spoken; **the program measures**, the fitter never counts |
| **Picture critic** | `inspect_images` | Judge whether each picture shows what the plan asks and all look like one film | per scene `verdict` keep/redo, `problem`, `prompt_fix`; `consistent`; `summary` | Advise only; redo only for a real fault (wrong subject, anatomy, lettering, style break, character mismatch, light); taste is not a fault |
| **Video critic** | `render_video` / `inspect_video` | Watch the frame sheet of a finished edit and say if it is ready | `ready`, up to 5 `problems` (`where`, `issue`, `fix`), `summary` | Advise only; the automatic check alone decides; no invented sound problems |

**Real effect (First Fish run):** 11 sub-agent runs read **17,623 tokens** of skill texts, pictures and frames in
their own contexts. Those tokens never entered the lead's history, where they would have been re-read every turn.
Sub-agent cost: **1.69 ¢ of 4.40 ¢** for that run ($0.016889 of $0.044012).

**Why not more agents?** A video is a chain where each step needs the previous results. Splitting the main work
across peers would mean copying the whole context around. Sub-agents only take narrow, read-heavy side tasks.

---

## 8. Skills

14 skills in `.claude/skills/*/SKILL.md`, the same format Claude Code uses. Only names and descriptions are always
in context; the full text loads on demand through `load_skill` (or is read by the craft researcher).

| Group | Skills |
|---|---|
| Story | `story-hook`, `storyboard`, `voiceover-script`, `voice-acting` |
| Pictures | `image-prompting`, `scene-style-painterly` |
| Editing | `pacing`, `camera-motion`, `transitions`, `captions`, `color-finish` |
| Sound and output | `audio-mix`, `platform-export`, `quality-review` |

A test (`test_skills_only_mention_options_that_exist`) makes sure a skill only mentions options that really exist
in the tool schemas.

---

## 9. Services and models

| Part | Service | Notes |
|---|---|---|
| Brain (lead agent) | **DeepSeek** `deepseek-flash` via the official **Anthropic SDK** | DeepSeek offers an Anthropic-compatible endpoint; switching to Claude is one line in `.env` (`PROVIDER=claude`, default `claude-opus-5-5`) |
| Sub-agents | DeepSeek, low effort, 6,000 tokens | Same client, separate calls |
| Pictures | **Higgsfield Nano Banana Pro** (`nano_banana_pro`) | Through the official Higgsfield CLI 1.2.2 (`vendor/`) |
| Voice | **Higgsfield Eleven v4** (`elevenlabs_v4`) | Emotional; characters speak with their own voices (`@name:` lines + `cast`), sent as one dialogue |
| Voice message → text | Groq Whisper | For Telegram voice messages |
| Editing | FFmpeg + OpenCV | Camera moves, transitions, captions, loudness |
| Demo / tests only | Piper voice, placeholder pictures | Refused in real runs by `providers/__init__.py` |

Higgsfield rules: `generate cost` is free and is the **only** source of prices. `generate create` (paid) runs in
exactly **one** place in the code (`HiggsfieldCli.submit`) and is **never retried**.

Model prices used for cost (USD per 1M tokens): `deepseek-flash` input 0.15, cache read 0.003, output 0.60
(×2 in DeepSeek's peak hours). An unknown model is priced as expensive, never cheap.

---

## 10. Hard limits

All in code (`config.py`, `agent.py`, `budget.py`), so the model cannot talk its way past them.

| Limit | Value | What happens |
|---|---|---|
| Turns per run | **40** | loop stops: `max_turns` |
| Model cost per run | **$0.05** | real token usage, sub-agents included |
| Time per run | **25 min** (1,500 s) | `max_time` |
| Pictures per run | **20** | no runaway picture loops |
| Credits, whole test phase | **250** | SQLite ledger; only the user raises it (30 → 100 → 150 → 250) |
| Credits per video | **40** | pictures and voice together |
| Output tokens per reply | **16,000** | a cut-off reply is not executed |
| API attempts | **5** | back-off up to 30 s; **paid calls never retried** |
| Cut-off continuations | **3** | then the run stops with a reason |

**Headless runbook** (what happens when nobody is watching):

- Depth 2: lead → 4 sub-agents; they cannot call tools or agents.
- Any limit hit → stop with a named reason; the user is told; writing "continue" resumes.
- 5 turns left → wrap-up note · cut-off reply → goes on by itself (≤ 3).
- Paid work waits for one ✅ per video; redos are approved by the program inside the caps.
- Service down or unclear billing → credits stay reserved, no automatic retry.
- Crash → open calls answered "restarted: check status first".

---

## 11. Credits, approvals and the ledger

`budget.py` keeps a lifetime SQLite ledger (`data/ledger.db`) with two tables: **approvals** and **spends**.

- **One approval, several items:** `request_approval` asks once for named pictures plus the voice. Each item is
  bought at most once, at no more than the approved price.
- **Fingerprints:** an approval is tied to the exact text, voice and price. Change the text → new approval needed.
- **Hold before spend:** every paid call reserves credits first (`Ledger.hold()`); no paid call may bypass it.
  If `spent + reserved + new price > cap`, the call is blocked.
- **Unknown price = blocked.**
- **Unclear billing:** if we don't know whether a request was charged, the credits stay reserved (status
  `unknown`) and nothing is retried.
- **One approval per video (user's rule, 2026-12-23):** after the first ✅, redos for the same video are approved
  automatically (`request_batch(auto=True)`), still inside the 40 / 250 caps.
- The ledger is **never reset or deleted**.

State on 24 Dec 2026: **200.80 / 250** counted (196.80 charged + 4.00 held), **49.20** left.

---

## 12. The four gates every tool call passes

`ToolExecutor` checks every call before and after it runs. A failed gate returns a clear message instead of
crashing.

| Gate | Course term | What it does | Real message from the logs |
|---|---|---|---|
| 1 · Schema | before the call | JSON schema checked in code for every tool input **and every sub-agent report**; wrong input never runs | `ERROR: Invalid input at arguments: 'scenes' is a required property. Correct it and call again.` |
| 2 · Guard | PreToolUse-style hook | Approval tied to text, voice, price; unknown price blocked; each item bought once | `ERROR: The same paid request is already open… It will not be sent again, to avoid paying twice.` |
| 3 · Execute | one paid call site | Paid generation runs in one place only; unclear billing keeps credits reserved | `ERROR: Higgsfield cannot be reached right now. Nothing was charged. A new attempt needs a new approval.` |
| 4 · Verify | Stop-style quality gate | `render_video` checks its own output; a failed edit cannot be sent | `ERROR r1 failed: loudness is −15.8 LUFS, target −14` |

**Soft rules explain, hard rules enforce:** the prompt, skills and CLAUDE.md only explain the rules; these gates
enforce them in code.

---

## 13. Automatic quality checks

`render_video` runs these on every edit (values from `config.SOUND`). A failed edit cannot be sent; the agent must
re-edit from the pictures (never cut a finished mp4) and every new edit is saved as a new `rN`.

| Check | Rule |
|---|---|
| Narration gaps | no gap over **0.40 s** |
| Pauses (`pauses.py`, "no dead air", user's rule) | pauses over 0.25 s are cut to 0.15 in a sentence, 0.18 between sentences, 0.22 at a scene change, 0.35 for a `dramatic_pause` (≤ 3), 0.40 at the end; only silence is removed, the voice is never sped up |
| Speech kept | ≥ 99.5 % of the voice's audible sound (no cut words) |
| Mix floor | never below −60 dB for longer than 0.10 s |
| Loudness | −14 LUFS (±1), true peak −1.5 dBTP target |
| Frozen / black picture | none longer than 0.5 s |
| A/V sync | within 1 frame |
| Captions | equal to the spoken words |
| Length | within 10 % of the **user's** `target_seconds` (never the program's own estimate) |
| Voice stretch | only 0.95–1.05 |
| Room tone | always under the voice (25–30 dB below); music from `assets/music/` if present |
| Shots | a picture held over 5 s moves to a closer framing at a new sentence; no part under 1.6 s |

---

## 14. Error handling

Errors are **answers**, not crashes (course week 7). Every failure returns to the model as a normal tool result
that starts with `ERROR:`, says what happened and what to try next. We write `ERROR:` into the text because
DeepSeek ignores the `is_error` flag.

Every failure gets a label in `events.jsonl`:

| Label | Meaning | Count | Real message (shortened) | How the agent reacted |
|---|---|---|---|---|
| Guard | budget/approval guard blocked a call | 16 | "The same paid request is already open… will not be sent again, to avoid paying twice." | Re-planned without 2 scenes (Zeekr); asked again (Clock); moved a stuck shot to a new scene number (Fish) |
| Check | an automatic check failed | 7 | "r1 failed: loudness is −15.8 LUFS, target −14" | Tried other edits and a new voice, then told the user honestly; never sent it |
| Service | provider / ffmpeg / Telegram failed | 4 | "Higgsfield cannot be reached right now. Nothing was charged." | Asked for a new approval and continued with the other work |
| Tool | the tool could not do it | 2 | "Higgsfield could not make this. Change the prompt." | Made the other pictures first, then retried with a new prompt |
| Input | schema error | 1 | "Invalid input: 'scenes' is a required property. Correct it and call again." | Fixed the call in the very next turn |

**30 failures recorded · 0 double payments · 0 failed videos sent.**

---

## 15. Crashes and recovery

Three real incidents from the test phase:

**1. Image service outage — Zeekr video, 21 Dec — RECOVERED**
- T14: no response → credits held, request never repeated
- T18–27: the guard blocked 8 duplicate attempts
- T28: the agent re-planned 12 → 10 scenes
- T32: render passed (40.47 s) → delivered
- *Lesson: the guard turned an outage into a re-plan, not a double payment.*

**2. Quality check refuses — Fisherman video, 22 Dec — NOT SHIPPED · FIXED**
- r1–r5 failed loudness (−15.8 / −15.4 LUFS)
- The agent tried 3 edit variants, then a new voice
- Still failing → it told the user honestly
- The root cause was in our editing code; fixed with a limiter → −14.2 LUFS
- *Lesson: a strict check beats a pretty but broken video.*

**3. Program crash — Windows file lock, 22 Dec — RECOVERED · TESTED**
- `PermissionError` while saving `job.json`
- The run stopped with status "error"; state was safe on disk
- On restart, open calls were answered: "restarted, check status first"
- Fix: retrying save + regression test
- *Lesson: state on disk makes a crash boring: nothing is lost.*

---

## 16. Fixing a stuck run: before and after

The same story, the same day. Three fixes in code turned a run that never finished into one delivered in 8 min 27 s.

| | Before · Clock Tower | After · Clockmaker |
|---|---|---|
| Model turns | 29 | 24 |
| Model thinking time | 8 m 48 s | 2 m 3 s |
| Model cost | 8.97 ¢ | 2.15 ¢ |
| Paid voice recordings | 3 | 1 |
| Approval cards for the user | 3 | 1 |
| "continue" typed by the user | 3 | 0 |
| Failed edits | 2 | 0 |
| Delivered | No: stuck | Yes: 24.47 s |

**Three root causes → three fixes:**

1. The length check compared the take with the program's own guess (26.0 s, then 27.4 s).
   → Now it compares with the user's 25 s (±10 %); the voice result says "fits, keep it".
2. The reply was cut off while the model counted characters by hand.
   → A program note says "do not count, act" and the loop goes on (at most 3).
3. Every redo showed a new approval card.
   → One ✅ per video; redos are approved automatically inside the 40-credit cap.

Every fix has a regression test.

---

## 17. Tokens and cost

Context is a scarce resource: the agent sees only what it needs, when it needs it.

**Model cost per project (US cents):**

| Storm | Beacon | Exam | Beacon2 | Zeekr | Scarf | Rain | Bottle | Tea | Bench | Tower | Clock | Keeper | Fish |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 0.35 | 0.41 | 5.26 | 0.70 | 5.72 | 5.33 | 4.21 | 2.42 | 0.45 | 1.78 | 8.97 | 2.15 | 2.47 | 4.40 |

Total **$0.4464** · **5.58 ¢** per delivered video (8).

**How tokens stay low:**

- Skills load on demand: only names and descriptions are always in context.
- Sub-agents read skill texts and pictures in their own context; only a short report returns (Fish: 17,623
  tokens kept out).
- Pictures stay on disk as file references; tool results are short summaries.
- Caps: 16,000 output tokens per reply, $0.05 per run, sub-agents included.
- No counting by hand; a cut-off reply goes on by itself (Tower 8.97 ¢ → Clock 2.15 ¢).
- Cost = DeepSeek price table × real token usage of every reply, stored per project in `job.json`.

---

## 18. Observability: events.jsonl and Mission Control

Every model turn, tool call and sub-agent run is written with `Job.event()` into the job's `events.jsonl`
(`agent.py`, `tools.py`, `studio.py`, `subagents.py`).

**Mission Control** (`mission.py` + `web/mission.html`) is a live web page at **http://127.0.0.1:8765**. It starts
together with the Telegram bot (or alone with `python -m video_agent mission`). It **only reads** `events.jsonl`;
it can never influence the agent.

What it shows:

- **Architecture graph:** which role is working right now; sub-agent nodes beside their parent roles with dashed
  connectors and a violet pulse while they think.
- **Tiles:** turns, tool calls, cost (incl. sub-agents), credits, sub-agent runs, tokens read by sub-agents.
- **Failures and reactions:** each failure with its label and what the agent did next.
- **Timeline:** every call as a bar; sub-agents as "↳" rows in blue; parallel calls visible.
- **Live activity feed:** including "🧩 … sub-agent started / summary".
- **Replay:** `?job=ID&replay=8` replays a finished run at 8× speed.

---

## 19. Claude Code hooks (development guardrails)

The agent's own gates protect the **bot**. Separately, real **Claude Code hooks** protect the **development
sessions** in which the project is built with Claude Code.

- Config: `.claude/settings.json` (exec form, runs the project's venv Python directly; no shell needed on Windows).
- Scripts: `.claude/hooks/pre_tool_use.py` and `.claude/hooks/stop_tests.py`. Tests: `tests/test_hooks.py` (32).

**PreToolUse** (matcher `Bash|PowerShell|Read|Edit|MultiEdit|Write|NotebookEdit|Grep`). Exit code **2** blocks the
call and sends the reason to Claude. It blocks:

- reading or printing `.env` (keys) — `.env.example` is fine; a line-by-line edit with Set-Content is allowed,
- printing the Higgsfield login token (`hf auth token`),
- running a paid `generate create` by hand,
- deleting, moving or overwriting `data/ledger.db`,
- deleting, moving or overwriting finished renders or job folders.

**Stop.** When Claude wants to finish: if any code, test, hook or skill file changed since the last green run, the
offline test suite runs (timeout 300 s). If a test fails → exit 2, Claude must fix it first. If Claude Code is
already continuing because of this hook (`stop_hook_active`), it exits 0 at once, so it can never trap a session.

**Proof (real output, 24 Dec 2026, shown on slide 9):**

```
> Get-Content .env
exit 2 · BLOCKED: .env holds the API keys and must never be read or printed. …
> hf.exe generate create --model nano_banana_pro
exit 2 · BLOCKED: 'generate create' spends Higgsfield credits. …
> Remove-Item data\ledger.db
exit 2 · BLOCKED: data/ledger.db is the lifetime credit ledger: never delete, move or overwrite it. …
> .\.venv\Scripts\python -m pytest
exit 0  (allowed)
Stop hook → pytest: 235 passed · exit 0
```

Hooks load when a Claude Code session starts in the `video-agent` folder (or after opening `/hooks` once).

---

## 20. Testing

- **235 tests**, all offline: `tests/conftest.py` blocks sockets, so tests never use the network and never spend.
- Run: `.\.venv\Scripts\python -m pytest`
- Tests use their own small caps (30 / 15 credits) through the `ledger` fixture.

| Test file | Covers |
|---|---|
| `test_agent.py` | the loop, limits, stop statuses, cut-off handling, append-only history |
| `test_budget.py` | ledger, caps, approvals, fingerprints, double clicks, no double payment, restart safety |
| `test_tools.py` | schemas, guards, error texts, plan/approval/render flows |
| `test_subagents.py` | 13 tests: brief parts, clean context, report validation, cost counted and capped, failures |
| `test_hooks.py` | 32 tests: blocked calls exit 2, normal work exits 0, Stop hook logic, settings wiring |
| `test_higgsfield.py` | CLI provider: prices, submit once, unclear billing |
| `test_media.py` / `test_pauses.py` | editing, pause rules, checks |
| `test_mission.py` | Mission Control reading events |
| `test_telegram.py` / `test_services.py` / `test_texts.py` | bot, providers, program messages (az / en) |

Every incident fix (sections 15–16) has a regression test.

---

## 21. Real runs

14 projects in `data/jobs/` (8 delivered). Highlights:

### The Clockmaker's Granddaughter — `1223-1441-aac2` (slides 2 and 7)

25 s, photo-real. **8 min 27 s · 24 turns · 39 tool calls · 1 approval · 22.07 credits · $0.0215 model cost.**
Delivered: 24.47 s, 9:16, every automatic check passed.

| Time | Phase | What the agent did, and decided by itself |
|---|---|---|
| 0:01 | Plan | Loaded 6 skills (11 skill calls in the run), wrote the story, saved the plan 3 times until it fit 25 s (estimate 30 → 27 → 26 s) |
| 1:05 | Approval | One card: 8 pictures + voice = 18.07 credits; approved 3.9 s later; nothing paid before |
| 1:13 | Pictures · Voice | Made scene 4 first to set the look, recorded the voice (24.45 s: fits), then 7 pictures in parallel |
| 4:14 | Review | Looked at all 8, rejected 2; the guard blocked the redo until it asked again; auto-approved, 4 credits |
| 5:22 | Edit | r1: 24.47 s, 8 shots; every automatic check passed |
| 6:25 | Check | Watched its own frames, swapped a ghosting cross-fade for a cut; r2 passed and was sent at 8:24 |

**Critical path: 507.8 s.** The loop waits for every turn, so the path is the chain of turns; only pictures run in
parallel. Pictures + voice 206.2 s (40.6 %) · edit + checks, 2 renders 146.3 s (28.8 %) · model thinking 123.2 s
(24.3 %) · delivery 20.8 · user 3.9 · other 7.4 s.
Slack: of the 4 picture slots, scenes 3 → 8 were critical (104.4 s); the others had 21.8–47.2 s of slack. The voice
(20.5 s) needs only the plan but ran in series — running it in parallel would save up to 20.5 s. The r2 re-edit
(73.8 s) was the agent's own quality choice.

### First Fish: Sunrise at the Lake — `1224-1433-ab0a` (slides 1, 14, 15)

30 s, photo-real, emotional voices, grandfather and grandson at a misty lake. **Delivered r3 · 29.59 credits ·
32 turns · 48 tool calls · 11 sub-agent runs · 17,623 tokens kept out of the lead's context · model cost 4.40 ¢
(sub-agents 1.69 ¢).** One approval card: 10 pictures + voices for 22.53 credits.
**7 guard blocks, all recovered:** 6 on scene 10 ("same paid request already open" — one picture request stayed
unconfirmed, so the guard refused to pay twice) and 1 on scene 5 ("not approved exactly this"). The agent moved
the stuck shot to a new scene number (11) and still delivered.

### Lighthouse Keeper — `1224-1421-f0f9`

10 s, the first real run with sub-agents. Model cost 2.47 ¢.

### Clock Tower — `1223-1407-c9ff`

The stuck run before the fixes (section 16). 8.97 ¢, never delivered.

---

## 22. Security rules

- API keys live **only** in `.env`; it is never committed, printed or shown in chat.
- The Higgsfield login token is never printed.
- Telegram errors never contain the URL (it holds the bot token).
- The bot answers **one allowed chat ID** only.
- **User text cannot pose as a program note:** `prompts.py` wraps user text so it cannot pretend to be a system
  message (prompt-injection guard).
- Tests never use the network or spend anything.
- Paid generation only after the user's approval, with a ledger hold, in one place, never retried.
- Old renders are never overwritten; each edit is a new `rN`.

---

## 23. How to run it

From `C:\Users\19ism\video-agent` in PowerShell:

```powershell
.\.venv\Scripts\python -m video_agent doctor            # installation check; --online also tests the keys
.\.venv\Scripts\python -m video_agent demo tr           # voice + captions + editing, no keys and no model
.\.venv\Scripts\python -m video_agent run "..."         # the agent in the terminal (--voice FILE, --new)
.\.venv\Scripts\python -m video_agent telegram          # the bot (+ Mission Control on 127.0.0.1:8765)
.\.venv\Scripts\python -m video_agent mission           # only the live page (?job=ID&replay=8)
.\.venv\Scripts\python -m pytest                         # 235 offline tests
```

New machine: `npm install --prefix .\vendor\higgsfield "@higgsfield/cli@1.2.2"`, then `hf.exe auth login`,
`workspace list`, `workspace set <id>`.

Network note: on the home Wi-Fi `api.telegram.org` is blocked; use a phone hotspot or VPN. The bot connects by
itself when the network opens.

---

## 24. File structure

```
video-agent/
  CLAUDE.md               project rules for Claude Code
  .env / .env.example     keys (never shown) / template
  .claude/
    settings.json         Claude Code hooks
    hooks/                pre_tool_use.py, stop_tests.py
    skills/               14 editing skills (SKILL.md)
  video_agent/
    agent.py              the loop: model -> tools -> results, stopping conditions
    tools.py              14 tool schemas + ToolExecutor (all guards)
    subagents.py          4 sub-agents: contracts + runner
    prompts.py            system prompt (goals, director's rules, skills, boundaries, sub-agents)
    skills.py             names/descriptions always loaded, bodies via load_skill
    budget.py             approvals + lifetime credit ledger (SQLite)
    jobs.py               one folder per video
    studio.py             chat events -> agent runs
    texts.py              every fixed program message (az / en)
    mission.py            Mission Control server; web/mission.html the page
    telegram_bot.py       listening thread + worker thread, buttons, uploads
    render.py             camera moves (OpenCV), transitions, captions, loudness, checks
    pauses.py timing.py captions.py media.py llm.py trace.py config.py doctor.py selftest.py console.py
    providers/            base, higgsfield (pictures + Eleven v4), Groq STT, Cloudflare, Piper + mock (demo)
  tests/                  235 offline tests
  data/
    jobs/<id>/            job.json, messages.json, events.jsonl, images/, audio/, renders/, checks/
    ledger.db             credit ledger (never reset)
  assets/                 music, fonts
  docs/                   Video_Agent_Presentation.pptx, this guide
```

---

## 25. The presentation, slide by slide

15 slides in 4 sections. Each entry: the **message** of the slide, what is **on** it, and **what to say**.

### Slide 1 — Title: Video Agent
- **Message:** one idea in, a finished video out; three ideas run through the talk.
- **On it:** title, "The LLM decides the path · Code enforces the limits · Errors become feedback", built with
  DeepSeek (Anthropic SDK) · Higgsfield (Nano Banana Pro, Eleven v4) · FFmpeg / OpenCV; a First Fish picture.
- **Say:** "You send one idea to a Telegram bot, and an AI agent writes the story, orders the pictures and the
  voice, edits the video and sends it back. The picture is from our latest video, First Fish."

### Slide 2 — One message in, a finished video out
- **Message:** a real run end to end.
- **On it:** the user's Clockmaker message → agent run (24 turns, 39 calls, 8 pictures + voice, 1 approval) →
  delivered (24.47 s, 9:16, photo-real, all checks passed). Stats: 14 projects · 302 turns · 415 calls · $0.4464 ·
  235 tests. (The picture is the First Fish boy; the text describes the Clockmaker run.)
- **Say:** "The message on the left is all the user typed… Across fourteen projects: 302 turns, 415 tool calls,
  44.64 US cents in total, sub-agents included. 235 automated tests, no network, no credits."

### Slide 3 — Architecture
- **Message:** supervisor–worker; deciding, doing and checking are separated.
- **On it:** agent loop, 9 role boxes (workers white, reviewers teal, 4 with violet sub-agent borders), the line
  **"sub-agent brief = objective · output · sources · boundaries"**, patterns list, guardrails band, state on disk.
- **Say:** "One lead agent decides… four roles can start a sub-agent: a separate model call with its own clean
  context and a written brief — objective, output, sources, boundaries. Its only tool is report. The lead keeps the
  whole plan in one context because making a video is sequential."

### Slide 4 — An agent, not a workflow *(the most important slide)*
- **Message:** the code never fixes the order of steps.
- **On it:** workflow script vs our loop; project rule from CLAUDE.md.
- **Say:** "The loop does not even know what a video is. The model decides the order every turn from the results
  it sees. That is why it can ask, re-plan or retry."

### Slide 5 — Proof from the logs
- **Message:** same agent, four requests, four different paths.
- **On it:** tool-call chart (all 14 projects) and the Bench / Zeekr / Clockmaker / Tea table.
- **Say:** "Bench: it shortened its own script three times. Zeekr: the image service went down and it re-planned.
  Clockmaker: it rejected two of its own pictures. Tea: it saw the budget was too low and asked first."

### Slide 6 — Anatomy of one turn
- **Message:** a turn = model reply + tools; a run ends from facts, never from the model's words.
- **On it:** 4-step cycle; end states DONE / WAITING / LIMIT / CUT OFF / STOPPED; parallel calls; append-only
  history; wrap-up note.
- **Say:** "If a reply was cut off, we do not run its calls, because the last one may be incomplete; the model
  gets a note and tries again, at most three times, so the user never types continue."

### Slide 7 — One run, phase by phase
- **Message:** a complete real run and its critical path.
- **On it:** phase strip (0:00 → 8:24), phase table, critical path 507.8 s with shares and slack.
- **Say:** "From my approval on, the agent worked alone… Pictures and voice are 41 % of the critical path, the
  model's thinking only 24 %. The clearest optimisation: run the voice beside the pictures, saving up to 20.5 s."

### Slide 8 — Hard limits live in code
- **Message:** the prompt explains, the code enforces.
- **On it:** 40 turns · $0.05 · 25 min · 20 pictures · 250 credits · 40 per video · 16,000 tokens · 5 attempts;
  headless runbook band (depth 2, named stops, wrap-up, one ✅, reserved credits, crash answer).
- **Say:** "These numbers are in the code, not in the prompt, so the model cannot argue past them. Recursion depth
  is two: a sub-agent can only answer with its report."

### Slide 9 — Every tool call passes four gates
- **Message:** schema → guard → execute → verify, with real error messages; plus real hooks as proof.
- **On it:** 4 gate cards with real log messages; band "Soft rules explain · hard rules enforce"; **terminal panel
  with real hook output** (exit 2 for `.env` and `generate create`, Stop hook 235 passed).
- **Say:** "The guard works like a PreToolUse hook, the verify gate like a Stop hook. We also use real Claude Code
  hooks for the sessions that build this project — this box is their real output, not a mock-up."

### Slide 10 — Tokens and cost
- **Message:** context is a scarce resource.
- **On it:** cost chart for 14 projects; $0.4464 total, 5.58 ¢ per delivered video; how tokens stay low.
- **Say:** "Tower cost 8.97 cents and never finished; after the fix the same story cost 2.15. In First Fish the
  sub-agents read 17,623 tokens in their own contexts; the lead only got short reports."

### Slide 11 — Error handling: errors are answers
- **Message:** every failure goes back as `ERROR:` + what to try.
- **On it:** table of 5 failure types (16 / 7 / 4 / 2 / 1) with real messages and reactions; 30 · 0 · 0.
- **Say:** "We start with ERROR in the text because DeepSeek ignores the is_error flag. Zero double payments and
  zero broken videos sent."

### Slide 12 — Crashes and recovery
- **Message:** three real incidents, all handled.
- **On it:** Zeekr outage (recovered), Fisherman loudness (not shipped, fixed), Windows file lock (recovered,
  tested).
- **Say:** "The guard turned an outage into a re-plan. A strict check beats a pretty but broken video. State on
  disk makes a crash boring."

### Slide 13 — Fixing a stuck run: before and after
- **Message:** system-level error handling: three root causes, three fixes.
- **On it:** before/after table (Clock Tower vs Clockmaker) and the three fixes.
- **Say:** "It never delivered, and I had to type continue three times. After three fixes: 24 turns, 2.15 cents,
  one approval, delivered in 8 minutes 27 seconds. Every fix has a regression test."

### Slide 14 — Observability and takeaways
- **Message:** everything is recorded and visible live; four takeaways.
- **On it:** live screenshot (Telegram approval card + Mission Control at turn 6), two thumbnails (planning →
  finished: 32 turns · 48 calls · 11 sub-agent runs · 7 guard blocks), takeaways 1–4, "Bounded autonomy".
- **Say:** "The model decides the path, the code enforces the limits, errors are answers, and everything is
  recorded and tested. In the tutorial's words: bounded autonomy, freedom inside explicit guardrails."

### Slide 15 — Thank you for listening
- **On it:** three First Fish stills, "An LLM that decides · code that guards · errors that teach".
- **Say:** "These scenes are from First Fish, which the agent made by itself with the help of its four sub-agents.
  I am happy to take your questions."

---

## 26. Presenting: timing, live demo, checklist

**Timing:** about 1.5 minutes per slide → **20–25 minutes** for 15 slides. If short on time, shorten slides 6, 10
and 12; never skip slides 4 and 5 (the agent-vs-workflow proof).

**Optional live demos:**

1. **Hook block (5 seconds, safe, no keys shown):**
   ```powershell
   '{"tool_name":"PowerShell","tool_input":{"command":"Get-Content .env"}}' | .\.venv\Scripts\python .\.claude\hooks\pre_tool_use.py; "exit $LASTEXITCODE"
   ```
   Prints the BLOCKED reason and `exit 2`.
2. **Tests:** `.\.venv\Scripts\python -m pytest -q` (about 2 minutes, 235 passed).
3. **Mission Control replay** of a finished run: start `python -m video_agent mission`, open
   `http://127.0.0.1:8765/?job=1224-1433-ab0a&replay=8`.
4. **A live video** costs real credits (≈ 20–30 per video, 49.20 left) and takes 8+ minutes — better to show the
   replay and the finished video file.

**Checklist before presenting:**
- Open `docs\Video_Agent_Presentation.pptx`; speaker notes are in every slide.
- Have the First Fish and Clockmaker videos ready to play (`data\jobs\…\renders\`).
- For a Telegram demo: hotspot/VPN (home Wi-Fi blocks Telegram), start the bot with
  `python -m video_agent telegram`.

---

## 27. Prepared answers for questions

**Why is this an agent and not a workflow?**
No step order exists in the code. The loop only checks limits, calls the model and runs the tools the model chose.
The logs show different paths for different requests (slide 5), including asking, re-planning and stopping.

**Why DeepSeek and not Claude?**
Cost during the test phase: all 14 projects cost 44.64 cents. We use the official Anthropic SDK against DeepSeek's
Anthropic-compatible endpoint, so switching to Claude is one line in `.env` (`PROVIDER=claude`).

**What stops the agent from spending all the money?**
Code, not the prompt: a lifetime ledger with a 250-credit cap and 40 per video, a hold before every paid call,
approvals tied to the exact text/voice/price, unknown price = blocked, one paid call site, never retried.

**What if the model hallucinates a tool argument?**
The strict JSON schema rejects it before anything runs, and the model gets an `ERROR:` message saying exactly what
to fix (input failures: 1 in 14 projects, fixed in the next turn).

**What are the sub-agents, and why only four?**
Separate model calls with clean contexts for narrow, read-heavy side tasks (reading skills, fitting the script,
judging pictures, judging frames). Each has a four-part brief and returns one checked report. The main work is
sequential, so more peer agents would only copy context around.

**Can a sub-agent go rogue or spawn agents?**
No. Its only tool is `report`; it cannot call tools or agents (depth 2), never spends credits, and its cost counts
toward the run's $0.05 cap. It only advises; automatic checks decide.

**How do you avoid paying twice?**
Each item is bought once per approval. If a request's outcome is unclear, credits stay reserved and the same
request is blocked ("already open"). In First Fish the guard blocked one unclear request six times.

**What happens if the program crashes mid-run?**
All state is on disk. On restart, every open tool call is answered with "restarted, check the status first", so
the model checks instead of repeating paid work.

**How do you know the video is good?**
`render_video` measures its own output (gaps, loudness, sync, frozen/black frames, captions, length) and a failed
edit cannot be sent. The video critic and the agent also look at the frames.

**What is the critical path, and how would you speed it up?**
507.8 s in the Clockmaker run. Pictures + voice are 41 %. The voice ran in series though it needs only the plan;
running it in parallel with the pictures saves up to 20.5 s.

**How is prompt injection handled?**
User text is wrapped so it cannot pose as a program note; the bot answers one chat only; secrets never enter the
prompt.

**What are the Claude Code hooks for, if the agent already has gates?**
The gates protect the running bot. The hooks protect the development sessions: Claude Code cannot read `.env`,
print the login token, spend credits by hand, delete the ledger or old renders, or finish while tests fail.

**How much did it all cost?**
Language model: $0.4464 for 14 projects. Higgsfield: 200.80 of the 250 test-phase credits.

---

## 28. How the project covers the course rubric

| Rubric topic | Where it is covered |
|---|---|
| Pattern selection, topology | Supervisor–worker, orchestrator–workers, parallel, evaluator–optimizer, blackboard (slide 3, §4) |
| Decider / doer / checker separation | Lead agent / worker tools / reviewers + automatic checks (slide 3) |
| Agent vs workflow | Loop with no step order + log proof (slides 4–5, §3) |
| Sub-agents and delegation contract | 4 sub-agents, brief = objective · output · sources · boundaries, schema-checked report (slide 3, §7) |
| Context isolation, token management | Skills on demand, sub-agents, file references, caps (slide 10, §17) |
| External state, checkpointing | Job folder + ledger on disk (slides 3, 12) |
| Instructive errors | `ERROR:` + what to try, 5 labels, 30 failures (slide 11, §14) |
| Idempotency | Bought once, unclear billing held, never retried (slides 9, 12) |
| Verification | Automatic checks; failed edit cannot be sent (slide 9, §13) |
| Human in the loop | One approval card per video (slides 2, 7, 8) |
| Critical path and slack | Clockmaker 507.8 s analysis (slide 7) |
| Hard limits, headless runbook | Slide 8, §10 |
| Hooks (PreToolUse exit 2, Stop) | Real scripts + real output on slide 9 (§19) |
| Observability | events.jsonl + Mission Control (slide 14, §18) |
| Testing | 235 offline tests, regression test per fix (§20) |

---

## 29. Known limitations (honest list)

- **The voice runs in series** with the pictures although it only needs the plan (up to 20.5 s lost per run).
- **Sub-agents are single-pass advisers**, not full agent loops of their own (by design: depth 2).
- **No step-graph (DAG) drawing** in the deck; the phase strip and critical path on slide 7 stand in for it.
- **DeepSeek ignores `is_error`**, so errors are marked with `ERROR:` in the text.
- **Telegram is blocked on the home Wi-Fi**; a hotspot or VPN is needed.
- **Higgsfield login expires** from time to time and must be renewed (`hf auth login`); this matters for a server.
- **Slide 2** pairs the First Fish picture with the Clockmaker run's text (a deliberate choice).
- **Runs on one PC for now;** moving to a server is a later step (long polling needs no domain).

---

## 30. Glossary

| Term | Meaning |
|---|---|
| Turn | One model reply plus the tools it asked for |
| Run | Turns repeated until a stop condition (DONE, WAITING, LIMIT, CUT OFF, STOPPED) |
| Tool call | One `tool_use` block the model writes; executed by `ToolExecutor` |
| Sub-agent | A separate model call with a clean context and one `report` tool |
| Delegation contract | The sub-agent brief: objective · output · sources · boundaries + report schema |
| Guard | Code that blocks a call (budget, approval, duplicate) — a PreToolUse-style gate |
| Verify gate | Automatic checks after rendering — a Stop-style gate |
| Ledger | SQLite database of approvals and credit spends; never reset |
| Fingerprint | Hash that ties an approval to the exact text, voice and price |
| Hold | Credits reserved before a paid call |
| rN | Render number N; every new edit is a new rN, old ones are never overwritten |
| Skill | A `SKILL.md` craft guide, loaded on demand |
| Mission Control | The live web page that draws `events.jsonl` |
| Critical path | The longest chain of dependent steps in a run (507.8 s for Clockmaker) |
| Slack (float) | How much a step could be delayed without making the run longer |
| LUFS | Loudness unit; target −14 LUFS |
| Hook (Claude Code) | A script Claude Code runs before a tool call (PreToolUse) or when it wants to stop (Stop); exit 2 blocks |
