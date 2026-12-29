---
name: voice-acting
description: Make the narration sound like real people instead of a machine - give characters their own voices, place short acting tags, keep the natural pace. Use when writing narration and again before request_approval.
---

# Voice acting

## Why a voiceover sounds robotic
- One voice reads everything, also a crowd's shout or a child's question.
- Long descriptions in `delivery` ("low, tense, slightly curious") that the voice cannot act.
- Text written to be read, not said.
- A recording sped up or slowed down afterwards.

## The cast
- The narrator tells. A character's own words go on their own line: `@name: words`. The name is one word of letters, digits or underscore: `@kerem`, `@ogretmen`, `@kalabalik`.
- Write the line itself, not a report of it. Not "Kerem bağırdı: Sınav yok!", but a narrator line "Kerem kapıya koştu." and then `@kerem: Sınav yok!`.
- Two or three speakers besides the narrator are enough for a short video. A crowd is one voice that says what the crowd says.
- Every speaker needs a different voice, and the program refuses two speakers with the same voice. Pass the same `cast` to `request_approval` and to `generate_voiceover`, with an entry for every speaker that `save_plan` lists.
- Choose by the voice list: the labels give a female or male name, and ainsley is certainly young, warm and female. For a child, take a light, young voice; for a teacher or a father, a deeper one. If the user names voices, use those.
- More speakers do not cost more: the price depends on the number of characters only.
- A scene's narration may mix narrator and character lines, one per line, in speaking order.

## Acting tags
- `delivery` is the tone the scene opens with, in one to three English words: `excited`, `sad`, `curious`, `nervous`, `warm`, `tense`, `calm`, `whispers`. The program puts it in front of the scene's first line.
- Inside the text, a tag in square brackets acts out a moment: [laughs], [sighs], [whispers], [excited], [curious], [sad], [nervous], [surprised], [crying], [sarcastic], [gasps], [exhales]. Put it right before the words it colours. Tags are always English, also in Turkish or Russian narration. They are not spoken and never appear in captions.
- Most sentences need no tag. One tag in a sentence at most, and only where the feeling changes.
- Never write "neutral", "narrative", "professional" or "normal". They produce exactly the flat sound to avoid.

## Text that sounds alive
- Short sentences people really say, with the words they would use: "Aaa!", "Hadi ya!", "Ciddi misin?", "Wait... what?".
- An exclamation mark for real excitement, a question mark for a real question.
- Never add an ellipsis, extra full stops or empty lines to make a pause: the program shortens every pause anyway, and they only make the voice drag. For a moment that must land, set `dramatic_pause` on the scene.
- Spell out numbers, dates and abbreviations the way they are said.

## Pace and length
- Record at `speed` 1.0. The program can stretch a finished recording only a little, because more than that sounds artificial.
- Make the length right in the text before approval. The program shortens every pause after recording, so do not plan length with silence: if the video is too short, add a sentence or a scene. Never slow the voice down.

## Example (Turkish, a 3-scene school story)
Each block is one scene's `narration`, with line breaks between the speakers.

```
scene 1, delivery "tense":
Sınav sabahı. Herkes kapının önünde bekliyor.
@kerem: [nervous] Hiç çalışmadım ya.

scene 2, delivery "surprised":
Kapı açıldı. Öğretmen gülümsedi.
@ogretmen: [warm] Bugün sınav yok.

scene 3, delivery "excited":
@elif: [gasps] Gerçekten mi?!
@kerem: [laughs] Yaşasın!
O gün sınıf ilk kez gülerek dağıldı.
```

Here the narrator, Kerem, the teacher and Elif each have a different voice in `cast`.
