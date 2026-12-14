# ratio_interval 0.1.1

**Status:** development. Not approved for the preregistered sample (Gate G1 needs a person to accept this card and freeze the threshold).
**Signal tier:** T1

## What it does

Check odds, risk and hazard ratios against the confidence interval and p-value printed with them.

## Measured performance

| Test | Flagged |
|---|---|
| Planted: ratio or p that does not fit | 4,248 of 4,661 (91.1%) |
| Correct results, should not be flagged | 0 of 5,000 (0.0%) |
| Development corpus, papers flagged so far | 10 of 10,381 (0.1%) |

At 50,000 papers this rate would flag about 48. How many of those are real errors is unknown until people review a sample.

## Limits

Assumes the interval was worked out on the log scale, as is usual. Exact, profile or bootstrap intervals can differ, which is why a wide margin is required.

Regenerate with `python3 src/pipeline/validate_detectors.py`.
