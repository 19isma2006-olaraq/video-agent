---
name: pacing
description: Control rhythm, scene length and silence so a video of still pictures never drags. Use when planning scene lengths and before rendering.
---

# Pacing

Scene length follows the narration: a picture stays until the next scene starts speaking. You control rhythm through how much each scene says, through `dramatic_pause`, and through the change into the next scene.

## Pauses are set by the program
After every recording the program shortens every silence over 0.25 s to a fixed length: 0.15 s inside a sentence, 0.18 s between sentences, 0.22 s at a scene change, 0.40 s at the very end. You cannot lengthen them, and the edit is refused if the narration has more than 0.40 s of silence anywhere.

- `dramatic_pause: true` on a scene keeps 0.35 s of silence after it. Use it at most three times per video, directly **after** a line that must land.
- `hold_seconds` is only for a scene with empty narration (a silent picture, 1 to 3 s). A spoken scene with `hold_seconds` is refused.

## Numbers that work for short vertical video
| Part | Length on screen |
|---|---|
| First picture | 2 to 3 s |
| Build-up pictures | 2 to 5 s |
| Turning point | 3 to 5 s, with `dramatic_pause` |
| Last picture | 3 to 4 s |

- A scene over 5 seconds is cut by the program into a wide and a closer shot of the same picture at a sentence start. Better: split the narration into two scenes with two pictures.
- Under 1.5 seconds the viewer cannot read the picture. Use it only in a deliberate fast run of three or more.

## Shape the rhythm
- Vary lengths. Equal scenes feel like a slide show.
- Go faster before the turn and slower on it. Contrast makes the moment, not effects.

## When the render comes back
Read the `timeline` in the result:
- Any scene over 5 s or under 1.5 s: is it on purpose?
- Three neighbours of nearly the same length: move a sentence to the next scene.
- Too long overall: cut a whole weak scene before trimming words everywhere.

Changing `dramatic_pause` does not need a new recording; the program re-cuts the pauses of the same voice. Changing narration does: then the voice must be recorded again, which costs credits.
