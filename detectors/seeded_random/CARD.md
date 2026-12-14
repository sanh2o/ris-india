# seeded_random 0.1.1

**Status:** development. Not approved for the preregistered sample (Gate G1 needs a person to accept this card and freeze the threshold).
**Signal tier:** T1

## What it does

Find printed data columns that are a standard random-number sequence from R, Python, NumPy or MATLAB.

Simulated data usually starts from a seed such as 1, 42 or 123, and the same seed always gives the same numbers. The
check recreates the first 256 numbers for about 10,000 common seeds in each language, then looks for a table column that
equals one of those sequences after scaling and shifting (any mean and spread), to the last printed digit. The order must
match too. Papers that say they simulate data are left out. Needs numpy; runs locally.

## Measured performance

| Test | Flagged |
|---|---|
| Planted: column of 10 to 30 values from a common seed | 281 of 300 (93.7%) |
| Correct results, should not be flagged | 0 of 300 (0.0%) |
| Development corpus, papers flagged so far | 1 of 10,381 (0.0%) |

At 50,000 papers this rate would flag about 5. How many of those are real errors is unknown until people review a sample.

## Limits

Tables only: it does not read points off a chart. Covers about 10,000 common seeds in R, Python, NumPy (old and new) and MATLAB rand, not MATLAB randn, Excel or SPSS. Misses reordered or hand-edited values, columns under 8 values, and most columns printed with two digits. A match shows where the numbers came from, not why: the authors may have left out that a table is an example or a simulation.

Regenerate with `python3 src/pipeline/validate_detectors.py`.
