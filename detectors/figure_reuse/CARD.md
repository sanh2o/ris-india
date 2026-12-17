# figure_reuse 0.1.0

**Status:** development, pass 2 level 5. Results are private (`~/risdata/assets/figures.db`). Not approved for the preregistered sample, and not shown on the dashboard or the public site.
**Signal tier:** T1 (proposed)

## What it does

Finds the same photograph shown twice in one paper's figures. Figures are cut into panels along blank gutters; photographic
panels are compared in pairs and with themselves, as they are and mirrored, at any rotation (OpenCV SIFT features, one
rotation/shift/scale by RANSAC, then pixel agreement of at least 0.94 over the matched region). Local only.

It says a region repeats, not why. Kept but not flagged: enlargements, merged channels, schematics and maps, image-processing
papers, captions that mention reuse, and smooth regions (mostly drawings, but also some X-rays and blots).

## Measured performance (2026-12-17)

| Test | Result |
|---|---|
| 1,000 unseen papers (archive 60), final settings | 11 flagged; Claude looked at each: 9 show a repeated image, 2 do not (a bar's fill pattern, a window title bar) |
| Of those 9 | most have an ordinary reason (time lapse, annotated copy, colour channels, a profile chart); about 3 need a person |
| Archive 1 (partly used for tuning) | 8 of 1,000 flagged |
| Planted copies, one panel from each of 74 papers (about 11 are drawings, not photographs) | 61 of 74 matched; only about 29 of 74 have enough grain to be flagged, the rest are set apart as "smooth" |
| Planted: mirrored / turned / resized to 90% / half shared / side by side in one panel | 62 of 74 / 62 of 74 / 62 of 70 / 55 of 69 / 57 of 74 matched |
| Papers retracted for image duplication whose figures are still available | 0 of 5 found. The notices do not say which image was duplicated or from where |

No person has reviewed any of these.

## Limits

One paper at a time: an image reused from another paper is not found. Misses low-texture blots and gels, panels under 72 pixels,
and charts. A mirrored match can be the other side of the same plate, and before/after pictures of one subject can look alike;
such matches carry a note in `rule_out`.
