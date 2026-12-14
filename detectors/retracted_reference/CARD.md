# retracted_reference 0.2.0

**Status:** development. Not approved for the preregistered sample (Gate G1 needs a person to accept this card and freeze the threshold).
**Signal tier:** T2

## What it does

Find references to papers that had already been retracted well before this paper was published.

## Measured performance

| Test | Flagged |
|---|---|
| Papers that already carry a published notice | 20 of 1,121 (1.8%) |
| Development corpus, papers flagged so far | 108 of 10,381 (1.0%) |

At 50,000 papers this rate would flag about 520. How many of those are real errors is unknown until people review a sample.

## Limits

Citing a retracted paper can be legitimate, for example in a review of retractions. Needs a DOI in the reference. Retractions less than a year before publication are ignored. No planted test: the match is an exact DOI lookup.

Regenerate with `python3 src/pipeline/validate_detectors.py`.
