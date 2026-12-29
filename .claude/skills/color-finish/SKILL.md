---
name: color-finish
description: Pick the final colour treatment and vignette so all pictures feel like one film. Use before render_video.
---

# Colour finish

Grading can tie pictures together. It cannot rescue a picture that does not belong: regenerate that one.

| `color` | Effect | Use when |
|---|---|---|
| `none` | Untouched | The pictures already match and look right |
| `rich` | Slightly more contrast and saturation | Default for painterly and storybook styles |
| `warm` | Golden shift | Memory, home, food, summer, nostalgia |
| `cool` | Blue shift | Night, sea, winter, technology, mystery |
| `soft` | Lower contrast, calmer colour | Sad, gentle or children's stories |

## Deciding
- Look at the contact sheet as a whole. Which temperature do most pictures share? Support it, do not fight it: a warm grade on blue night scenes turns them muddy green.
- If a story changes mood from cold to warm, use `none` or `rich` and let the pictures carry the change.
- The house style arrives already graded. Stay with `none` or `rich`.
- `vignette` true pulls the eye to the centre. Good for stories, portraits and dark scenes. Leave it off for bright explainers, collage on paper, and pictures with important corners.

## Check in the frames
- Skin looks like skin, white looks white (not yellow or blue).
- Dark scenes still show shapes on a phone in daylight. If not, regenerate the picture with more light rather than changing the grade.
