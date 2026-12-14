# count_percent 0.3.2

**Status:** development. Not approved for the preregistered sample (Gate G1 needs a person to accept this card and freeze the threshold).
**Signal tier:** T1

## What it does

Check counts against the percentages printed beside them.

Text:   "12/45 (26.7%)" and "12 of 45 (26.7%)" are recomputed directly.
Tables: in "12 (26.7)" cells under a column headed "n = 45", a percentage is flagged only if *no* whole-number
        denominator up to the largest group named anywhere in the paper could give it, so missing data, row
        percentages and percentages of the whole study are not flagged.
Papers that print survey-weighted percentages are left out, because those never equal the raw counts.

## Measured performance

| Test | Flagged |
|---|---|
| Planted: digit slip in a text percentage | 3,721 of 4,974 (74.8%) |
| Planted: four digit slips in a table | 3,919 of 5,000 (78.4%) |
| Correct results, should not be flagged | 0 of 10,000 (0.0%) |
| Development corpus, papers flagged so far | 27 of 10,381 (0.3%) |

At 50,000 papers this rate would flag about 130. How many of those are real errors is unknown until people review a sample.

## Limits

A percentage that some other total could explain is not flagged, so many real slips in tables are missed. Slips under one percentage point in text are ignored.

Regenerate with `python3 src/pipeline/validate_detectors.py`.
