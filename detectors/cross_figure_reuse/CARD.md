# cross_figure_reuse 0.1.0

**Status:** development, pass 2/3 (Phase 4). Strictly private (`~/risdata/assets/cross_figures.db`). Not approved for the preregistered sample and never published to GitHub Pages.
**Signal tier:** T1 (proposed)

## What it does

Finds the same photograph (micrograph, histology slide, gel/blot, clinical photo, SEM/TEM panel) reused across **different** papers in the archived open-access corpus (local CPU only; OpenCV + NumPy; $0 API spend).

1. **Stage 1 (per-archive indexing):** Reuses `figure_reuse`'s panel segmentation and photographic classifier (skipping charts, diagrams, chemistry schemes, graphical abstracts, image-processing papers, and low-grain drawings). Stores a 64-byte L2-normalized low-frequency AC-DCT descriptor (`dct64`) plus a 70% center-crop descriptor (`center_dct64`) per photographic panel in `~/risdata/assets/cross_figures.db`.
2. **Stage 2 (global 8-dihedral search):** Evaluates exact algebraic dihedral symmetries (0°, 90°, 180°, 270°, and all 4 mirrors) across all pairs from distinct papers. Automatically drops ubiquitous template/logo/map panels matching more than 15 distinct papers.
3. **Stage 3 (exact pixel verification):** Re-opens only the packs needed for candidate pairs and verifies each pair on the raw pixels with `figure_reuse.compare()` (RootSIFT + RANSAC + fine-detail NCC >= 0.94 + `_photo_region` + `_grain >= 0.65`), rendering a private side-by-side JPEG comparison card for human review.

## Limits

- Global AC-DCT catches full-panel reuse (including resizing, JPEG recompression, brightness/contrast shifts, 90°/180°/270° rotation, and horizontal/vertical flips); center-crop catches modest edge cropping (~20–30%). Extreme small-patch copy-move (<30% of panel area) or arbitrary oblique angles (e.g. 37°) between different papers may be missed unless cropped closely.
- A verified pixel match shows that two papers display the same image region, not why (e.g., licensed stock photo, dataset benchmark image, or disclosed reuse of a prior figure). Every match requires human review before any disclosure.
