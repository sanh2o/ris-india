# Retraction Watch India Baseline (Aggregate Only)

> **Snapshot UTC:** `2026-12-14T17:46:07Z` · **Source SHA-256:** `3d67061fa9e11cc3...` (68,829,579 bytes)
> **Global RW records:** 74,601 · **India-affiliated records:** 6,889 (9.23%)

> **Methodological caveat:** These are **raw historical record counts** (not screening rates) derived from Crossref's open Retraction Watch dataset using exact `Country == India` token matching and unnormalized free-text affiliation aliases. Per Safeguards S1–S3, no DOIs, titles, authors, or institution-level rates appear here.

## 1. By Retraction Nature
| Nature | Count |
|---|---:|
| Retraction | 6,535 |
| Expression of concern | 217 |
| Correction | 132 |
| Reinstatement | 5 |

## 2. By Tier Bucket (Aggregate Only)
| Tier Bucket | Records |
|---|---:|
| `tier_a_proposed` | 409 |
| `tier_b_proposed` | 1,436 |
| `tier_c_indian_proposed` | 370 |
| `other_indian_institutions` | 4,674 |

## 3. Tier Bucket × Field Profile
| Tier Bucket | biomedical_life_sciences | clinical_pharmacy | chemistry_materials | physics_engineering | computer_science | psych_social_econ_mgmt | mathematics_theory | other_unmapped |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `tier_a_proposed` | 116 | 162 | 51 | 42 | 13 | 19 | 5 | 1 |
| `tier_b_proposed` | 169 | 496 | 245 | 134 | 310 | 42 | 9 | 31 |
| `tier_c_indian_proposed` | 77 | 99 | 28 | 25 | 102 | 9 | 24 | 6 |
| `other_indian_institutions` | 850 | 1332 | 649 | 395 | 1133 | 161 | 71 | 83 |

## 4. Tier Bucket × Reason Category (Multi-label Mentions)
| Tier Bucket | image_duplication_or_manipulation | data_or_statistical_concern | text_or_article_duplication | paper_mill_or_peer_review_concern | authorship_or_affiliation_concern | ethics_or_methodology_other |
|---|---:|---:|---:|---:|---:|---:|
| `tier_a_proposed` | 134 | 209 | 78 | 93 | 36 | 82 |
| `tier_b_proposed` | 137 | 893 | 97 | 944 | 141 | 234 |
| `tier_c_indian_proposed` | 65 | 185 | 45 | 212 | 28 | 34 |
| `other_indian_institutions` | 725 | 2236 | 700 | 2454 | 378 | 641 |

## 5. Field Profile × Reason Category (Multi-label Mentions)
| Field Profile | image_duplication_or_manipulation | data_or_statistical_concern | text_or_article_duplication | paper_mill_or_peer_review_concern | authorship_or_affiliation_concern | ethics_or_methodology_other |
|---|---:|---:|---:|---:|---:|---:|
| `biomedical_life_sciences` | 424 | 674 | 153 | 468 | 211 | 114 |
| `clinical_pharmacy` | 277 | 1125 | 297 | 1012 | 152 | 400 |
| `chemistry_materials` | 281 | 570 | 126 | 381 | 66 | 182 |
| `physics_engineering` | 56 | 234 | 120 | 274 | 67 | 104 |
| `computer_science` | 15 | 723 | 123 | 1311 | 60 | 116 |
| `psych_social_econ_mgmt` | 6 | 97 | 48 | 129 | 20 | 39 |
| `mathematics_theory` | 0 | 45 | 34 | 47 | 2 | 16 |
| `other_unmapped` | 2 | 55 | 19 | 81 | 5 | 20 |

## 6. Private Detector Validation Set Sizes (Gate G1)
| Detector Family | India RW Positive Records |
|---|---:|
| `image` | 1,061 |
| `other` | 1,092 |
| `paper_mill_text` | 3,703 |
| `plagiarism_duplication` | 920 |
| `stats_data` | 3,523 |
