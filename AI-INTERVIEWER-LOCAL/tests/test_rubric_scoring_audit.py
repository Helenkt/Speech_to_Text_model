"""Metamorphic checks independent of model wording and individual course facts."""
from copy import deepcopy
from itertools import permutations
import random

import pytest

from app.services.rubric_scoring import RubricScorer


@pytest.mark.parametrize("seed", range(30))
def test_weighted_scores_ignore_order_and_common_weight_scale(seed):
    rng = random.Random(seed)
    points = ["Claim A", "Claim B", "Claim C", "Claim D"]
    weights = {point: rng.randint(1, 20) for point in points}
    credits = {"met": 1, "partial": .5, "contradicted": 0, "missing": 0}
    rows = [{"point": point, "status": rng.choice(list(credits))} for point in points]
    before = deepcopy(rows)
    expected = round(10 * sum(weights[row["point"]] * credits[row["status"]] for row in rows) / sum(weights.values()), 2)
    for order in permutations(points):
        for scale in (1, 3):
            question = {"key_points": list(order), "key_point_weights": {key: value * scale for key, value in weights.items()}}
            result = RubricScorer(question).score(list(reversed(rows)))
            assert result["score"] == pytest.approx(expected, abs=.011)
            assert result["possible_score_interval"] == [result["score"], result["score"]]
            assert result["decision_state"] == "graded"
            assert result["unresolved_criterion_count"] == 0
    assert rows == before


@pytest.mark.parametrize("uncertain_weight,flag", [(49, False), (50, False), (51, True)])
def test_uncertainty_flag_uses_strict_weighted_majority(uncertain_weight, flag):
    question = {"key_points": ["Known", "Unknown"],
                "key_point_weights": {"Known": 100 - uncertain_weight, "Unknown": uncertain_weight}}
    result = RubricScorer(question).score([
        {"point": "Known", "status": "met"},
        {"point": "Unknown", "status": "unresolved"},
    ])
    assert result["uncertainty_flag"] is flag
    assert result["uncertain_weight_percent"] == uncertain_weight
    assert result["temporary_score"] == round((100 - uncertain_weight) / 10, 2)
    assert result["possible_score_interval"] == [result["temporary_score"], 10]


@pytest.mark.parametrize("weights", [
    {"A": 0, "B": 1}, {"A": -1, "B": 1}, {"A": float("nan"), "B": 1},
    {"A": float("inf"), "B": 1}, {"A": 101, "B": 1}, {"A": True, "B": 1},
    {"A": 1}, {"A": "6", "B": 4}, {"A": 6, "B": 4, "Extra": 1},
])
def test_invalid_external_weights_are_rejected(weights):
    with pytest.raises(ValueError):
        RubricScorer({"key_points": ["A", "B"], "key_point_weights": weights})


@pytest.mark.parametrize("rows", [
    [{"point": "A", "status": "met"}, {"point": "A", "status": "met"}],
    [{"point": "A", "status": "met"}, {"point": "Extra", "status": "met"}],
    [{"point": "A", "status": "met"}],
    [],
])
def test_missing_duplicate_or_unknown_criteria_cannot_be_final(rows):
    result = RubricScorer({"key_points": ["A", "B"]}).score(rows)
    assert result["decision_state"] == "invalid_assessment"
    assert result["score"] is None
    assert result["temporary_score"] is None
