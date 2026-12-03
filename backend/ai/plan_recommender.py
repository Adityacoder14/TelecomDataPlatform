"""
PLAN RECOMMENDER
================

Ranks the REAL plans from the Plans table against what a customer needs.
It uses clear scoring rules (not a black box), so every recommendation
comes with reasons the customer can understand.

Score out of 100:
  - Needs met (up to 70): data counts most (35), then voice (20), then SMS (15).
    A plan that covers a need gets the full points; a plan that covers
    only part of it gets part of the points.
  - Price (up to 30): within budget scores well; the cheaper a plan that
    still meets the needs, the better. Over budget loses points.
  - Wrong plan type (Prepaid/Postpaid) when the customer asked for one: -40.
"""


WEIGHTS = {"data": 35, "voice": 20, "sms": 15}
PRICE_POINTS = 30


def _coverage(offered: float, needed: float) -> float:
    """1.0 = fully covered, 0.5 = half covered, ..."""
    if needed <= 0:
        return 1.0
    return max(0.0, min(1.0, offered / needed))


def recommend(plans: list[dict], needs: dict, current_plan_ids: set | None = None, top: int = 3) -> list[dict]:
    """
    needs = {"DataGB": 2, "VoiceMinutes": 500, "SMS": 100,
             "Budget": 300 or None, "PlanType": "Prepaid" / "Postpaid" / None}
    """

    if not plans:
        return []

    current_plan_ids = current_plan_ids or set()

    data_need = max(0.0, float(needs.get("DataGB") or 0))
    voice_need = max(0.0, float(needs.get("VoiceMinutes") or 0))
    sms_need = max(0.0, float(needs.get("SMS") or 0))
    budget = needs.get("Budget")
    budget = float(budget) if budget not in (None, "", 0) else None
    wanted_type = needs.get("PlanType") or None

    cheapest = min(float(p["MonthlyPrice"]) for p in plans)
    most_expensive = max(float(p["MonthlyPrice"]) for p in plans)
    price_range = max(most_expensive - cheapest, 1.0)

    results = []

    for plan in plans:

        price = float(plan["MonthlyPrice"])
        data_cover = _coverage(float(plan["DataAllowanceGB"]), data_need)
        voice_cover = _coverage(float(plan["VoiceMinutes"]), voice_need)
        sms_cover = _coverage(float(plan["SMSCount"]), sms_need)

        score = (
            WEIGHTS["data"] * data_cover
            + WEIGHTS["voice"] * voice_cover
            + WEIGHTS["sms"] * sms_cover
        )

        reasons, warnings = [], []

        # --- needs ---
        for label, cover, offered, needed, unit in (
            ("data", data_cover, plan["DataAllowanceGB"], data_need, "GB"),
            ("voice", voice_cover, plan["VoiceMinutes"], voice_need, "minutes"),
            ("SMS", sms_cover, plan["SMSCount"], sms_need, "SMS"),
        ):
            if needed <= 0:
                continue
            if cover >= 1:
                reasons.append(f"Covers your {label}: {offered:g} {unit} (you need {needed:g})")
            else:
                warnings.append(f"Only {offered:g} {unit} of {label} — you need {needed:g}")

        # --- price ---
        if budget is not None:
            if price <= budget:
                # cheaper within budget = more points
                price_score = PRICE_POINTS * (0.6 + 0.4 * (1 - (price - cheapest) / price_range))
                reasons.append(f"Within your budget: ₹{price:,.0f}/month (budget ₹{budget:,.0f})")
            else:
                over = (price - budget) / budget
                price_score = max(0.0, PRICE_POINTS * (0.5 - over))
                warnings.append(f"₹{price - budget:,.0f} over your budget")
        else:
            price_score = PRICE_POINTS * (1 - (price - cheapest) / price_range)

        score += price_score

        # --- plan type ---
        if wanted_type and plan["PlanType"] != wanted_type:
            score -= 40
            warnings.append(f"This is a {plan['PlanType']} plan (you asked for {wanted_type})")

        all_needs_met = data_cover >= 1 and voice_cover >= 1 and sms_cover >= 1

        results.append({
            "PlanID": plan["PlanID"],
            "PlanName": plan["PlanName"],
            "PlanType": plan["PlanType"],
            "MonthlyPrice": price,
            "DataAllowanceGB": plan["DataAllowanceGB"],
            "VoiceMinutes": plan["VoiceMinutes"],
            "SMSCount": plan["SMSCount"],
            "Score": round(max(0.0, min(100.0, score))),
            "MeetsAllNeeds": all_needs_met,
            "IsCurrentPlan": plan["PlanID"] in current_plan_ids,
            "Reasons": reasons,
            "Warnings": warnings,
        })

    # Highest score first; on a tie, the cheaper plan first
    results.sort(key=lambda r: (-r["Score"], r["MonthlyPrice"]))

    best = results[:top]

    # Label the cheapest plan that meets every need as "Best value"
    fits = [r for r in results if r["MeetsAllNeeds"] and not any("over your budget" in w or "you asked for" in w for w in r["Warnings"])]
    if fits:
        best_value_id = min(fits, key=lambda r: r["MonthlyPrice"])["PlanID"]
        for r in best:
            r["BestValue"] = r["PlanID"] == best_value_id
    else:
        for r in best:
            r["BestValue"] = False

    return best
