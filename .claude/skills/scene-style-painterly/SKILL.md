---
name: scene-style-painterly
description: The user's house style for pictures - clean, simplified, hand-painted animation background with rich cinematic colour. Default look unless the user asks for another; also lists alternative styles.
---

# House style: cinematic painterly

Large, clean, simplified shapes like a hand-painted animation background, finished with the deep, saturated colour of a graded film frame. Use it unless the user asks for a different look.

## Style text for the plan
Copy this into `save_plan.style` unchanged:

```
Clean simplified painterly illustration, like a hand-painted animation background with the colour depth of a graded film frame. Large confident shapes and low detail: foliage as unified masses, terrain and buildings as simple clean planes, no outlines, no speckled texture. Rich, deep, saturated but believable colour: emerald greens, turquoise to cobalt water, warm cream stone, clear blue sky. Full tonal range with deep coloured shadows, never flat black or muddy grey. Warm directional light from behind and slightly to the side, luminous rims on upper edges, cool blue-violet shadows opposite. Foreground and middle ground crisp and clear, haze only in the far distance. The image contains no lettering.
```

For night, storm or interior scenes, keep the text and describe the light in the scene prompt ("lit only by a brass lantern, deep blue night around it"). The warm against cool logic stays.

## Prompts in this style
- Keep the scene description short. Long descriptions push the model into busy detail.
- Subjects get a generous size, few internal details and a clear separation between lit and shaded side.
- Do not use: photorealistic, HDR, 8k, ultra detailed, intricate, brushstrokes, lens flare, camera names.

## Reject a picture if you see
- Dotted or speckled texture on grass, leaves or rock
- Dark outlines around objects
- A milky veil over the foreground, or areas of pure black
- Clearly more or less detail than the reference picture
- A subject that looks pasted in: its shadow falls differently from the rest

## Editing
These pictures arrive already graded. Use `color` "none" or "rich", nothing stronger.

# When the user wants another look
Write one style text of the same kind: medium, shape language, palette, light, level of detail, texture. Starting points:

- **Editorial collage:** warm cream paper, monochrome halftone cut-outs with rough edges, one accent colour, soft paper shadows. For facts and history.
- **Paper diorama:** miniature layered cardboard sets, torn edges, one accent colour, warm side light, shallow depth of field. For history and fairy tales.
- **Cinematic storybook:** hand-painted 2D characters with clear expressions, muted jewel tones, warm light against deep shadow. For stories with people.
- **Photographic documentary:** natural light, realistic materials, restrained colour, 35 mm look. Not for real people or real news events.
- **Children's picture book:** rounded shapes, friendly faces, bright flat colours, soft even light.

Keep one style for the whole video.
