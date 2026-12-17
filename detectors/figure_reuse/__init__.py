"""Pass 2, level 5: the same photograph shown twice in one paper's figures (local only; OpenCV).

Each figure is cut into panels along its blank gutters. Photographic panels (micrographs, gels, plates, scans; not charts
or drawings) are compared in pairs, as they are and mirrored. Two panels match when enough local features agree on one
rotation, shift and scale AND the pixels under that alignment agree. A match says two panels show the same image, not why.

Left out, because reuse is expected there: enlargements and insets (different scale), captions that say so, and papers
about image processing, which show the same input many times. Smooth regions are set apart too: they are mostly drawings. All these matches are kept in
stats["explained"] with the reason, not flagged.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Optional

import cv2
import numpy as np

from detectors.common import Finding

NAME, VERSION, TIER = "figure_reuse", "0.1.0", "T1"
MAX_SIDE = 1800          # larger figures are reduced to this
MIN_SIDE = 72            # smallest panel side, in pixels
MAX_PANELS = 80          # per paper
MIN_INLIERS = 14
MIN_NCC = 0.94           # pixel agreement after alignment, fine detail only
MIN_GRAIN = 0.65         # fine detail, in grey levels, in three quarters of the region. Below it (drawings, but also some
                         # X-rays and blots) a match is listed as "smooth", not flagged
MIN_OVERLAP = 0.10       # matched region, as a share of the smaller panel
MIN_APART = 40           # pixels between the two copies when both are inside one panel
SCALE = (0.87, 1.15)     # outside this one panel is an enlargement of the other
READ = {"jpg", "jpeg", "png", "tif", "tiff", "bmp", "webp", "gif"}
DRAWN = re.compile(r"(?i)schematic|diagram|flow ?chart|\bmaps?\b|spatial distribution|latitude|model(?:l)?ed [12]|graphical abstract|workflow|work flow|architecture|"
                   r"\bEDS\b|\bEDX\b|\bEDAX\b|elemental|\bmapping\b|\bEBSD\b")
EXPLAINED = re.compile(r"(?i)\binsets?\b|magnif|enlarge|zoom|close[- ]?up|higher power|\bmerged?\b|co-?locali|\bchannels?\b|overlay|overlaid|superimpos|"
                       r"same (?:image|field|section|area|region|sample|blot|membrane|gel|patient|specimen|cell)|re-?used|reproduced|"
                       r"original image|segment(?:ed|ation)|annotat|pre-?process|filtered|binari[sz]|processed image|heat ?map|grad-?cam")
SAME_SUBJECT = re.compile(r"(?i)baseline|follow[- ]?up|pre-?operative|post-?operative|\bbefore\b|\bafter \d|\bmonths?\b|\bweeks?\b")
IMAGE_PAPER = re.compile(r"(?i)image (?:processing|segmentation|classification|enhancement|encryption|fusion|denoising|augmentation|restoration|retrieval|compression)|"
                         r"convolutional|deep learning|data augmentation|watermark|steganograph|computer vision|object detection")


def load(path: Path) -> Optional[np.ndarray]:
    img = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_GRAYSCALE)
    if img is None:
        return None
    big = max(img.shape)
    return cv2.resize(img, None, fx=MAX_SIDE / big, fy=MAX_SIDE / big, interpolation=cv2.INTER_AREA) if big > MAX_SIDE else img


def _gaps(blank: np.ndarray, least: int = 3) -> list[tuple[int, int]]:
    """Runs of content between runs of at least `least` blank lines."""
    out, start, quiet = [], None, 0
    for i, b in enumerate(blank):
        if b:
            quiet += 1
            if quiet == least and start is not None:
                out.append((start, i - least + 1))
                start = None
        else:
            if start is None:
                start = i
            quiet = 0
    if start is not None:
        out.append((start, len(blank) - quiet))
    return out


def panels(img: np.ndarray, depth: int = 0, at: tuple[int, int] = (0, 0)) -> list[tuple[int, int, int, int]]:
    """Boxes (x, y, w, h), cut recursively along blank lines (white, or black between fluorescence panels)."""
    h, w = img.shape
    if h < MIN_SIDE or w < MIN_SIDE:
        return []
    if depth < 8:
        for axis in (1, 0):
            flat = (np.ptp(np.percentile(img, (2, 98), axis=axis), axis=0) <= 10)
            mean = img.mean(axis=axis)
            parts = _gaps(flat & ((mean > 240) | (mean < 6)))
            size = h if axis == 1 else w
            if len(parts) > 1 or (parts and parts[0] != (0, size) and parts[0][1] - parts[0][0] < size - 4):
                out = []
                for a, b in parts:
                    sub = img[a:b] if axis == 1 else img[:, a:b]
                    out += panels(sub, depth + 1, (at[0], at[1] + a) if axis == 1 else (at[0] + a, at[1]))
                return out
    return [(at[0], at[1], w, h)]


def photographic(p: np.ndarray) -> bool:
    """A photograph, not a chart, drawing or text: few pure-white pixels and a broad spread of greys."""
    hist = np.bincount(p.ravel(), minlength=256) / p.size
    if hist[246:].sum() > 0.25 or p.std() < 6:
        return False
    smooth = np.convolve(hist, np.ones(5), "same")
    if smooth.max() > 0.55:
        return False
    q = hist[hist > 0]
    return float(-(q * np.log2(q)).sum()) > 5.0


def _fine(p: np.ndarray) -> np.ndarray:
    f = p.astype(np.float32)
    return cv2.GaussianBlur(f, (0, 0), 1.0) - cv2.GaussianBlur(f, (0, 0), 8.0)


def _photo_region(p: np.ndarray, region: np.ndarray) -> bool:
    """The matched region itself is a photograph: not blank paper, screen furniture, lettering, a heat map or an alignment."""
    v = p[region]
    if (v > 245).mean() > 0.25 or (v < 12).mean() > 0.5 or v.std() < 6:
        return False
    f = p.astype(np.float32)
    mean = cv2.blur(f, (5, 5))
    sd = np.sqrt(np.maximum(0, cv2.blur(f * f, (5, 5)) - mean * mean))[region]
    commonest = np.sort(np.bincount(v, minlength=256))[::-1][:16].sum() / v.size
    if (sd < 1.5).mean() > 0.4 and commonest > 0.5:      # flat areas in few shades: a drawing or a screen border
        return False
    if np.median(sd) > 24 and commonest > 0.28:          # hard edges in few shades: lettering, an alignment, hatching
        return False
    return True


def _grain(p: np.ndarray, region: np.ndarray) -> float:
    """Lower quartile, over 12-pixel blocks, of the median fine detail. A photograph has some nearly everywhere."""
    x, y, w, h = cv2.boundingRect(region.astype(np.uint8))
    f = p[y:y + h, x:x + w].astype(np.float32)
    h, w = h // 12, w // 12
    fine = np.abs(f - cv2.GaussianBlur(f, (0, 0), 1.0))[:h * 12, :w * 12]
    return float(np.percentile(np.median(fine.reshape(h, 12, w, 12).transpose(0, 2, 1, 3).reshape(h, w, -1), axis=2), 25))


def _ncc(a: np.ndarray, b: np.ndarray, mask: np.ndarray) -> float:
    x, y = a[mask], b[mask]
    x, y = x - x.mean(), y - y.mean()
    d = float(np.sqrt((x * x).sum() * (y * y).sum()))
    return float((x * y).sum()) / d if d > 0 else 0.0


_sift = None


# SIFT's descriptor is 4 rows x 4 columns x 8 directions; a mirror image reverses the rows and the sense of the directions.
_MIRROR = np.arange(128).reshape(4, 4, 8)[::-1][:, :, [0, 7, 6, 5, 4, 3, 2, 1]].ravel()


def features(p: np.ndarray) -> tuple[np.ndarray, Optional[np.ndarray]]:
    global _sift
    if _sift is None:
        cv2.setNumThreads(1)
        _sift = cv2.SIFT_create(nfeatures=1200, contrastThreshold=0.02)
    k, d = _sift.detectAndCompute(p, None)
    if d is None or len(k) < MIN_INLIERS:
        return np.zeros((0, 2), np.float32), None
    d = np.sqrt(d / (d.sum(axis=1, keepdims=True) + 1e-7))
    return np.float32([q.pt for q in k]), d.astype(np.float32)


def mirror(p: np.ndarray, f: tuple) -> tuple[np.ndarray, tuple]:
    """The panel and its features seen in a mirror, without computing the features again."""
    pts, d = f
    if d is None:
        return cv2.flip(p, 1), f
    q = pts.copy()
    q[:, 0] = p.shape[1] - 1 - q[:, 0]
    return cv2.flip(p, 1), (q, d[:, _MIRROR])


def compare(a: np.ndarray, fa: tuple, b: np.ndarray, fb: tuple, itself: str = "") -> Optional[dict[str, Any]]:
    """The region of a that also appears in b, if any. itself: "same" or "mirrored" when b is a, or a is b mirrored."""
    (pa, da), (pb, db) = fa, fb
    if da is None or db is None or len(db) < 3:
        return None
    sim = da @ db.T                                   # unit vectors: larger is closer
    if itself:                                        # leave out each point's match with itself
        at = pa if itself == "same" else np.column_stack([a.shape[1] - 1 - pa[:, 0], pa[:, 1]])
        sim[((at[:, None] - pb[None]) ** 2).sum(-1) < MIN_APART ** 2] = -1
    n = len(sim)
    first = sim.argmax(axis=1)
    s1 = sim[np.arange(n), first]
    # the runner-up must be somewhere else in b: one spot often gives two features
    near = ((pb[first][:, None] - pb[None]) ** 2).sum(-1) < 25
    s2 = np.where(near, -1, sim).max(axis=1)
    good = (s1 > 0) & (np.maximum(0, 2 - 2 * s1) < 0.64 * np.maximum(0, 2 - 2 * s2))
    if good.sum() < MIN_INLIERS:
        return None
    src, dst = pa[good], pb[first[good]]
    m, inl = cv2.estimateAffinePartial2D(src, dst, method=cv2.RANSAC, ransacReprojThreshold=2.5, maxIters=2000, confidence=0.995)
    if m is None or int(inl.sum()) < MIN_INLIERS:
        return None
    keep = inl.ravel().astype(bool)
    if len(np.unique(np.round(dst[keep] / 4), axis=0)) < MIN_INLIERS * 0.7:  # many matches on one spot
        return None
    scale = float(np.hypot(m[0, 0], m[1, 0]))
    h, w = b.shape
    hull = cv2.convexHull(dst[keep].astype(np.float32))
    mask = np.zeros((h, w), np.uint8)
    cv2.fillConvexPoly(mask, np.int32(np.round(hull)), 1)
    region = mask > 0
    area = int(region.sum())
    x, y, rw, rh = cv2.boundingRect(hull)
    if min(rw, rh) < MIN_SIDE * 0.6 or area < MIN_SIDE ** 2 or area / min(a.size * scale * scale, b.size) < MIN_OVERLAP:
        return None
    if not _photo_region(b, region):
        return None
    if itself:                                        # a symmetric shape matching itself is not a copy
        back = cv2.transform(dst[keep][None].astype(np.float32), cv2.invertAffineTransform(m))[0]
        if itself == "mirrored":
            back[:, 0] = a.shape[1] - 1 - back[:, 0]
        other = np.zeros((h, w), np.uint8)
        cv2.fillConvexPoly(other, np.int32(np.round(cv2.convexHull(back.astype(np.float32)))), 1)
        if (region & (other > 0)).sum() > 0.2 * area:
            return None
    warped = cv2.warpAffine(_fine(a), m, (w, h))
    return {"inliers": int(keep.sum()), "scale": round(scale, 3), "overlap": round(min(area / min(a.size * scale * scale, b.size), 1.0), 3),
            "turned": round(float(np.degrees(np.arctan2(m[1, 0], m[0, 0]))), 1), "ncc": round(_ncc(warped, _fine(b), region), 3),
            "region": [int(x), int(y), int(rw), int(rh)], "grain": round(_grain(b, region), 2)}


def _same_file(a: str, b: str) -> bool:
    """One figure supplied twice at different sizes, e.g. F0004_OC.jpg and F0004_PB.jpg, or gr1.jpg and gr1_lrg.jpg."""
    x, y = (re.sub(r"[_-](?:oc|pb|ob|lrg|hr|lr|html|print|online|web)$", "", n.rsplit(".", 1)[0].lower()) for n in (a, b))
    return a != b and x == y


def check_folder(folder: Path, index: dict[str, Any], body: Optional[str] = None) -> tuple[list[Finding], dict[str, Any]]:
    """Findings and a record of what was read, for one archived paper folder."""
    stats: dict[str, Any] = {"images": 0, "unread": [], "panels": 0, "photos": 0, "pairs": 0, "explained": [], "errors": []}
    where: dict[str, dict[str, Any]] = {}
    for it in index.get("items", []):
        if it["kind"] == "figure":
            for f in it["files"]:
                where.setdefault(f, it)
    if body is None:
        art = folder / (index.get("article") or {}).get("name", "")
        body = re.sub(r"<[^>]+>", " ", art.read_text(encoding="utf-8", errors="replace").split("<ref-list", 1)[0]) if art.is_file() else ""
    about_images = len(IMAGE_PAPER.findall(body)) >= 3
    tiles: list[dict[str, Any]] = []
    for f in index.get("files", []):
        if f.get("type") != "image" or f["name"] not in where:
            continue
        if f["name"].rsplit(".", 1)[-1].lower() not in READ:
            stats["unread"].append(f["name"])
            continue
        img = load(folder / f["name"])
        if img is None:
            stats["errors"].append(f["name"])
            continue
        stats["images"] += 1
        for x, y, w, h in panels(img):
            stats["panels"] += 1
            crop = img[y:y + h, x:x + w]
            if len(tiles) < MAX_PANELS and photographic(crop):
                tiles.append({"file": f["name"], "box": (x, y, w, h), "img": crop, "f": features(crop), "item": where[f["name"]]})
    stats["photos"] = len(tiles)
    out: list[Finding] = []
    for i, a in enumerate(tiles):
        flipped, fm = mirror(a["img"], a["f"])
        for b in tiles[i:]:
            if a["item"] is b["item"] and _same_file(a["file"], b["file"]):
                continue
            stats["pairs"] += 1
            me = b is a
            hit, flip = compare(a["img"], a["f"], b["img"], b["f"], "same" if me else ""), False
            if not hit or hit["ncc"] < MIN_NCC:
                hit, flip = compare(flipped, fm, b["img"], b["f"], "mirrored" if me else ""), True
            if not hit or hit["ncc"] < MIN_NCC:
                continue
            la, lb = a["item"]["label"] or a["file"], b["item"]["label"] or b["file"]
            ev = {**hit, "mirrored": flip, "a": {"file": a["file"], "box": a["box"]}, "b": {"file": b["file"], "box": b["box"]}, "one_panel": b is a}
            words = a["item"]["caption"] + " " + b["item"]["caption"] + " " + la + " " + lb
            why = ("scale" if not SCALE[0] <= hit["scale"] <= SCALE[1] else "image paper" if about_images else
                   "drawing or element map" if DRAWN.search(words) else "caption" if EXPLAINED.search(words) else
                   "smooth" if hit["grain"] < MIN_GRAIN else "")
            if why:
                stats["explained"].append({"why": why, **ev})
                continue
            how = ", ".join(x for x in ("mirrored" if flip else "", f"turned {abs(hit['turned']):.0f}°" if abs(hit["turned"]) > 3 else "") if x)
            # ordinary reasons a reviewer should rule out first
            ev["rule_out"] = [x for x in ("mirrored: could be the other side of the same object" if flip else "",
                                          "the caption gives times: could be one subject photographed twice" if SAME_SUBJECT.search(words) else "") if x]
            place = la if la == lb else f"{la} and {lb}"
            out.append(Finding(NAME, VERSION, TIER, "image", "", place, "",
                               f"The same image region appears twice in {place}{' (' + how + ')' if how else ''}. The captions do not mention it.",
                               ev, score=hit["ncc"], threshold=MIN_NCC))
    return out, stats
