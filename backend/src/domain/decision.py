"""Handoff criterion for 纸盒封签压合组合.

Coupons from one roll are correlated, so they may occupy only one side of the release
decision.  When rolls are declared, both of these must hold before a joint trial is
scheduled:

* the median per-roll held-out gain meets the gain threshold, and
* a strict majority of rolls show a positive held-out gain of their own.

Each roll casts exactly one vote toward the median and one toward the majority, so
recording more coupons from a favourable roll cannot inflate its weight, and a single
unfavourable roll cannot sink a batch that genuinely improves on the rest.  A batch
whose gain is only real on a minority of rolls is not release-worthy even if its
pooled average looks good.

A legacy batch that declares no rolls keeps the original coupon-level threshold.  A
batch with a single declared roll cannot be evaluated and falls back to a repeat test.
"""

RULE = {"metric": 'interaction_gain', "operator": '>=', "threshold": 0.05,
        "support": "majority_of_rolls_positive",
        "success_action": 'schedule_joint_trial', "fallback_action": 'repeat_seal_coupon_test'}


def handoff(result):
    value = result["metrics"][RULE["metric"]]
    validation = result["diagnostics"]["validation"]
    grouped = validation.get("grouping", "roll") == "roll"
    units = validation["units"]
    support = validation["supported_units"]
    eligible = value is not None and value >= RULE["threshold"]
    evaluable = validation["scheme"] != "insufficient_rolls" and (units >= 2 or not grouped)
    if grouped:
        majority = support > units / 2 if evaluable else False
    else:
        # Coupon-level batches have no roll votes to require; keep the original threshold.
        majority = True
    release_ready = eligible and majority and evaluable
    if release_ready:
        reason = "median_roll_gain_and_majority_met"
    elif not evaluable:
        reason = "insufficient_rolls_for_release"
    elif not eligible and not majority:
        reason = "gain_and_support_below_gate"
    elif not eligible:
        reason = "median_roll_gain_below_gate"
    else:
        reason = "majority_of_rolls_below_gate"
    return {
        **RULE, "observed": value, "eligible": eligible,
        "grouping": validation["grouping"], "units": units, "supported_units": support,
        "majority_supported": majority, "release_ready": release_ready, "reason": reason,
        "action": RULE["success_action"] if release_ready else RULE["fallback_action"],
        "review_ids": [row["id"] for row in result["records"] if row["review"]],
    }
