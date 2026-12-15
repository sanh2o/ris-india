# seeded_random_files 0.1.0

**Status:** development, pass 2. Not approved for the preregistered sample (Gate G1 needs a person to accept this card).
**Signal tier:** T1

## What it does

Pass 2: the random-number match on a paper's supplementary data files, not just the tables printed in the article.

Reads the files in one archived paper folder (src/pipeline/assets.py): Excel .xlsx sheets, Word .docx tables, CSV/TSV and
plain text, PDF supplements (through `pdftotext -layout`, which keeps columns lined up), and the same inside .zip files.
Every run of at least 8 numbers down a column is tested with seeded_random.match(): does it equal, in order and after any
scaling and shifting, one of the stored sequences from R, Python, NumPy or MATLAB for about 10,000 common seeds?

Spreadsheets keep full precision, which makes a match far stronger evidence than a printed table, but the stored
sequences are float32, so values are rounded to 6 significant figures first. Papers whose text or file says the data are
simulated are left out, as in pass 1. Old binary formats (.xls, .doc, .ppt) and anything else are listed as unread.

Open-source tools only (Python standard library, numpy, poppler's pdftotext); runs on this machine; no paid service.

## Measured performance

| Test | Flagged |
|---|---|
| Planted: 10 to 60 values from a common seed, in xlsx | 56 of 60 (93.3%) |
| Planted: 10 to 60 values from a common seed, in csv | 55 of 60 (91.7%) |
| Planted: 10 to 60 values from a common seed, in docx | 57 of 60 (95.0%) |
| Planted: 10 to 60 values from a common seed, in zip | 54 of 60 (90.0%) |
| Planted: 10 to 60 values from a common seed, in pdf | 55 of 60 (91.7%) |
| Values from other seeds, should not be flagged, in xlsx | 0 of 60 (0.0%) |
| Values from other seeds, should not be flagged, in csv | 0 of 60 (0.0%) |
| Values from other seeds, should not be flagged, in docx | 0 of 60 (0.0%) |
| Values from other seeds, should not be flagged, in zip | 0 of 60 (0.0%) |
| Values from other seeds, should not be flagged, in pdf | 0 of 60 (0.0%) |

Spreadsheets stored at full precision are rounded to 6 significant figures; half of the planted spreadsheet and
CSV columns were full precision, the rest printed with 1 to 3 decimals.

## Limits

Old binary formats (.xls, .doc, .ppt), statistics packages' files and images are not read; they are counted as unread.
PDF tables are found from the page layout, so columns that are not lined up, or that wrap, are missed. Runs of fewer than
8 numbers, and columns with mostly one-digit values, are not tested. Charts are not read yet. A match shows where the
numbers came from, not why.

Regenerate with `python3 src/pipeline/pass2.py validate`.
