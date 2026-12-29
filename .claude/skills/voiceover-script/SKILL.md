---
name: voiceover-script
description: Write narration that sounds spoken, in Turkish, English, Russian or Azerbaijani, with the right length for the planned time. Use when writing or changing any narration.
---

# Voiceover script

## Length
Speaking speed at `speed` 1.0, pauses included:

| Language | Characters per second | 45 seconds is about |
|---|---|---|
| Turkish | 14 to 15 | 640 characters, 85 to 95 words |
| English | 15 | 670 characters, 110 to 120 words |
| Russian | 13 to 14 | 600 characters, 85 to 95 words |
| Azerbaijani | 13 to 14 | 610 characters, 85 to 95 words |

`save_plan` returns an estimate. If the user named a length, it is a promise: the estimate must be within 5 percent of it (a 30-second video lands between 28.5 and 31.5 seconds, never at 27.7). Without a named length, 15 percent off is acceptable. Otherwise cut or add content and save again. The estimate already counts the short pauses between sentences and speakers that remain after the program shortens them. Do not write too much and then rush it with `speed`: a stretched voice sounds artificial. After recording, a `speed` between 0.95 and 1.05 may fine-tune the length; anything more is fixed in the text.

Character lines (`@name: ...`) count like narration. Voice tags in square brackets are not spoken and do not count for the time.

## Sound spoken
- One thought per sentence. Mostly 5 to 12 words, with a very short one after a long one.
- Verbs carry the line. Cut adjectives that the picture already shows.
- Read it in your head at talking pace. If you need a second breath, split it.
- Address the viewer at most once or twice.
- No stage directions, scene numbers, emoji or hashtags: everything in `narration` is read aloud and shown as captions. The only exceptions are `@name:` at the start of a character's line and short acting tags in square brackets, as the voice-acting skill describes.
- When someone in the story speaks, give them their own line and voice (voice-acting skill) instead of having the narrator quote them.

## Write for the voice engine
- Spell out what could be read wrongly: "on iki bin yıl", "twelve thousand years", "двенадцать тысяч лет". Same for dates, units, percentages and abbreviations.
- End every scene with a full stop, exclamation mark or question mark. The program sets the pause after it; never add "..." or empty lines to make one.
- Commas are breaths. Use them where a speaker would breathe, not only where grammar wants one.
- Foreign names: use the spelling that leads to the right sound in the narration language, if the normal spelling would be misread.

## Emotion (`delivery`)
Every spoken scene needs one. A flat voice ruins a good story.
- Write one to three short English words the voice knows: "excited", "sad, quiet", "whispers", "nervous", "warm". Long descriptions like "low, tense, slightly curious" are not acted; they flatten the voice.
- Find the curve first: where does it start, where is the peak, how does it end? Neighbouring lines may share an emotion; the whole video must not have only one.
- The voice acts the words out literally, so write how it should sound, not what the scene means: "whispers" works, "the turning point" does not. Words it knows well: whispers, sighs, laughs, excited, curious, warm, sad, crying, sarcastic, nervous, surprised, calm.
- A change inside a scene goes into the text as a tag at that moment, such as [laughs] or [sighs] (voice-acting skill).
- Use the same wording again when the emotion stays the same. Keep it short: the voice service charges for these characters too.
- The words must support the feeling. "He was sad" cannot be acted; "He left the lamp on. Just in case." can.
- Short sentences and a real question give the voice room to act.
- One strong moment is enough. If everything is dramatic, nothing is.
- Avoid "neutral", "professional", "normal": they produce the robotic sound the user does not want.

## Language notes
- **Turkish:** natural spoken order, "-dı" past tense for stories instead of "-mıştır", which sounds like an encyclopedia. Say "sen", unless the user wants a formal tone. Check ı/i, ş, ç, ğ, ö, ü.
- **English:** contractions ("didn't"), active voice, concrete nouns.
- **Azerbaijani:** spoken forms, "-dı" past tense, real Azerbaijani words instead of Turkish ones (indi, yox, sonra, çox). Check ə, ğ, ı/i, q, x, ş, ç.
- **Russian:** past tense with clear subject, few participle constructions, write ё where it belongs.

## Split across scenes
Each scene's narration must make sense while its picture is on screen. Never break a sentence between two scenes, except for a deliberate cliffhanger. The last line should be one you could stop on.
