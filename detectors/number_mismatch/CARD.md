# number_mismatch 0.2.1

**Status:** development. Not approved for the preregistered sample (Gate G1 needs a person to accept this card and freeze the threshold).
**Signal tier:** T2

## What it does

Reads the abstract against the results and tables, through OpenRouter (deepseek/deepseek-v4.1-flash), for the same quantity given two different values. An answer is kept only if both quotes are word for word in the paper, the numbers differ by more than rounding, and neither number appears where the other one should.

## Measured performance

| Test | Flagged |
|---|---|
| Planted: one abstract number changed | 58 of 100 (58.0%) |
| Development corpus, papers flagged so far | 135 of 10,381 (1.3%) |

At 50,000 papers this rate would flag about 650. How many of those are real errors is unknown until people review a sample.

## Limits

The model reads at most about 13,000 characters of results and tables, and planted changes were large (30% or more). Real differences are often smaller. An abstract may use a different cut-off or subgroup without saying so.

Regenerate with `python3 src/pipeline/validate_detectors.py`.
