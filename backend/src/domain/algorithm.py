"""Measure the incremental value of pairwise press settings on unseen coupons.

Coupons cut from the same paper roll are not independent evidence.  Validation is
therefore grouped by roll: a roll is either entirely held out or entirely used for
fitting, never split across both sides.  Each roll carries the same total weight in
fitting and in scoring, so recording another coupon from a roll cannot amplify that
roll's influence.  The headline gain is the median of the per-unit held-out gains: one
vote per roll (per coupon for an ungrouped legacy batch).  Per-unit gains are always
computed, even when the fold count is capped for a very large batch, so one vote per
unit is never diluted by how many folds were used.

A batch that declares no rolls at all retains the original coupon-level split.  A
single declared roll cannot be held out anywhere, so it reports ``insufficient_rolls``
and the handoff falls back rather than dressing a coupon-level split up as roll
evidence.
"""
import numpy as np
from sklearn.linear_model import Ridge
from sklearn.model_selection import GroupKFold, KFold
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import PolynomialFeatures, StandardScaler

from src.domain.numeric import matrix, number


FEATURES = ["dwell_s", "humidity", "stock_gsm"]
REVIEW_THRESHOLD_N = 11
MAX_FOLDS = 96
SUPPORT_THRESHOLD = 0.05


def _weights(group_counts, inverse, indices):
    """Give every roll the same total weight; return weights summing to len(indices)."""
    weights = 1.0 / group_counts[inverse[indices]]
    return weights * len(indices) / weights.sum()


def _grouped_rows(rows):
    """Sort by ID so a re-import in a different row order yields identical output."""
    ordered = sorted(rows, key=lambda row: row["id"])
    declared = any(row.get("roll_id") for row in ordered)
    if declared:
        labels = np.array([row["roll_id"] for row in ordered])
    else:
        # Legacy batch: each coupon is its own validation unit.
        labels = np.array([f"row:{row['id']}" for row in ordered])
    return ordered, labels, declared


def evaluate(rows, params):
    if len(rows) < 2:
        raise ValueError("Grouped validation requires at least two observations.")
    ordered, labels, declared = _grouped_rows(rows)
    features = matrix(ordered, FEATURES)
    target = matrix(ordered, ["peel_n"]).ravel()
    groups, inverse, counts = np.unique(labels, return_inverse=True, return_counts=True)
    folds = int(min(MAX_FOLDS, len(groups)))
    grouping = "roll" if declared else "coupon"

    estimates = np.empty(len(ordered))
    if declared and len(groups) < 2:
        # One declared roll: every coupon would appear on both sides of any split, so
        # there is no independent roll evidence to report.
        estimates[:] = np.nan
        gains = []
        unit_interaction_errors = []
        unit_linear_errors = []
        validation = {
            "scheme": "insufficient_rolls", "grouping": grouping,
            "units": int(len(groups)), "folds": 0, "supported_units": 0,
            "fold_gain_min": None, "fold_gain_max": None,
        }
    else:
        if declared:
            splits = GroupKFold(n_splits=folds).split(features, target, groups=labels)
            scheme = "leave_one_roll_out" if folds == len(groups) else "grouped_kfold"
        else:
            splits = KFold(n_splits=folds, shuffle=True, random_state=21).split(features)
            scheme = "leave_one_out" if folds == len(groups) else "coupon_kfold"
        # A unit (roll or coupon) is never split across folds, so every unit appears in
        # exactly one test fold and its gain is measured against a model that never saw
        # it.  Collecting errors per unit makes one vote per unit regardless of how many
        # folds the batch was divided into.
        unit_interaction_errors = {}
        unit_linear_errors = {}
        for train, test in splits:
            fit_weights = _weights(counts, inverse, train)
            transform = PolynomialFeatures(degree=2, interaction_only=True, include_bias=False)
            interaction = make_pipeline(StandardScaler(), transform, Ridge(alpha=params.ridge_alpha))
            linear = make_pipeline(StandardScaler(), Ridge(alpha=params.ridge_alpha))
            # Sample weights reach Ridge directly; the scalers see the weighted fit unchanged.
            interaction.fit(features[train], target[train], ridge__sample_weight=fit_weights)
            linear.fit(features[train], target[train], ridge__sample_weight=fit_weights)
            prediction = interaction.predict(features[test])
            estimates[test] = prediction
            for unit in np.unique(labels[test]):
                in_test = labels[test] == unit
                mask = test[in_test]
                unit_interaction_errors[unit] = float(np.mean(np.abs(target[mask] - prediction[in_test])))
                unit_linear_errors[unit] = float(np.mean(np.abs(target[mask] - linear.predict(features[mask]))))
        unit_interaction_errors = list(unit_interaction_errors.values())
        unit_linear_errors = list(unit_linear_errors.values())
        gains = [
            (linear_error - interaction_error) / max(linear_error, 1e-9)
            for interaction_error, linear_error in zip(unit_interaction_errors, unit_linear_errors)
        ]
        validation = {
            "scheme": scheme,
            "grouping": grouping,
            "units": int(len(groups)),
            "folds": folds,
            "supported_units": int(np.sum(np.array(gains) >= SUPPORT_THRESHOLD)),
            "fold_gain_min": number(np.min(gains)),
            "fold_gain_max": number(np.max(gains)),
        }

    diagnostics_full = _diagnostics(features, target, counts, inverse, params)
    return {
        "metrics": {
            "interaction_gain": number(np.median(gains)) if len(gains) else None,
            "holdout_mae_n": number(np.mean(unit_interaction_errors)) if unit_interaction_errors else None,
        },
        "diagnostics": {
            "linear_mae_n": number(np.mean(unit_linear_errors)) if unit_linear_errors else None,
            "standardized_terms": diagnostics_full,
            "validation": validation,
        },
        "records": [
            {
                "id": row["id"],
                "roll_id": row.get("roll_id"),
                "estimated_peel_n": None if np.isnan(estimate) else number(estimate),
                "actual_peel_n": number(target[idx]),
                "review": bool(not np.isnan(estimate) and estimate < REVIEW_THRESHOLD_N),
            }
            for idx, (row, estimate) in enumerate(zip(ordered, estimates))
        ],
    }


def _diagnostics(features, target, counts, inverse, params):
    """Fit one weighted model over the full batch to report standardized terms."""
    weights = _weights(counts, inverse, np.arange(len(features)))
    interaction = make_pipeline(
        StandardScaler(),
        PolynomialFeatures(degree=2, interaction_only=True, include_bias=False),
        Ridge(alpha=params.ridge_alpha),
    )
    interaction.fit(features, target, ridge__sample_weight=weights)
    transform = interaction[1]
    return dict(zip(transform.get_feature_names_out(FEATURES), map(number, interaction[-1].coef_)))


