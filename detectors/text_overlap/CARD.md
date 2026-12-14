# text_overlap 0.2.0

**Status:** development. Not approved for the preregistered sample (Gate G1 needs a person to accept this card and freeze the threshold).
**Signal tier:** T1

## What it does

Find long passages shared word for word with an earlier paper in the corpus.

Each paper leaves a set of sampled 9-word fingerprints in the corpus database. Papers sharing enough of them are
compared in full, and only runs of at least 60 identical consecutive words outside the methods, references and
statements count. 300 such words are needed for a flag.

## Measured performance

| Test | Flagged |
|---|---|
| Planted: 200 copied words | 0 of 119 (0.0%) |
| Planted: 350 copied words | 120 of 120 (100.0%) |
| Planted: 600 copied words | 119 of 119 (100.0%) |
| Planted: 1000 copied words | 115 of 115 (100.0%) |
| Correct results, should not be flagged | 0 of 400 (0.0%) |
| Development corpus, papers flagged so far | 2 of 10,381 (0.0%) |

At 50,000 papers this rate would flag about 10. How many of those are real errors is unknown until people review a sample.

## Limits

Compares only with papers already in this corpus, so it finds very little while the corpus is small. Methods, references and statements are left out on purpose.

Regenerate with `python3 src/pipeline/validate_detectors.py`.
