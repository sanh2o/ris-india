# tortured_phrases 0.2.0

**Status:** development. Not approved for the preregistered sample (Gate G1 needs a person to accept this card and freeze the threshold).
**Signal tier:** T2

## What it does

Find garbled synonyms of standard technical terms ("profound learning" for deep learning).

The list follows the pattern documented by Cabanac, Labbé and Magazinov (2021, arXiv:2107.06751).
Two different phrases are needed before a paper is flagged.

## Measured performance

| Test | Flagged |
|---|---|
| Papers that already carry a published notice | 4 of 1,121 (0.4%) |
| Development corpus, papers flagged so far | 3 of 10,381 (0.0%) |

At 50,000 papers this rate would flag about 14. How many of those are real errors is unknown until people review a sample.

## Limits

Short phrase list in English. Two different phrases are required, so a paper with one is not flagged. No planted test: the match is an exact phrase lookup.

Regenerate with `python3 src/pipeline/validate_detectors.py`.
