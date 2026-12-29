---
name: audio-mix
description: Choose the voice, speaking speed and background music, and judge the sound of the result. Use before generate_voiceover and render_video.
---

# Voice and music

## Voice
- The voice must speak the narration's language. Match it to the story: calm and lower for history and drama, clearer and brighter for explainers and children.
- If the user wants a kind of voice that is not available, say so and offer the closest one.
- Keep one narrator voice for the whole video. Characters who speak get their own, different voices through `cast` (voice-acting skill).
- `speed`: 1.0 is the default and usually the best. The tool shows the allowed range; when the program stretches the finished recording, it is only 0.95 to 1.05, because more sounds artificial. Fix a wrong length in the text, not with speed.
- The narration must be final before recording. With a paid voice, every new take costs credits, so check names, numbers and the last line first.

## Music
- `get_project_status` lists the available tracks. If there are none, use null. Never mention music that is not there.
- Choose by file name and mood. If no track fits, no music is better than wrong music.
- `music_level`: `low` sits under narration and is right for almost everything. `medium` only for videos with little speech.
- The music is turned down automatically while somebody speaks.
- If the user asks "without music", pass null and render again. Nothing else has to change.

## Silence
A short pause after a strong line (`dramatic_pause` on that scene) is worth more than a sound effect. The program lays quiet room tone under the voice, so a pause is never dead silence, and mixes the result to -14 LUFS.

## Reading the check
The program masters the sound to about -14 LUFS with a true peak below -1 dB, which is what TikTok, Reels and Shorts expect. If `inspect_video` reports dead air or a wrong level, look at the cause: an unintended empty scene, a missing voiceover segment or a wrong track.
