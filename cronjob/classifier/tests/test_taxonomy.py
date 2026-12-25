"""New labels and archived model decisions retain explicit version boundaries."""

import copy
from types import SimpleNamespace

import pytest

from classifier import encoder_runtime, models
from classifier.data import import_gpt
from classifier.taxonomy import (
    CATEGORIES,
    LEGACY_CATEGORIES,
    LEGACY_TAXONOMY_VERSION,
    TAXONOMY_VERSION,
    categories_for,
    project_category,
    project_scores,
)


def test_projection_retains_other_and_distinguishes_hard_decisions_from_probability_mass():
    scores = dict.fromkeys(LEGACY_CATEGORIES, 0.0)
    scores.update(coding=0.3, **{"bug-fixing": 0.3, "other": 0.4})
    merged = project_scores(scores, LEGACY_TAXONOMY_VERSION)
    assert tuple(merged) == CATEGORIES
    assert merged["coding"] == 0.6 and merged["other"] == 0.4
    assert project_category(max(scores, key=scores.get), LEGACY_TAXONOMY_VERSION) == "other"
    assert max(merged, key=merged.get) == "coding"
    assert project_category("bug-fixing", LEGACY_TAXONOMY_VERSION) == "coding"
    assert project_scores(merged, TAXONOMY_VERSION) == merged
    with pytest.raises(ValueError, match="invalid"):
        project_category("bug-fixing", TAXONOMY_VERSION)
    with pytest.raises(ValueError, match="Unsupported"):
        categories_for("future")
    with pytest.raises(ValueError, match="sum to one"):
        project_scores(dict.fromkeys(CATEGORIES, 0.0), TAXONOMY_VERSION)


def test_import_records_original_category_and_hash_without_mutating_saved_evidence():
    source = {
        "model": "synthetic",
        "reasoning_effort": "high",
        "taxonomy_version": LEGACY_TAXONOMY_VERSION,
        "classifications": [
            {
                "original_codex_session_id": "session",
                "original_codex_turn_id": "turn",
                "classification_input_sha256": "a" * 64,
                "category": "bug-fixing",
                "reason": "Fix the synthetic failure",
            }
        ],
    }
    before = copy.deepcopy(source)
    row = import_gpt(source)[0]
    assert source == before
    assert (row["category"], row["source_category"]) == ("coding", "bug-fixing")
    assert (row["taxonomy"], row["source_taxonomy"]) == (TAXONOMY_VERSION, LEGACY_TAXONOMY_VERSION)
    assert row["input_sha256"] == "a" * 64
    assert row["configuration"]["taxonomy"] == TAXONOMY_VERSION
    with pytest.raises(ValueError, match="Unsupported"):
        import_gpt({**source, "taxonomy_version": "future"})


@pytest.mark.parametrize(
    "version,categories", [(TAXONOMY_VERSION, CATEGORIES), (LEGACY_TAXONOMY_VERSION, LEGACY_CATEGORIES)]
)
def test_encoder_keeps_checkpoint_class_order_and_native_taxonomy(tmp_path, monkeypatch, version, categories):
    import importlib.metadata

    meta = {
        "taxonomy": version,
        "categories": list(categories),
        "preprocessing": encoder_runtime.PREPROCESSING,
        "environment": {"transformers": "synthetic"},
        "base_model": {},
    }
    monkeypatch.setattr(encoder_runtime, "verify", lambda *a: meta)
    monkeypatch.setattr(importlib.metadata, "version", lambda *a: "synthetic")
    monkeypatch.setattr(encoder_runtime, "manifest_hash", lambda *a: "checksum")

    def load(*a, **kwargs):
        assert kwargs["categories"] == categories
        return SimpleNamespace(eval=lambda: None), object()

    monkeypatch.setattr(encoder_runtime, "load_model", load)
    monkeypatch.setattr(encoder_runtime, "tokenize", lambda *a: {"input_ids": [1]})
    scores = [0.0] * len(categories)
    scores[2] = 1.0
    monkeypatch.setattr(encoder_runtime, "probabilities", lambda *a: [scores])
    encoder = encoder_runtime.Encoder(tmp_path, "cpu")
    row = encoder.predict([{"request_id": "synthetic", "target_turn": [], "preceding_turn_context": []}])[0]
    assert row["category"] == categories[2]
    assert row["taxonomy"] == version
    assert tuple(row["scores"]) == categories
    meta["categories"] = list(reversed(categories))
    with pytest.raises(ValueError, match="contract differs"):
        encoder_runtime.Encoder(tmp_path, "cpu")


def test_legacy_dataset_is_readable_but_requires_new_revision_before_training(monkeypatch):
    meta = {
        "preprocessing": models.PREPROCESSING,
        "taxonomy": LEGACY_TAXONOMY_VERSION,
        "categories": list(LEGACY_CATEGORIES),
    }
    models.compatible(meta)
    monkeypatch.setattr(models, "verify", lambda *a: meta)
    with pytest.raises(ValueError, match="prepare a new revision"):
        models.dataset("synthetic")
