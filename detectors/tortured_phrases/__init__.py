"""Find garbled synonyms of standard technical terms ("profound learning" for deep learning).

The list follows the pattern documented by Cabanac, Labbé and Magazinov (2021, arXiv:2107.06751).
Two different phrases are needed before a paper is flagged.
"""
from __future__ import annotations

import re

from detectors.common import Finding, plain, sentence_around

NAME, VERSION, TIER = "tortured_phrases", "0.2.0", "T2"
MIN_PHRASES = 2
PHRASES = {
    "profound learning": "deep learning", "profound neural": "deep neural", "counterfeit consciousness": "artificial intelligence",
    "man-made consciousness": "artificial intelligence", "man-made brainpower": "artificial intelligence", "human-made intelligence": "artificial intelligence",
    "counterfeit neural": "artificial neural", "fake neural": "artificial neural", "colossal information": "big data",
    "information distribution center": "data warehouse", "haze figuring": "cloud computing",
    "distributed figuring": "distributed computing", "cloud figuring": "cloud computing", "versatile organization": "mobile network", "irregular woodland": "random forest",
    "irregular backwoods": "random forest", "arbitrary woodland": "random forest", "arbitrary backwoods": "random forest",
    "credulous bayes": "naive Bayes", "gullible bayes": "naive Bayes", "innocent bayes": "naive Bayes", "choice tree": "decision tree", "bolster vector": "support vector",
    "help vector machine": "support vector machine", "k-closest neighbor": "k-nearest neighbour", "hereditary calculation": "genetic algorithm",
    "transformative calculation": "evolutionary algorithm", "molecule swarm": "particle swarm", "mean square blunder": "mean square error",
    "mean squared blunder": "mean squared error", "flag to commotion": "signal to noise", "signal to clamor": "signal to noise",
    "irregular esteem": "random value", "arbitrary esteem": "random value", "elite figuring": "high-performance computing", "picture division": "image segmentation", "facial acknowledgment": "face recognition",
    "discourse acknowledgment": "speech recognition", "bosom peril": "breast cancer", "bosom malignancy": "breast cancer", "bosom disease": "breast cancer",
    "bosom tumor": "breast tumour", "lung malignant growth": "lung cancer", "malignant growth cell": "cancer cell", "kidney disappointment": "kidney failure", "renal disappointment": "renal failure",
    "heart disappointment": "heart failure", "cardiovascular breakdown": "heart failure", "invulnerable framework": "immune system", "resistant framework": "immune system",
    "insusceptible framework": "immune system", "focal sensory system": "central nervous system", "cell reinforcement": "antioxidant", "free extremist": "free radical", "receptive oxygen species": "reactive oxygen species",
    "lactose bigotry": "lactose intolerance", "glucose bigotry": "glucose intolerance", "attractive reverberation": "magnetic resonance", "warm conductivity": "thermal conductivity", "surface region to volume": "surface area to volume",
    "x-beam diffraction": "X-ray diffraction", "leftover vitality": "residual energy", "sunlight based energy": "solar energy", "sun powered cell": "solar cell",
    "bit error proportion": "bit error rate", "remote sensor organization": "wireless sensor network", "underground creepy crawly": "ant colony",
}
_RX = re.compile(r"\b(" + "|".join(sorted((re.escape(p) for p in PHRASES), key=len, reverse=True)) + r")\w{0,3}\b", re.I)


def run(paper) -> tuple[list[Finding], int]:
    hits: dict[str, tuple[str, str]] = {}
    checked = 0
    for b in paper.blocks:
        if b["t"] != "p" or b.get("ref") is not None:
            continue
        checked += 1
        text = plain(b)
        for m in _RX.finditer(text):
            hits.setdefault(m.group(1).lower(), (b["k"], sentence_around(text, m.start(), m.end(), 160)))
    if len(hits) < MIN_PHRASES:
        return [], checked
    return [Finding(NAME, VERSION, TIER, "text", k, f"“{p}”", q, f"“{p}” stands where the usual term is “{PHRASES[p]}”. The paper has {len(hits)} such phrases.",
                    {"phrase": p, "usual_term": PHRASES[p], "phrases_in_paper": len(hits)}, score=len(hits), threshold=MIN_PHRASES)
            for p, (k, q) in list(hits.items())[:8]], checked
