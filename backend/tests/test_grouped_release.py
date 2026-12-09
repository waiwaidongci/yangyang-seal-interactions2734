"""Grouped-release behaviour for 纸盒封签压合组合 (no database required)."""
import copy
import time

import pytest

from src.domain import algorithm, decision
from src.domain.contract import Observation, Parameters, normalize
from src.domain.fixture import sample_rows


PARAMS = Parameters()


def run(rows):
    result = algorithm.evaluate(rows, PARAMS)
    return result, decision.handoff(result)


def report(rows):
    result = algorithm.evaluate(rows, PARAMS)
    return {
        "metrics": result["metrics"], "diagnostics": result["diagnostics"],
        "handoff": decision.handoff(result),
        "artifact": {"columns": list(result["records"][0]), "records": result["records"]},
    }


def roll_batch(gain=True, rolls=6, per_roll=10):
    """Synthetic batch where only some rolls carry a true interaction."""
    rows = []
    for r in range(rolls):
        for i in range(per_roll):
            dwell = 2 + (i % 5) * 1.1
            humidity = 30 + (i * 3 + r) % 25
            stock = 100 + (i * 7 + r * 5) % 40
            peel = 12 + 0.4 * (dwell - 4) + 0.01 * (stock - 120)
            if gain and r % 3 != 2:  # two thirds of the rolls improve with the joint term
                peel += 0.9 * (dwell - 4) * ((humidity - 45) / 20)
            rows.append({
                "id": f"b{r:02d}-{i:02d}", "roll_id": f"roll-{r:02d}",
                "dwell_s": dwell, "humidity": humidity, "stock_gsm": stock, "peel_n": peel,
            })
    return rows


def test_demo_batch_is_order_invariant():
    rows = sample_rows()
    first, first_handoff = run(rows)
    shuffled = copy.deepcopy(rows)
    shuffled.reverse()
    second, second_handoff = run(shuffled)
    assert first["metrics"] == second["metrics"]
    assert first_handoff["release_ready"] == second_handoff["release_ready"]
    assert sorted(first_handoff["review_ids"]) == sorted(second_handoff["review_ids"])


def test_demo_batch_has_twelve_rolls_and_releases():
    result, handoff = run(sample_rows())
    assert handoff["grouping"] == "roll"
    assert result["diagnostics"]["validation"]["units"] == 12
    assert handoff["supported_units"] == 12
    assert handoff["release_ready"] is True
    assert handoff["action"] == decision.RULE["success_action"]


def test_duplicate_coupons_from_one_roll_do_not_amplify_its_weight():
    rows = sample_rows()
    _, base = run(rows)
    duplicated = rows + [
        {"id": f"{row['id']}-dup{k}", **{key: row[key] for key in row if key != "id"}}
        for row in rows if row["roll_id"] == "roll-01" for k in range(10)
    ]
    _, grown = run(duplicated)
    # Same 12 rolls, one vote each; the median is essentially unchanged.
    assert grown["units"] == base["units"] == 12
    assert abs(grown["observed"] - base["observed"]) < 0.01
    assert grown["release_ready"] == base["release_ready"]


def test_no_improvement_batch_cannot_pass_via_a_favourable_roll():
    rows = roll_batch(gain=False)
    _, handoff = run(rows)
    assert handoff["release_ready"] is False
    assert handoff["action"] == decision.RULE["fallback_action"]


def test_one_unfavourable_roll_cannot_stop_a_genuine_improvement():
    rows = sample_rows()
    # Destroy the joint signal on one roll only; the other eleven still improve.
    for row in rows:
        if row["roll_id"] == "roll-01":
            row["peel_n"] = 12.0 + (row["dwell_s"] % 2) * 0.01
    _, handoff = run(rows)
    assert handoff["supported_units"] == handoff["units"] - 1
    assert handoff["majority_supported"] is True
    assert handoff["release_ready"] is True


def test_a_minority_of_improving_rolls_is_not_release_ready():
    rows = sample_rows()
    # Keep the joint signal on only five of the twelve rolls; the rest become additive.
    supported = {"roll-00", "roll-01", "roll-02", "roll-03", "roll-04"}
    for row in rows:
        if row["roll_id"] not in supported:
            row["peel_n"] = 12.0 + (row["dwell_s"] % 2) * 0.01
    _, handoff = run(rows)
    assert handoff["supported_units"] == 5
    assert handoff["majority_supported"] is False
    assert handoff["release_ready"] is False


def test_single_declared_roll_falls_back():
    rows = [{**row, "roll_id": "solo"} for row in sample_rows()[:40]]
    _, handoff = run(rows)
    assert handoff["grouping"] == "roll"
    assert handoff["units"] == 1
    assert handoff["release_ready"] is False
    assert handoff["reason"] == "insufficient_rolls_for_release"


def test_batches_without_rolls_keep_the_original_threshold():
    rows = [{key: value for key, value in row.items() if key != "roll_id"} for row in sample_rows()]
    result, handoff = run(rows)
    assert handoff["grouping"] == "coupon"
    assert handoff["eligible"] is True
    assert handoff["release_ready"] is True


def test_partially_labelled_batch_is_rejected():
    rows = [{key: value for key, value in row.items()} for row in sample_rows()]
    rows[0]["roll_id"] = None
    with pytest.raises(ValueError):
        normalize(rows)


def test_roll_field_is_optional_in_the_contract():
    base = {"id": "a", "dwell_s": 4.0, "humidity": 40.0, "stock_gsm": 150.0, "peel_n": 12.0}
    assert Observation.model_validate(base).roll_id is None
    assert Observation.model_validate({**base, "roll_id": "r-1"}).roll_id == "r-1"


def test_weak_coupon_list_uses_eleven_newtons_and_stays_order_stable():
    rows = sample_rows()
    first, handoff = run(rows)
    second, _ = run(list(reversed(rows)))
    assert len(handoff["review_ids"]) == len(first["records"]) - sum(
        record["estimated_peel_n"] >= 11 for record in first["records"]
    )
    assert sorted(handoff["review_ids"]) == sorted(
        record["id"] for record in second["records"] if record["estimated_peel_n"] < 11
    )


def test_recomputation_is_deterministic_for_retries():
    first = report(sample_rows())
    second = report(sample_rows())
    assert first == second
    # The release state and the sub-11 N list are identical across the retry.
    assert first["handoff"]["release_ready"] == second["handoff"]["release_ready"]
    assert sorted(first["handoff"]["review_ids"]) == sorted(second["handoff"]["review_ids"])


def test_demo_batch_completes_within_two_seconds():
    rows = sample_rows()
    started = time.perf_counter()
    report(rows)
    assert time.perf_counter() - started < 2.0
