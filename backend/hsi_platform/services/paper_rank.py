from __future__ import annotations

import re

PAPER_PARTITIONS = ("", "1区", "2区", "3区", "4区", "会议", "预印本")

VENUE_ALIASES = {
    "if": "Information Fusion",
    "tgrs": "IEEE Transactions on Geoscience and Remote Sensing",
    "grsl": "IEEE Geoscience and Remote Sensing Letters",
    "jstars": "IEEE Journal of Selected Topics in Applied Earth Observations and Remote Sensing",
    "tpami": "IEEE Transactions on Pattern Analysis and Machine Intelligence",
    "isprs": "ISPRS Journal of Photogrammetry and Remote Sensing",
    "arxiv": "arXiv preprint",
    "preprint": "arXiv preprint",
}

_CONFERENCE_WORDS = (
    "conference", "proceedings", "workshop", "symposium", "icml", "iclr",
    "iccv", "eccv", "cvpr", "neurips", "aaai", "ijcai", "icassp",
)
_PREPRINT_WORDS = ("arxiv", "preprint", "under review")

_ONE_ZONE = (
    "transactions on geoscience and remote sensing",
    "isprs journal of photogrammetry and remote sensing",
    "pattern analysis and machine intelligence",
    "information fusion",
    "nature communications",
)
_TWO_ZONE = (
    "selected topics in applied earth observations",
    "geoscience and remote sensing letters",
    "remote sensing",
    "scientific reports",
    "neurocomputing",
)
_THREE_ZONE = ("heliyon",)


def normalize_venue(value: str | None) -> str:
    text = " ".join(str(value or "").split()).strip()
    if not text:
        return ""
    return VENUE_ALIASES.get(text.casefold(), text)


def cas_partition(venue: str | None) -> str:
    """Map a journal/conference name to a coarse CAS partition label.

    This is a local, editable heuristic rather than an authoritative copy of
    the annual CAS journal ranking; users can override it on each paper.
    """
    text = normalize_venue(venue).casefold()
    if not text:
        return ""
    if any(word in text for word in _PREPRINT_WORDS):
        return "预印本"
    if any(word in text for word in _CONFERENCE_WORDS):
        return "会议"
    if any(word in text for word in _ONE_ZONE):
        return "1区"
    if any(word in text for word in _TWO_ZONE):
        return "2区"
    if any(word in text for word in _THREE_ZONE):
        return "3区"
    if re.search(r"\b4\s*区\b", text):
        return "4区"
    return ""
