"""Versioned purpose contracts, independent of the AgentBoard runtime."""

import math
from collections.abc import Mapping

TAXONOMY_VERSION = "session-purpose-v2"
LEGACY_TAXONOMY_VERSION = "session-purpose-v1"
LEGACY_CATEGORIES = (
    "writing",
    "coding",
    "bug-fixing",
    "research",
    "analysis",
    "creative-media",
    "guidance",
    "other",
)
CATEGORIES = tuple(c for c in LEGACY_CATEGORIES if c != "bug-fixing")


def categories_for(version: str) -> tuple[str, ...]:
    if version == TAXONOMY_VERSION:
        return CATEGORIES
    if version == LEGACY_TAXONOMY_VERSION:
        return LEGACY_CATEGORIES
    raise ValueError("Unsupported classification taxonomy")


def project_category(category: str, source_version: str) -> str:
    """Map a saved hard decision to v2 without claiming a new model inference."""
    if category not in categories_for(source_version):
        raise ValueError("Category is invalid for its source taxonomy")
    return "coding" if category == "bug-fixing" else category


def project_scores(scores: Mapping[str, float], source_version: str) -> dict[str, float]:
    """Sum coding/debugging probability mass; its argmax may differ from a mapped hard label."""
    if set(scores) != set(categories_for(source_version)):
        raise ValueError("Score categories differ from source taxonomy")
    if any(type(v) not in (int, float) or not math.isfinite(v) or not 0 <= v <= 1 for v in scores.values()):
        raise ValueError("Invalid category scores")
    if not math.isclose(sum(scores.values()), 1, abs_tol=1e-5):
        raise ValueError("Category scores must sum to one")
    merged = dict.fromkeys(CATEGORIES, 0.0)
    for category, score in scores.items():
        merged[project_category(category, source_version)] += score
    return merged
