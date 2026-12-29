---
name: platform-export
description: Fit a video to TikTok, Reels, Shorts, YouTube or a square feed - format, length, safe areas, caption text. Use when the user names a platform or asks for another format.
---

# Platforms

| Target | `aspect` | Good length | Notes |
|---|---|---|---|
| TikTok, Instagram Reels, YouTube Shorts | 9:16 | 30 to 60 s | Default |
| YouTube, websites, TV | 16:9 | 45 to 120 s | Wider shots, calmer rhythm |
| Instagram or Facebook feed | 1:1 | 20 to 45 s | Keep subjects central |

The program always exports 30 frames per second, H.264 and AAC, at full HD size, ready to upload.

## Safe areas in 9:16
The app covers the top 12 percent, the bottom 20 percent and a strip on the right with its own buttons and text. Captions are already placed outside these areas. Keep faces, key objects and anything that must be seen out of them as well.

## Changing the format of an existing video
Pictures are made for one format. A vertical picture in a wide frame loses most of its height. When the user asks for another format, save the plan with the new `aspect` and generate the pictures again with prompts rewritten for that frame. The voiceover stays valid.

## Post text
If the user asks for a description or hashtags, send it as text, not inside the video:
- First line: the hook, under 80 characters.
- One or two sentences, then 3 to 5 specific hashtags in the language of the video.

## Limits
- Telegram accepts videos up to 50 MB from bots. A one-minute video is usually below 20 MB.
- Pictures are AI-made. TikTok, Instagram and YouTube ask for the AI label on realistic-looking scenes. Mention it once when the style looks realistic.
