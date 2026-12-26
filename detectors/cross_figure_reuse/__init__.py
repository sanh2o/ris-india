"""Phase 4 (Pass 2/3, local only): cross-paper photograph reuse detector & visual triage renderer.

Stage 1 extracts compact, contrast/brightness/resize-invariant 64-dim AC-DCT descriptors (full panel
+ 70% inner center crop) for photographic panels segmented by `detectors.figure_reuse`.
Stage 2 runs an exact 8-dihedral (0/90/180/270 deg x {orig, mirrored}) cosine search across all
indexed panels from different papers, rejecting ubiquitous templates/logos appearing in > `max_cluster`
distinct papers.
Stage 3 verifies candidate cross-paper pairs on the actual pixels using `figure_reuse.compare()`
(RootSIFT + RANSAC + fine-detail NCC >= 0.94 + `_photo_region` + `_grain >= 0.65`).

Strictly private (writes to `~/risdata/assets/`); never stores author names (S1).
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Optional

import cv2
import numpy as np

from detectors import figure_reuse as fr

NAME, VERSION, TIER = "cross_figure_reuse", "0.1.0", "T1"
MIN_PANEL_SIDE = 88       # slightly stricter than within-paper to skip tiny icons/badges
MIN_PANEL_GRAIN = 0.70    # reject smooth drawings/charts/logos before indexing
SCHEME_RE = re.compile(r"\bscheme\b", re.I)
GA_RE = re.compile(r"ga\d|graphical|central illustration|\btoc\b|abstract", re.I)

# Exact algebraic dihedral symmetry tables on the 8x8 low-frequency 2D DCT-II block:
# flipH negates odd columns, flipV negates odd rows, transpose swaps (u, v).
_U, _V = np.meshgrid(np.arange(8), np.arange(8), indexing="ij")
_FLIP_H = ((-1) ** _V).astype(np.float32)
_FLIP_V = ((-1) ** _U).astype(np.float32)
_DIHEDRAL_NAMES = (
    "0°", "flipH", "flipV", "180°",
    "transpose", "rot270", "rot90", "anti-transpose",
)
_DIHEDRAL_INDEX: list[tuple[np.ndarray, np.ndarray]] = []
for _trans in (False, True):
    _idx = np.arange(64).reshape(8, 8)
    if _trans:
        _idx = _idx.T
    for _sh in (np.ones((8, 8), np.float32), _FLIP_H):
        for _sv in (np.ones((8, 8), np.float32), _FLIP_V):
            _DIHEDRAL_INDEX.append((_idx.ravel(), (_sh * _sv).ravel()))


def dct64(crop: np.ndarray) -> Optional[np.ndarray]:
    """L2-normalized 64-dim low-frequency AC-DCT vector (float32), invariant to brightness & contrast."""
    if crop is None or crop.size == 0 or min(crop.shape[:2]) < 16:
        return None
    g = cv2.resize(crop, (32, 32), interpolation=cv2.INTER_AREA).astype(np.float32)
    d = cv2.dct(g)[:8, :8].copy()
    d[0, 0] = 0.0
    v = d.ravel()
    norm = float(np.linalg.norm(v))
    if norm < 1e-5:
        return None
    return (v / norm).astype(np.float32)


def center_dct64(crop: np.ndarray, margin: float = 0.15) -> Optional[np.ndarray]:
    """L2-normalized AC-DCT on the inner 70% center crop (catches bordered or edge-cropped reuse)."""
    h, w = crop.shape[:2]
    y0, y1 = int(h * margin), max(int(h * (1.0 - margin)), int(h * margin) + 16)
    x0, x1 = int(w * margin), max(int(w * (1.0 - margin)), int(w * margin) + 16)
    if y1 > h or x1 > w:
        return None
    return dct64(crop[y0:y1, x0:x1])


def quantize_vec(v: np.ndarray) -> bytes:
    """Quantize unit float32 vector into 64 int8 bytes."""
    return np.clip(np.round(v * 127.0), -127, 127).astype(np.int8).tobytes()


def dequantize_matrix(blobs: list[bytes]) -> np.ndarray:
    """Decode list of 64-byte int8 blobs into an L2-normalized (N, 64) float32 matrix."""
    if not blobs:
        return np.zeros((0, 64), np.float32)
    arr = np.frombuffer(b"".join(blobs), dtype=np.int8).reshape(len(blobs), 64).astype(np.float32)
    norms = np.linalg.norm(arr, axis=1, keepdims=True)
    norms[norms < 1e-6] = 1.0
    return arr / norms


def phash64(v: np.ndarray) -> int:
    """64-bit sign hash of the 64-dim AC-DCT vector (for quick grouping/dedup)."""
    bits = (v > 0).astype(np.uint64)
    val = np.uint64(0)
    for i in range(64):
        if bits[i]:
            val |= np.uint64(1) << np.uint64(i)
    return int(val.view(np.int64))


def dihedral_views(mat: np.ndarray) -> list[tuple[str, np.ndarray]]:
    """Return all 8 exact algebraic dihedral transforms of an (N, 64) DCT matrix."""
    return [(name, mat[:, perm] * sign) for name, (perm, sign) in zip(_DIHEDRAL_NAMES, _DIHEDRAL_INDEX)]


def panel_grain(crop: np.ndarray) -> float:
    """Median fine detail lower-quartile over 12px blocks of a panel."""
    mask = np.ones(crop.shape[:2], dtype=bool)
    return fr._grain(crop, mask)


def extract_folder(folder: Path, index: dict[str, Any], body: Optional[str] = None) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Extract photographic panel fingerprints from one archived paper folder."""
    stats = {"images": 0, "panels": 0, "indexed": 0, "skipped_image_paper": 0, "errors": 0}
    where: dict[str, dict[str, Any]] = {}
    for it in index.get("items", []):
        if it.get("kind") == "figure":
            for fname in it.get("files", []):
                where.setdefault(fname, it)
    if body is None:
        art = folder / (index.get("article") or {}).get("name", "")
        body = re.sub(r"<[^>]+>", " ", art.read_text(encoding="utf-8", errors="replace").split("<ref-list", 1)[0]) if art.is_file() else ""
    if len(fr.IMAGE_PAPER.findall(body)) >= 3:
        stats["skipped_image_paper"] = 1
        return [], stats

    seen_bases: set[str] = set()
    rows: list[dict[str, Any]] = []
    for f in index.get("files", []):
        fname = f.get("name", "")
        if f.get("type") != "image" or fname not in where:
            continue
        if fname.rsplit(".", 1)[-1].lower() not in fr.READ:
            continue
        it = where[fname]
        lbl = it.get("label") or fname
        cap = it.get("caption") or ""
        words = f"{lbl} {cap} {fname}"
        if SCHEME_RE.search(lbl) or GA_RE.search(words) or fr.DRAWN.search(words):
            continue
        # Skip duplicate resolution supply of the same figure file (e.g. gr1.jpg & gr1_lrg.jpg)
        base = re.sub(r"[_-](?:oc|pb|ob|lrg|hr|lr|html|print|online|web)$", "", fname.rsplit(".", 1)[0].lower())
        if base in seen_bases:
            continue
        seen_bases.add(base)

        img = fr.load(folder / fname)
        if img is None:
            stats["errors"] += 1
            continue
        stats["images"] += 1
        for x, y, w, h in fr.panels(img):
            stats["panels"] += 1
            if len(rows) >= fr.MAX_PANELS:
                break
            if min(w, h) < MIN_PANEL_SIDE:
                continue
            crop = img[y:y + h, x:x + w]
            if not fr.photographic(crop):
                continue
            gr = panel_grain(crop)
            if gr < MIN_PANEL_GRAIN:
                continue
            v_full = dct64(crop)
            if v_full is None:
                continue
            v_ctr = center_dct64(crop)
            rows.append(
                {
                    "file": fname,
                    "label": lbl[:120],
                    "x": int(x),
                    "y": int(y),
                    "w": int(w),
                    "h": int(h),
                    "grain": round(float(gr), 2),
                    "phash": phash64(v_full),
                    "dct64": quantize_vec(v_full),
                    "center_dct64": quantize_vec(v_ctr) if v_ctr is not None else b"",
                }
            )
    stats["indexed"] = len(rows)
    return rows, stats


def find_candidates(
    mat: np.ndarray,
    pids: list[str],
    row_ids: list[int],
    threshold: float = 0.93,
    max_cluster_papers: int = 15,
    chunk_size: int = 1024,
    mode: str = "full",
    progress_cb=None,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Exact upper-triangle 8-dihedral cosine search across distinct papers.

    Drops ubiquitous template/logo panels that match > `max_cluster_papers` distinct papers.
    """
    n = len(pids)
    if n < 2:
        return [], {"panels": n, "raw_pairs": 0, "template_panels": 0, "kept_pairs": 0}

    # Build 8 exact dihedral views of the gallery once? Better: transform only the small query chunk (chunk_size x 64)
    # against the full gallery mat (N x 64) to keep peak RAM tiny (< 400 MB)!
    pid_arr = np.array(pids)
    best_by_pair: dict[tuple[int, int], tuple[float, str]] = {}
    paper_neighbors: dict[int, set[str]] = {}
    template_idx: set[int] = set()
    raw_pairs = 0

    for start in range(0, n, chunk_size):
        end = min(start + chunk_size, n)
        q_chunk = mat[start:end]
        # Only compare against indices > start to cover upper triangle (j > i)
        g_slice = mat[start:]
        g_pids = pid_arr[start:]

        for sym_name, q_sym in dihedral_views(q_chunk):
            sims = q_sym @ g_slice.T  # shape (chunk, n - start)
            qi_loc, gj_loc = np.where(sims >= threshold)
            if len(qi_loc) == 0:
                continue
            for a_l, b_l in zip(qi_loc.tolist(), gj_loc.tolist()):
                i = start + a_l
                j = start + b_l
                if j <= i:
                    continue
                if pids[i] == pids[j]:
                    continue
                if i in template_idx or j in template_idx:
                    continue
                raw_pairs += 1
                nb_i = paper_neighbors.setdefault(i, set())
                nb_j = paper_neighbors.setdefault(j, set())
                nb_i.add(pids[j])
                nb_j.add(pids[i])
                if len(nb_i) > max_cluster_papers:
                    template_idx.add(i)
                    continue
                if len(nb_j) > max_cluster_papers:
                    template_idx.add(j)
                    continue
                score = float(sims[a_l, b_l])
                key = (i, j)
                prev = best_by_pair.get(key)
                if prev is None or score > prev[0]:
                    best_by_pair[key] = (score, sym_name)
        if progress_cb:
            progress_cb(end, n, len(best_by_pair), len(template_idx))

    # Filter out any pair where either side crossed template threshold later in the scan
    kept: list[dict[str, Any]] = []
    for (i, j), (score, sym_name) in best_by_pair.items():
        if i in template_idx or j in template_idx:
            continue
        kept.append(
            {
                "panel_a": int(row_ids[i]),
                "panel_b": int(row_ids[j]),
                "pid_a": pids[i],
                "pid_b": pids[j],
                "cosine": round(score, 4),
                "symmetry": sym_name,
                "mode": mode,
            }
        )
    kept.sort(key=lambda x: -x["cosine"])
    return kept, {
        "panels": n,
        "raw_pairs": raw_pairs,
        "template_panels": len(template_idx),
        "kept_pairs": len(kept),
    }


def verify_panel_pair(
    path_a: Path,
    box_a: tuple[int, int, int, int],
    path_b: Path,
    box_b: tuple[int, int, int, int],
) -> Optional[dict[str, Any]]:
    """Exact pixel verification of two panels using figure_reuse's SIFT + RANSAC + fine-detail NCC."""
    img_a = fr.load(path_a)
    img_b = fr.load(path_b)
    if img_a is None or img_b is None:
        return None
    xa, ya, wa, ha = box_a
    xb, yb, wb, hb = box_b
    crop_a = img_a[ya:ya + ha, xa:xa + wa]
    crop_b = img_b[yb:yb + hb, xb:xb + wb]
    if crop_a.size == 0 or crop_b.size == 0:
        return None
    fa = fr.features(crop_a)
    fb = fr.features(crop_b)
    hit, flip = fr.compare(crop_a, fa, crop_b, fb, ""), False
    if not hit or hit["ncc"] < fr.MIN_NCC:
        flipped, fm = fr.mirror(crop_a, fa)
        hit, flip = fr.compare(flipped, fm, crop_b, fb, ""), True
    if not hit or hit["ncc"] < fr.MIN_NCC:
        return None
    if hit["grain"] < fr.MIN_GRAIN:
        return None
    if not (fr.SCALE[0] <= hit["scale"] <= fr.SCALE[1]):
        return None
    return {**hit, "mirrored": flip}


def _fit_box(img_bgr: np.ndarray, max_w: int = 440, max_h: int = 340) -> np.ndarray:
    h, w = img_bgr.shape[:2]
    scale = min(max_w / max(w, 1), max_h / max(h, 1), 1.0)
    nw, nh = max(1, int(round(w * scale))), max(1, int(round(h * scale)))
    resized = cv2.resize(img_bgr, (nw, nh), interpolation=cv2.INTER_AREA)
    canvas = np.full((max_h, max_w, 3), 245, dtype=np.uint8)
    y0 = (max_h - nh) // 2
    x0 = (max_w - nw) // 2
    canvas[y0:y0 + nh, x0:x0 + nw] = resized
    return canvas


def _load_color_scaled(path: Path) -> Optional[np.ndarray]:
    img = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        return None
    big = max(img.shape[:2])
    if big > fr.MAX_SIDE:
        s = fr.MAX_SIDE / big
        img = cv2.resize(img, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
    return img


def render_comparison_thumb(
    path_a: Path,
    box_a: tuple[int, int, int, int],
    title_a: str,
    path_b: Path,
    box_b: tuple[int, int, int, int],
    title_b: str,
    footer: str,
    out_path: Path,
    region_b: Optional[list[int]] = None,
) -> bool:
    """Save a crisp side-by-side JPEG comparison card (top: full figures w/ boxes; bottom: zoomed panel crops)."""
    img_a = _load_color_scaled(path_a)
    img_b = _load_color_scaled(path_b)
    if img_a is None or img_b is None:
        return False
    xa, ya, wa, ha = [int(v) for v in box_a]
    xb, yb, wb, hb = [int(v) for v in box_b]
    crop_a = img_a[max(0, ya):ya + ha, max(0, xa):xa + wa].copy()
    crop_b = img_b[max(0, yb):yb + hb, max(0, xb):xb + wb].copy()
    if crop_a.size == 0 or crop_b.size == 0:
        return False

    # Draw highlight boxes on full images (green on A, red on B)
    full_a = img_a.copy()
    full_b = img_b.copy()
    cv2.rectangle(full_a, (xa, ya), (xa + wa, ya + ha), (40, 170, 40), max(2, max(full_a.shape[:2]) // 220))
    cv2.rectangle(full_b, (xb, yb), (xb + wb, yb + hb), (30, 50, 220), max(2, max(full_b.shape[:2]) // 220))
    if region_b and len(region_b) == 4:
        rx, ry, rw, rh = [int(v) for v in region_b]
        cv2.rectangle(crop_b, (rx, ry), (rx + rw, ry + rh), (30, 50, 220), max(2, max(crop_b.shape[:2]) // 140))

    col_w = 420
    top_h = 260
    bot_h = 280
    hdr_h = 34
    ftr_h = 34
    gap = 12
    W = col_w * 2 + gap * 3
    H = hdr_h + top_h + gap + bot_h + ftr_h + gap

    canvas = np.full((H, W, 3), 255, dtype=np.uint8)
    # Header bar
    cv2.rectangle(canvas, (0, 0), (W, hdr_h), (28, 34, 46), -1)
    cv2.putText(canvas, f"A: {title_a[:52]}", (gap, 23), cv2.FONT_HERSHEY_SIMPLEX, 0.50, (140, 255, 160), 1, cv2.LINE_AA)
    cv2.putText(canvas, f"B: {title_b[:52]}", (gap * 2 + col_w, 23), cv2.FONT_HERSHEY_SIMPLEX, 0.50, (160, 190, 255), 1, cv2.LINE_AA)

    # Full context row
    canvas[hdr_h:hdr_h + top_h, gap:gap + col_w] = _fit_box(full_a, col_w, top_h)
    canvas[hdr_h:hdr_h + top_h, gap * 2 + col_w:gap * 2 + col_w * 2] = _fit_box(full_b, col_w, top_h)

    # Zoomed panel crop row
    y_bot = hdr_h + top_h + gap
    canvas[y_bot:y_bot + bot_h, gap:gap + col_w] = _fit_box(crop_a, col_w, bot_h)
    canvas[y_bot:y_bot + bot_h, gap * 2 + col_w:gap * 2 + col_w * 2] = _fit_box(crop_b, col_w, bot_h)

    # Footer bar
    y_ftr = H - ftr_h
    cv2.rectangle(canvas, (0, y_ftr), (W, H), (240, 242, 246), -1)
    cv2.putText(canvas, footer[:115], (gap, y_ftr + 22), cv2.FONT_HERSHEY_SIMPLEX, 0.48, (30, 36, 48), 1, cv2.LINE_AA)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    ok, buf = cv2.imencode(".jpg", canvas, [cv2.IMWRITE_JPEG_QUALITY, 82])
    if not ok:
        return False
    out_path.write_bytes(buf.tobytes())
    return True
