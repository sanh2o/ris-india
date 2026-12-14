# Pre-registration: Detector Thresholds & Validation (Gate G1)

**Status:** `DRAFT — NOT FROZEN` (do not screen the real Tier A/B/C sample until ≥3 T1 detectors pass Gate G1 and this file is frozen via git tag).

## Validation Protocol (Gate G1)
Each detector in `detectors/<name>/` must ship a `CARD.md` recording:
1. Target signal tier (`T1`, `T2`, or `T3`) and exact algorithm + open-source library versions.
2. Frozen decision threshold(s) and configuration parameters (`config/thresholds.yaml`).
3. Measured performance on:
   - **Positive set:** Retraction Watch India + global records retracted for that specific reason code (`data/interim/rw_india_validation_index.json`).
   - **Negative + synthetic set:** Clean OA papers plus planted synthetic manipulations (rotations, flips, crops, statistical perturbations).
4. Sensitivity, specificity, false-positive rate, and **expected false-flag count at planned scale** (e.g., per 50,000 screened papers).

## Development Versions (2026-12-14)
Built and measured on a separate development corpus; see each `CARD.md`. None is accepted or frozen: `stats_recompute`, `count_percent`, `ratio_interval` and `text_overlap` (T1); `retracted_reference`, `tortured_phrases` and `number_mismatch` (T2).

## Planned Detector Registry

| Detector | Tier | Target Field Profiles | Status | Frozen Threshold | Card |
|---|---|---|---|---|---|
| `image_copymove_phash` | T1 | Biomedical, Clinical, Chemistry, Physics | Planned (G1) | `TBD` | `detectors/image_copymove_phash/CARD.md` |
| `stats_grim_grimmer_statcheck` | T1 | Biomedical, Clinical, Psych/Soc/Econ | Planned (G1) | `TBD` | `detectors/stats_grim_grimmer_statcheck/CARD.md` |
| `text_overlap_dup` | T1 | All profiles | Planned (G1) | `TBD` | `detectors/text_overlap_dup/CARD.md` |
| `spectra_curve_reuse` | T1 | Chemistry / materials | Planned (G1) | `TBD` | `detectors/spectra_curve_reuse/CARD.md` |
| `tortured_phrases_t2` | T2 | All profiles | Planned (G1+) | `TBD` | `detectors/tortured_phrases_t2/CARD.md` |
