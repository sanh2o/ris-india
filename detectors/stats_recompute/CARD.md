# stats_recompute 0.1.0

**Status:** development. Not approved for the preregistered sample (Gate G1 needs a person to accept this card and freeze the threshold).
**Signal tier:** T1

## What it does

Recompute p-values from the test statistic and degrees of freedom printed beside them.

Flags only results where the printed and recomputed p fall on opposite sides of 0.05 by a clear margin,
after allowing for rounding and for a one-tailed test.

## Measured performance

| Test | Flagged |
|---|---|
| Planted: p moved across 0.05 | 4,366 of 5,000 (87.3%) |
| Correct results, should not be flagged | 0 of 5,000 (0.0%) |
| Development corpus, papers flagged so far | 4 of 10,381 (0.0%) |

At 50,000 papers this rate would flag about 19. How many of those are real errors is unknown until people review a sample.

## Limits

Reads only results written with their degrees of freedom, such as t(28) = 2.10, p = 0.04. Most biomedical papers do not print them that way, so coverage is low. A printed p on the right side of 0.05 is not flagged even if it is inexact.

Regenerate with `python3 src/pipeline/validate_detectors.py`.
