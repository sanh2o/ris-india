# Research Integrity Screen (RIS-India)

> **Status:** Development. The method is built and running on a development sample. The preregistered study has not started. Automated flags are listed publicly as places to check; no person has confirmed them.
>
> **Site:** https://sanh2o.github.io/ris-india/ · **Method:** https://sanh2o.github.io/ris-india/method.html

## Two kinds of result, never mixed

| | Found by others | Found by our checks |
|---|---|---|
| What it is | A retraction, correction or expression of concern already published by a journal and recorded by Retraction Watch | Something in a paper that does not add up, flagged by this project's software |
| Standing | Published by the journal | Not confirmed until a person reviews it, and it may be wrong |
| In public | Unnamed rows and counts | Counts only |

## How our checks run

1. **Collect** open-access papers with an affiliation in India from PubMed Central (2015 to 2025, highest priority first) and arXiv. Priority combines the journal's citation average (OpenAlex), the paper's own citations (NIH iCite) and whether it is clinical.
2. **Parse and clean** the structured text into sections, tables and references. Contributor names are never read.
3. **Check** in levels: cheap tests on every paper, costly ones on the highest priority (`config/test_ladder.yaml`). Seven local programs (`detectors/`) and one AI check that compares the abstract with the results.
4. **Second look:** a low-cost model on OpenRouter reads each flag in context. Its reasons must be word-for-word in the paper.
5. **Review by a person** before anything goes further.

Each detector has a `CARD.md` with its measured performance. Images are not checked yet.

```bash
pip install -r requirements.txt
python3 src/pipeline/retraction_watch_baseline.py           # the open Retraction Watch dataset
python3 src/pipeline/screen.py frame                        # list the papers, about 2 minutes
python3 src/pipeline/journal_impact.py                      # rank the journals, about 2 minutes
python3 src/pipeline/priority.py                            # score the papers, about 15 minutes
python3 src/pipeline/arxiv_source.py                        # list the arXiv papers
python3 src/pipeline/screen.py run --papers 100             # local checks only
python3 src/pipeline/screen.py run --papers 100 --ai-usd 0.05   # with the AI steps, needs OPENROUTER_API_KEY
python3 explorer/api/server.py                              # private dashboard on 127.0.0.1:8781
python3 -m unittest discover -s tests
```

## 1. What This Is — and What It Is Not

**Research Integrity Screen (RIS-India)** is a systematic, transparent screen of open-access research papers affiliated with selected Indian institutions and matched comparators. Using field-adapted detectors that target **blatant, checkable problems** — such as duplicated or manipulated figures, statistically impossible reported numbers, large verbatim text overlap, and paper-mill markers — the project publishes its methods, its denominators, and its null results openly.

**What this project is not:**
- **Not a verdict on honesty or intent.** Automated and human checks describe observable evidence in published artefacts; journals, institutions, and independent bodies decide questions of misconduct.
- **Not a ranking of individual people.** No public page, table, chart, or aggregate is ever organised by author.
- **Not an accusation machine.** Nothing flagged by a detector is ever published until it passes multi-stage verification, external domain review, private disclosure with a 60-day response window, signed human approval, and legal sign-off.

<!-- S2-RULE-EXPLANATION:START -->
**Evidence-only wording rule (Safeguard S2):** Public outputs describe observable features (e.g., "panels A and B overlap after 180-degree rotation" or "the reported mean is not possible for n = 14") and never attribute intent or dishonesty. Automated guards block words such as fraud, fraudulent, fake, scam, cheat, fabricated, or dishonest anywhere outside this explanatory box.
<!-- S2-RULE-EXPLANATION:END -->

---

## 2. "No Signal Is Also a Result"

Every paper sampled and screened counts in the denominator, including papers where detectors find nothing. An institution with a large screened sample and zero confirmed signals is an important empirical finding.

Headline funnel counts always follow the same transparent accounting:
- **X papers sampled** → **S screened** (plus logged unscreenable papers) → **Y with no signal** → **Z under review (anonymous count only)** → **W confirmed and disclosed**.

### What `No public finding` means
In future public releases of the Integrity Explorer, every screened paper carries one of three public statuses: `No public finding`, `Public finding`, or `Not screened: <reason>`.

**`No public finding` means only that no evidence-level finding has completed external review, private disclosure, and approval.** It covers papers with no detector signal, papers whose flags were dismissed as false positives, and any items still under review. **It is not a certification that a paper is error-free or clean.**

---

## 2a. How to Use the Integrity Explorer

When the Integrity Explorer launches (locally at Gate G3, publicly only after Gate G5 and legal sign-off), every flagged public item is reachable in **≤ 4 clicks** from the master table (and **≤ 3 clicks** from the findings view):

1. **Master Table (L0, 0 clicks):** Filter by tier, field profile, year, or detector (e.g., `Tier B × chemistry × image findings ≥ T1`), encoded directly in the bookmarkable URL. Toggle between one-row-per-paper and one-row-per-finding.
2. **Paper Page (L1, 1 click):** Click a row to view paper metadata, status timeline, detectors run (with versions and coverage gaps), and a list of finding cards showing score vs. frozen threshold.
3. **Finding Page (L2, 2 clicks from papers / 1 click from findings):** Open a finding card to inspect the dedicated evidence viewer (side-by-side image crops with overlay slider and difference map, step-by-step GRIM/statcheck math, aligned spectra curves, or two-column text diff).
4. **Source Context (L3, 3 clicks):** Click through to the rendered original source page with the exact region boxed and highlighted, alongside the deep link to the open-access source, the detector card, and any verbatim author response.

---

## 3. How the Sample Is Chosen

The sampling frame is institution-based and **pre-registered before screening begins** (`preregistration/sampling_plan.md`, frozen by git tag once approved):
- **Tier A (Top Public):** Institutes of National Importance and top-ranked public institutions in recent NIRF lists (IISc, IITs, IISERs, AIIMS, PGIMER, JIPMER, NIPER, major central/research universities).
- **Tier B (New High-Budget Private):** Post-~2005 / fast-growing private universities with heavy research output or high NIRF ranks, defined by fixed pre-registered criteria.
- **Tier C (Comparator):** A matched set of other Indian public/state/NIT institutions (by field mix and output size) plus a small international reference sample screened with identical detectors so base rates can be interpreted fairly.

Institutions are selected strictly by objective pre-registered criteria using ROR and OpenAlex IDs — **never** by suspicion, PubPeer activity, or news coverage. Within each institution, papers (2015–2025) are sampled by stratified random sampling across `field × year`, with a separate full screen of top-cited papers reported independently. Every unscreenable paper is logged with its reason (`NOT_SCREENED:<reason>`).

---

## 4. Field-Adapted Detection & Coverage

Papers are routed via OpenAlex topics/fields (`config/field_profiles.yaml`) to detectors appropriate to each discipline:
- **Biomedical / life sciences:** Image duplication/manipulation (blots, gels, microscopy, histology, flow plots), statistical consistency, T2 text markers.
- **Clinical / pharmacy:** Statistical consistency, CTRI clinical trial registration vs. published outcome checks, image checks.
- **Chemistry / materials:** Spectra, XRD, and chromatogram reuse; SEM/TEM duplication; T2 text markers.
- **Physics / engineering:** Duplicate publication, figure/plot reuse, T2 text markers.
- **Computer science:** Duplicate publication, verbatim overlap, nonsensical text, benchmark-table consistency where feasible.
- **Psychology / social science / economics / management:** GRIM, GRIMMER, statcheck, duplicate publication, T2 text markers.
- **Mathematics / theory:** Verbatim overlap and duplicate publication only (**weakly covered**; logged explicitly as a coverage limitation).

Every detector requires a validation card (`detectors/<name>/CARD.md`) measuring sensitivity, specificity, and expected false flags on positive (Retraction Watch) and negative/synthetic sets before thresholds are frozen in `preregistration/detectors.md`.

---

## 5. Limitations

We state the main limitations up front:
1. **Open-access-only coverage:** Screening only OA full texts biases coverage toward OA-heavy journals, fields, and recent years. Paywalled papers are logged as `NOT_SCREENED: no OA` and never bypassed.
2. **Misses sophisticated issues:** Automated detectors catch blatant, checkable artefacts; "no signal" does not certify a paper is clean.
3. **A flag is not misconduct:** Honest mistakes, typesetting errors, mislabelled panels, and legitimate reuse (e.g., shared baseline controls disclosed in methods) occur and are tracked in review outcomes (`RESOLVED – explained`).
4. **Non-zero false-positive rates:** Every detector card reports measured false-positive rates and expected false-flag counts at scale.
5. **Resolution, OCR, and language limits:** Low-resolution PDFs, vector vs. raster extraction quirks, OCR errors, and predominantly English-language text detectors limit recall.
6. **Affiliation metadata noise:** OpenAlex/Crossref institution tags can be incomplete, ambiguous, or misattributed.
7. **Snapshot data:** Counts and publication states reflect recorded snapshot dates; retractions, corrections, and OA availability evolve over time.

---

## 6. Disclosure Process & 60-Day Wait

No candidate enters public view directly. Every candidate undergoes second-detector triage, human review, and independent external domain review (`>= 1` reviewer). Confirmed items require signed human approval (`approvals/<paper_id>.md`) before private disclosure (`DISCLOSED_PRIVATE`) is sent by the human to corresponding authors and the journal (and institution where appropriate). A mandatory **minimum 60-day waiting period** follows before a human may approve transition to `PUBLIC`.

---

## 7. How Authors Can Respond

Authors of any privately disclosed or public item may respond at any time via the project contact address (`[contact address to be set by maintainer before G5 public release]`). All replies are logged, and with the responder's consent are published **verbatim** alongside the item. If an explanation accounts for the evidence, the item transitions to `RESOLVED – explained` and is counted and displayed symmetrically with corrections and retractions.

---

## 8. Corrections Policy

If any public item, statistic, or mapping published by RIS-India turns out to be wrong, **corrections come first** (Safeguard S8): an automated guard blocks all subsequent public pushes until a prominent correction entry is published in `data/public/corrections.json` and displayed on the dashboard.

---

## 9. Licences

- **Source code:** MIT License
- **Derived aggregate datasets and documentation:** CC BY 4.0

---

## 10. Acknowledgements & Related Efforts

RIS-India builds on the methods, open datasets, and community practices of **Retraction Watch** (whose open Crossref dataset supplies validation and baseline data), **PubPeer**, the **Problematic Paper Screener**, and **India Research Watchdog**. Any sharing of confirmed findings with external efforts is strictly a human decision.
