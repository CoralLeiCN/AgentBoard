"""Deterministic revisions of saved decisions; never invoke or relabel a model."""

from copy import deepcopy
from typing import Any

from .taxonomy import CATEGORIES, TAXONOMY_VERSION, categories_for, project_category, project_scores

PROJECTION_VERSION = "purpose-label-merge-v1"


def project_prediction(row: dict[str, Any], source_taxonomy: str) -> dict[str, Any]:
    """Preserve the hard decision and retain native probabilities separately.

    Merged probabilities can have a different argmax. They are supplementary
    evidence, not a replacement decision or a fresh seven-class model output.
    """
    categories_for(source_taxonomy)
    result = deepcopy(row)
    for field in ("taxonomy", "taxonomy_version"):
        if field in row and row[field] != source_taxonomy:
            raise ValueError("Prediction taxonomy differs from its source")
    if row.get("label_projection"):
        if source_taxonomy == TAXONOMY_VERSION and row["label_projection"] == PROJECTION_VERSION:
            return result
        raise ValueError("Unsupported existing label projection")
    result.update(
        category=project_category(row["category"], source_taxonomy),
        taxonomy=TAXONOMY_VERSION,
        source_category=row["category"],
        source_taxonomy=source_taxonomy,
        label_projection=PROJECTION_VERSION,
    )
    if "taxonomy_version" in row:
        result["taxonomy_version"] = TAXONOMY_VERSION
    if "categories" in row:
        if row["categories"] != list(categories_for(source_taxonomy)):
            raise ValueError("Prediction category order differs from its source")
        result["source_categories"] = result["categories"]
        result["categories"] = list(CATEGORIES)
    if "configuration" in row:
        configuration = result["configuration"]
        for field in ("taxonomy", "taxonomy_version"):
            if field in configuration and configuration[field] != source_taxonomy:
                raise ValueError("Configuration taxonomy differs from its source")
        result["source_configuration"] = deepcopy(configuration)
        configuration["taxonomy"] = TAXONOMY_VERSION
        if "taxonomy_version" in configuration:
            configuration["taxonomy_version"] = TAXONOMY_VERSION
    for field in ("scores", "probabilities"):
        if field not in row:
            continue
        merged = project_scores(row[field], source_taxonomy)
        # JSON serialization can reorder keys; tied maxima remain valid decisions.
        if row[field][row["category"]] != max(row[field].values()):
            raise ValueError("Native scores disagree with the saved decision")
        result["source_" + field] = result.pop(field)
        result["merged_" + field] = merged
        result["merged_" + field + "_argmax"] = max(merged, key=merged.get)
    return result


def projection_metadata(source_taxonomy: str, reference: dict[str, Any]) -> dict[str, Any]:
    categories_for(source_taxonomy)
    return {
        "version": PROJECTION_VERSION,
        "source_taxonomy": source_taxonomy,
        "target_taxonomy": TAXONOMY_VERSION,
        "source_reference": deepcopy(reference),
        "mapping": {c: project_category(c, source_taxonomy) for c in categories_for(source_taxonomy)},
        "decision_policy": "Map the saved winning category; do not select a new probability argmax.",
        "reason_policy": "Preserve original explanations, including historical category wording.",
        "model_calls": 0,
        "retrained": False,
    }
