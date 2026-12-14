# Pre-registration: Sampling Plan (RIS-India)

> **STATUS: DRAFT — FOR HUMAN APPROVAL (NOT FROZEN; DO NOT GIT-TAG YET)**
> **Verification Snapshot Date:** `2026-12-14` · **ROR v2 verified:** `50/50` · **OpenAlex IDs resolved:** `36/50` (`14` awaiting `OPENALEX_API_KEY` backfill to avoid sharing the unauthenticated IP budget with `ScienceLedger`).

## 1. Selection Principles (Anti-Bias Charter)

1. **Zero suspicion selection:** Institutions are included strictly by objective public governance, NIRF ranking/INI status, founding/deemed timeline, or matched comparator rules — **never** by PubPeer comment volume, Retraction Watch counts, or news reports.
2. **Pre-registration before screening:** Once approved by the human (and remaining OpenAlex IDs backfilled via `--backfill-openalex`), this file and `config/tiers.yaml` will be frozen with a git tag (e.g., `prereg-sampling-v1`) before any real sample paper is screened.
3. **Interleaved processing order:** Once the pipeline stabilizes after the Gate G2 pilot, Tier A → Tier B → Tier C batches run concurrently/interleaved across identical detector versions so comparisons across tiers are never confounded by pipeline drift.
4. **Denominator & coverage accounting:** Every sampled work — including `NOT_SCREENED:<reason>` (`no_oa`, `no_figures`, `unsupported_field`, `fetch_blocked`, `non_english`) — stays logged in the denominator.

---

## 2. Proposed Institution Tiers

### Tier A — Top Public Institutions (20 institutions)
*Inclusion criteria:* Institutes of National Importance (IISc, IITs, IISERs, AIIMS, PGIMER, JIPMER, NIPER, TIFR) and top-ranked NIRF 2024 public Overall / Research / University / Medical / Pharmacy entries.

| Institution | Group | Founded / Deemed | ROR ID | OpenAlex ID | Domain | Total Works (OpenAlex) |
|---|---|---:|---|---|---|---:|
| Indian Institute of Science Bangalore | INI / NIRF Public | 1909 | `04dese585` | `I59270414` | `iisc.ac.in` | 89,253 |
| Indian Institute of Technology Madras | INI / NIRF Public | 1959 | `03v0r5n49` | `I24676775` | `iitm.ac.in` | 66,962 |
| Indian Institute of Technology Delhi | INI / NIRF Public | 1961 | `049tgcd06` | `I68891433` | `iitd.ac.in` | 71,052 |
| Indian Institute of Technology Bombay | INI / NIRF Public | 1958 | `02qyf5152` | `I162827531` | `iitb.ac.in` | 66,441 |
| Indian Institute of Technology Kanpur | INI / NIRF Public | 1959 | `05pjsgx75` | `I94234084` | `iitk.ac.in` | 50,742 |
| Indian Institute of Technology Kharagpur | INI / NIRF Public | 1951 | `03w5sq511` | `I145894827` | `iitkgp.ac.in` | 71,656 |
| Indian Institute of Technology Roorkee | INI / NIRF Public | 1847 | `00582g326` | `pending_openalex_key` | `iitr.ac.in` | pending |
| Indian Institute of Technology Guwahati | INI / NIRF Public | 1994 | `0022nd079` | `pending_openalex_key` | `iitg.ac.in` | pending |
| Indian Institute of Technology Hyderabad | INI / NIRF Public | 2008 | `01j4v3x97` | `pending_openalex_key` | `iith.ac.in` | pending |
| Indian Institute of Science Education and Research Pune | INI / NIRF Public | 2006 | `028qa3n13` | `pending_openalex_key` | `iiserpune.ac.in` | pending |
| Indian Institute of Science Education and Research Kolkata | INI / NIRF Public | 2006 | `00djv2c17` | `pending_openalex_key` | `iiserkol.ac.in` | pending |
| All India Institute of Medical Sciences | INI / NIRF Medical | 1956 | `02dwcqs71` | `I63739035` | `aiims.gov.in` | 78,286 |
| Post Graduate Institute of Medical Education and Research | INI / NIRF Medical | 1962 | `009nfym65` | `I45294948` | `—` | 51,159 |
| Jawaharlal Institute of Post Graduate Medical Education and Research | INI / NIRF Medical | 1823 | `02fq2px14` | `I61923386` | `jipmer.edu.in` | 15,725 |
| National Institute of Pharmaceutical Education and Research | INI / NIRF Pharmacy | 1998 | `025qtp564` | `pending_openalex_key` | `—` | pending |
| University of Delhi | NIRF Public Univ | 1922 | `04gzb2213` | `I110166357` | `du.ac.in` | 85,801 |
| Banaras Hindu University | NIRF Public Univ | 1916 | `04cdn2797` | `I91357014` | `bhu.ac.in` | 65,474 |
| Jadavpur University | NIRF Public Univ | 1955 | `02af4h012` | `pending_openalex_key` | `jadavpuruniversity.in` | pending |
| University of Hyderabad | NIRF Public Univ | 1974 | `04a7rxb17` | `pending_openalex_key` | `uohyd.ac.in` | pending |
| Tata Institute of Fundamental Research | INI / Research | 1945 | `03ht1xw27` | `pending_openalex_key` | `tifr.res.in` | pending |

### Tier B — New / Fast-Growing High-Budget Private Universities (14 institutions)
*Inclusion criteria:* Private / deemed universities with major research-reputation investment, fast-growing 2015–2025 output, and/or high NIRF placement. Note: includes 5 high-output institutions granted deemed status in 2001–2004 alongside 9 founded/deemed >=2005 (see Open Decisions §5).

| Institution | Group | Founded / Deemed | ROR ID | OpenAlex ID | Domain | Total Works (OpenAlex) |
|---|---|---:|---|---|---|---:|
| Vellore Institute of Technology University | Private (Deemed 2001–2004) | 2001 | `00qzypv28` | `I876193797` | `vit.ac.in` | 74,814 |
| SRM Institute of Science and Technology | Private (Deemed 2001–2004) | 2002 | `050113w36` | `I145286018` | `srmist.edu.in` | 57,605 |
| Amrita Vishwa Vidyapeetham | Private (Deemed 2001–2004) | 2003 | `03am10p12` | `pending_openalex_key` | `amrita.edu` | pending |
| KIIT University | Private (Deemed 2001–2004) | 2004 | `00k8zt527` | `I67357951` | `kiit.ac.in` | 22,340 |
| Symbiosis International (Deemed University) | Private (Deemed 2001–2004) | 2002 | `005r2ww51` | `I244572783` | `siu.edu.in` | 22,703 |
| Amity University | Private (>=2005) | 2005 | `02n9z0v62` | `I191972202` | `amity.edu` | 44,143 |
| Saveetha University | Private (>=2005) | 2005 | `0034me914` | `I85461943` | `saveetha.com` | 71,413 |
| Lovely Professional University | Private (>=2005) | 2005 | `00et6q107` | `I110360157` | `lpu.co.in` | 39,513 |
| Siksha O Anusandhan University | Private (>=2005) | 2007 | `056ep7w45` | `I193073490` | `soa.ac.in` | 21,776 |
| Graphic Era University | Private (>=2005) | 2008 | `03wqgqd89` | `I60054993` | `geu.ac.in` | 21,967 |
| Chitkara University | Private (>=2005) | 2010 | `057d6z539` | `I74319210` | `chitkara.edu.in` | 28,104 |
| Shiv Nadar University | Private (>=2005) | 2011 | `05aqahr97` | `I26604189` | `snu.edu.in` | 5,991 |
| Chandigarh University | Private (>=2005) | 2012 | `05t4pvx35` | `I101407740` | `cumail.in` | 34,128 |
| Ashoka University | Private (>=2005) | 2014 | `02j1xr113` | `I347237974` | `—` | 2,825 |

### Tier C1 — Matched Indian Comparators (10 institutions)
*Inclusion criteria:* Public state universities and NITs matched on discipline mix and total output scale to provide domestic public baseline rates outside the Tier A / Tier B focus sets.

| Institution | Group | Founded / Deemed | ROR ID | OpenAlex ID | Domain | Total Works (OpenAlex) |
|---|---|---:|---|---|---|---:|
| Anna University, Chennai | Matched Indian Public/NIT | 1978 | `01qhf1r47` | `I33585257` | `annauniv.edu` | 42,347 |
| Savitribai Phule Pune University | Matched Indian Public/NIT | 1949 | `044g6d731` | `I878213199` | `unipune.ac.in` | 34,713 |
| University of Calcutta | Matched Indian Public/NIT | 1857 | `01e7v7w47` | `I106542073` | `caluniv.ac.in` | 37,663 |
| Panjab University | Matched Indian Public/NIT | 1882 | `04p2sbk06` | `I51452335` | `pu.ac.in` | 34,646 |
| Aligarh Muslim University | Matched Indian Public/NIT | 1875 | `03kw9gc02` | `I171210897` | `amu.ac.in` | 41,192 |
| Osmania University | Matched Indian Public/NIT | 1918 | `030sjb889` | `I8975392` | `osmania.ac.in` | 19,796 |
| University of Madras | Matched Indian Public/NIT | 1857 | `04jmt9361` | `I215927` | `unom.ac.in` | 20,266 |
| National Institute of Technology Tiruchirappalli | Matched Indian Public/NIT | 1964 | `047x65e68` | `I122964287` | `nitt.edu` | 18,415 |
| National Institute of Technology Rourkela | Matched Indian Public/NIT | 1961 | `011gmn932` | `I16292982` | `nitrkl.ac.in` | 23,328 |
| Cochin University of Science and Technology | Matched Indian Public/NIT | 1971 | `00a4kqq17` | `I20497027` | `cusat.ac.in` | 17,199 |

### Tier C2 — International Reference Comparators (6 institutions)
*Inclusion criteria:* Large research-intensive public universities across Asia, Europe, North America, and Latin America screened with the exact same open-access pipeline and detector thresholds to anchor cross-national base rates.

| Institution | Group | Founded / Deemed | ROR ID | OpenAlex ID | Domain | Total Works (OpenAlex) |
|---|---|---:|---|---|---|---:|
| National University of Singapore | International Reference | 1905 | `01tgyzw49` | `I165932596` | `nus.edu.sg` | 276,213 |
| Universidade de São Paulo | International Reference | 1934 | `036rp1748` | `I17974374` | `usp.br` | 699,228 |
| University of Toronto | International Reference | 1827 | `03dbr7087` | `pending_openalex_key` | `utoronto.ca` | pending |
| Delft University of Technology | International Reference | 1842 | `02e2c7k09` | `pending_openalex_key` | `tudelft.nl` | pending |
| University of Manchester | International Reference | 1824 | `027m9bs27` | `pending_openalex_key` | `manchester.ac.uk` | pending |
| Seoul National University | International Reference | 1946 | `04h9pn542` | `pending_openalex_key` | `snu.ac.kr` | pending |

---

## 3. Within-Institution Sampling Design

- **Publication window:** `2015-01-01` to `2025-12-31` (journal articles and conference papers indexed in OpenAlex with a valid DOI).
- **Primary stratified random sample:** Stratified by `field_profile × publication_year` (deterministic PRNG seed recorded at freeze). Target per institution × primary field cell: enough sampled papers to yield **`n >= 250` OA-screenable papers** wherever output allows (ensuring compliance with Safeguard S6's `n >= 200` minimum before showing institution-level rates).
- **Separate top-cited stratum:** Top 5% most-cited 2015–2025 papers per institution are also screened in full and **reported separately** from the stratified random sample so citation-weighted visibility never distorts random base-rate estimates.
- **Gate G2 Pilot (next step after G1):** 1 Tier A + 1 Tier B + 1 Tier C1 institution, `biomedical_life_sciences` profile, ~500 papers each (~1,500 total), human review of all candidates.

---

## 4. Expected Coverage Gaps
- Paywalled articles (`NOT_SCREENED: no OA`) are expected to skew coverage across years and publishers; OA rates will be published per tier × field × year alongside detection rates.
- `Mathematics / theory` has low detector coverage (`text_overlap_dup` only) and is reported as an explicit limitation.

---

## 5. Open Decisions Required from the Human Before Freeze
1. **Tier B founding/deemed cutoff year:** Keep the 2001–2004 deemed cohort (VIT, SRM, Amrita, KIIT, Symbiosis) in Tier B, or restrict Tier B strictly to `>= 2005` (moving 2001–2004 private universities to Tier C or a separate sensitivity stratum)?
2. **NIRF reference edition:** Confirm NIRF 2024 (or NIRF 2025 if finalized) as the frozen anchor edition.
3. **Older private peers:** Confirm whether pre-2000 private institutions (e.g., Manipal 1993, BITS Pilani 1964) belong in Tier C1 comparator or remain excluded.
4. **Tier C2 international set:** Approve the 6 reference universities or adjust regional balance.
5. **Pilot institutions for Gate G2:** Nominate the 1 Tier A + 1 Tier B + 1 Tier C1 institution for the 500-paper-each biomedical pilot.
6. **OpenAlex API Key:** Provide a free `OPENALEX_API_KEY` (`https://openalex.org/settings/api`, $1/day free) in `.env` and run `python3 main/src/pipeline/fetch_institution_ids.py --backfill-openalex` to resolve the remaining 14 OpenAlex IDs and 2015–2025 counts without colliding with `ScienceLedger`.
