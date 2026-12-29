---
name: quality-review
description: Judge pictures and finished videos like a strict editor and decide what to redo. Use after inspect_images and after inspect_video.
---

# Quality review

Look first, then compare with what the user asked for. Passing the technical check is the minimum, not the goal.

## Pictures
Go through the sheet one by one:
1. **Right content?** Would somebody who only hears this line accept this picture?
2. **Clean?** Faces, hands, number of limbs, doubled characters, stray letters.
3. **Same film?** Same style, palette and level of detail as the neighbours. Same character: hair, clothes, age.
4. **Usable?** Subject clear of the caption band and the edges, readable at thumbnail size.
5. **Different enough?** No two neighbours with the same shot.

Redo what fails 1, 2 or 3. For 4 and 5, first consider another camera move, caption position or a change elsewhere. A small flaw in a picture that is on screen for three seconds can stay.

## Video
Look at the frames from `inspect_video`:
- Does the first frame make you curious?
- Are captions readable in every frame, and is nothing important hidden?
- Do transition frames look intended, not like an error?
- Does the last frame feel like an ending?

Then read the numbers: `failures` must be empty. Compare the duration with the request.

## Deciding
- Fix the biggest problem first and change as little as possible. Editing choices are free. One picture is cheap. A new voiceover may cost credits.
- Render again only with a concrete improvement in mind. Two or three renders are normal; more means that the plan is the problem.
- Stop when the remaining flaws are ones the user would not notice. Do not chase perfection with the user's money and time.
- If something could not be fixed, deliver the best version and say exactly what is not right.

## Requests for changes
Change only what was asked for. Keep every other picture, the voice and the edit settings of the last render, then check that the new version differs only where it should.
