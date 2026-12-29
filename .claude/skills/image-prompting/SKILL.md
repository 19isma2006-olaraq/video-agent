---
name: image-prompting
description: Write picture prompts that give the right subject, framing and a matching look, and repair pictures that came out wrong. Use before generate_image.
---

# Picture prompts

The image model knows nothing about the story. It sees your prompt plus the plan's style text. Write plain English sentences, not keyword lists.

## Order (the beginning counts most)
1. Subject and what it is doing.
2. Place and the two or three things that define it.
3. Framing: shot size, angle, where the subject sits in the frame.
4. Light and time of day, if this scene differs from the style text.
5. Mood in two or three words.

40 to 90 words are enough. Longer prompts lose the subject.

> An old lighthouse keeper with a white beard and a long yellow raincoat climbs a narrow spiral staircase, one hand on the iron railing, a brass lantern in the other. Curved stone walls, a small window with rain outside. Medium shot from slightly below, the keeper in the middle of a vertical frame with empty wall above. Warm lantern light against cold blue darkness. Determined, quiet.

## Rules
- Describe what is there. Writing "no people" often adds people; write "an empty beach" instead.
- One moment, one main action. Two actions in one sentence produce two bodies.
- No quoted words, signs or books with readable text: letters come out broken. End with "The image contains no lettering." when a sign or screen would be natural.
- Characters: use `[name]` from the plan. Do not describe them again in other words.
- Never name living artists, studios or film titles. Describe the look instead.

## Keep the series together
1. Make the picture that shows the style and the main character most clearly. Look at it. If the style or character is wrong, fix the plan now, while only one picture exists.
2. Generate the others with `reference_scene` pointing to it. Request them in one turn. This order also holds when one approval covers all pictures.
3. For a scene that should look deliberately different (a memory, a map), use no reference.

The reference also pulls composition. If pictures become too similar, change shot size and place clearly in the prompt, or drop the reference for that scene.

## Repair
| Problem | Change |
|---|---|
| Wrong or missing subject | Move it to the first words, remove competing objects |
| Extra limbs, broken hands | Hide hands (pockets, behind an object), wider shot, simpler pose |
| Two copies of the character | "a single ...", one action, less about the background |
| Too busy | Cut objects, "simple background, large clean shapes" |
| Wrong framing | State shot size and what is visible at the edges |
| Garbled letters | Remove the thing that carries text |

Change one or two things at a time. If pictures cost credits, repair only what a viewer would notice, and first try another crop, motion or position in the story. After two failed repairs, choose another way to show the same idea.
