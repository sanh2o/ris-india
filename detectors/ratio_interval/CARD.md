# ratio_interval 0.1.0

**Status:** development. Not approved for the preregistered sample (Gate G1 needs a person to accept this card and freeze the threshold).
**Signal tier:** T1

## What it does

Check odds, risk and hazard ratios against the confidence interval and p-value printed with them.

## Measured performance

| Test | Flagged |
|---|---|
| Planted: ratio or p that does not fit | 4,585 of 5,000 (91.7%) |
| Correct results, should not be flagged | 0 of 5,000 (0.0%) |
| Development corpus, papers flagged so far | 3 of 1,589 (0.2%) |

At 50,000 papers this rate would flag about 94. How many of those are real errors is unknown until people review a sample.

## Limits

Assumes the interval was worked out on the log scale, as is usual. Exact, profile or bootstrap intervals can differ, which is why a wide margin is required.

Regenerate with `python3 src/pipeline/validate_detectors.py`.
