---
name: transitions
description: Decide between cuts and transitions, and choose one that means something. Use before render_video.
---

# Transitions

The cut is the standard. A transition is punctuation: it tells the viewer that time, place or feeling changes. If everything is emphasised, nothing is.

| `transition` | Meaning | Typical use |
|---|---|---|
| `cut` | And now this | 60 to 80 percent of all changes |
| `crossfade` | Time passes, gentle link | Calm stories, memories |
| `dip_to_black` | End of a chapter, loss | Before or after the turn. Once |
| `flash` | Shock, memory, lightning | Once at most |
| `slide_left`, `slide_up` | Next item, next step | Lists, journeys, explainers |
| `wipe` | Classic "meanwhile" | Playful or retro pieces |
| `circle` | Focus, storybook feeling | Children's stories, endings |
| `zoom` | Energy, a jump into the next place | Fast videos; looks empty on plain skies |
| `blur` | Quick whip to somewhere else | Energetic pieces |

## Rules
- Use at most two kinds of transition besides `cut` in one video.
- Match the tone: documentary and emotional pieces live on cuts and crossfades. Slides, zooms and blurs belong to lists and upbeat pieces.
- `transition_seconds`: 0.3 for energetic, 0.4 to 0.5 for normal, 0.6 to 0.7 for calm. One value applies to the whole video.
- The spoken line of the next scene starts together with the transition, so long transitions hide the new picture during its first word.
- Keep movement going: a scene panning left flows into `slide_left`.
- Very short scenes (under 2 seconds) get cuts only.

The entry you give for a scene is the change **into the next** scene. The last scene's value is ignored.
