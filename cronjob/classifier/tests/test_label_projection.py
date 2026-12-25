import copy

import pytest

from classifier.evaluation import valid_prediction
from classifier.label_projection import project_prediction, projection_metadata
from classifier.taxonomy import CATEGORIES, LEGACY_CATEGORIES, LEGACY_TAXONOMY_VERSION, TAXONOMY_VERSION


def prediction(category="other"):
    scores = dict.fromkeys(LEGACY_CATEGORIES, 0.0)
    scores.update(coding=0.3, **{"bug-fixing": 0.3, "other": 0.4})
    return {
        "category": category,
        "scores": scores,
        "taxonomy": LEGACY_TAXONOMY_VERSION,
        "categories": list(LEGACY_CATEGORIES),
        "input_sha256": "a" * 64,
        "checkpoint_sha256": "b" * 64,
        "reason": "Original explanation mentions bug-fixing.",
        "configuration": {"taxonomy": LEGACY_TAXONOMY_VERSION, "model": "synthetic"},
        "classified_at": "2026-01-01T00:00:00Z",
        "prompt_compliance_errors": [],
    }


def test_projection_preserves_inputs_provenance_and_hard_decision_when_argmax_changes():
    row = prediction()
    before = copy.deepcopy(row)
    projected = project_prediction(row, LEGACY_TAXONOMY_VERSION)
    assert row == before
    assert projected["category"] == "other"
    assert projected["merged_scores_argmax"] == "coding"
    assert projected["merged_scores"]["coding"] == 0.6
    assert projected["source_scores"] == row["scores"]
    assert "scores" not in projected
    for field in ("input_sha256", "checkpoint_sha256", "reason", "classified_at", "prompt_compliance_errors"):
        assert projected[field] == row[field]
    assert projected["categories"] == list(CATEGORIES)
    assert projected["source_configuration"] == row["configuration"]
    assert valid_prediction(projected)
    assert project_prediction(projected, TAXONOMY_VERSION) == projected


@pytest.mark.parametrize("category", LEGACY_CATEGORIES)
def test_all_native_categories_map_and_no_error_status_becomes_valid(category):
    row = {"category": category, "error": "retained failure"}
    projected = project_prediction(row, LEGACY_TAXONOMY_VERSION)
    assert projected["category"] == ("coding" if category == "bug-fixing" else category)
    assert projected["source_category"] == category
    assert not valid_prediction(projected)


@pytest.mark.parametrize("mutation", ["taxonomy", "order", "sum", "winner", "configuration"])
def test_mismatched_source_contract_fails_before_conversion(mutation):
    row = prediction()
    if mutation == "taxonomy":
        row["taxonomy"] = TAXONOMY_VERSION
    elif mutation == "order":
        row["categories"].reverse()
    elif mutation == "sum":
        row["scores"]["coding"] = 0.9
    elif mutation == "winner":
        row["category"] = "coding"
    else:
        row["configuration"]["taxonomy"] = "unknown"
    with pytest.raises(ValueError):
        project_prediction(row, LEGACY_TAXONOMY_VERSION)


def test_metadata_distinguishes_projection_from_fresh_inference():
    reference = {"sha256": "c" * 64}
    metadata = projection_metadata(LEGACY_TAXONOMY_VERSION, reference)
    assert metadata["source_reference"] == reference
    assert metadata["mapping"]["bug-fixing"] == "coding"
    assert metadata["model_calls"] == 0 and metadata["retrained"] is False


def test_serialized_score_key_order_does_not_reject_a_tied_winner():
    row = prediction("coding")
    row["scores"] = dict(sorted(dict.fromkeys(LEGACY_CATEGORIES, 0.0).items()))
    row["scores"].update(coding=0.5, analysis=0.5)
    assert max(row["scores"], key=row["scores"].get) == "analysis"
    projected = project_prediction(row, LEGACY_TAXONOMY_VERSION)
    assert projected["category"] == "coding"
