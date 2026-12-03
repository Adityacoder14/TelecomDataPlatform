"""
CHURN-RISK SCORE (rule-based, transparent)
==========================================

"Churn" = a customer leaving. This file gives every customer a risk
score from 0 to 100 using clear rules. Every point comes with a reason,
and every reason comes with a suggested action for the support team.

This is NOT a trained machine-learning model. The database has no record
of which customers actually left, so a model could not be trained or its
accuracy measured honestly. The rules below are the warning signs telecom
companies commonly watch. Once real "customer left" records exist, they
can be used to check these rules or to train a model.

Points (added up, capped at 100):

    Signal                                                       Points
    -----------------------------------------------------------  ------
    No active SIM left (all suspended / inactive)                    25
    Some SIM cards suspended or inactive                             10
    Data use fell 60% or more (last 30 days vs the 30 before)        25
    Data use fell 30-60%                                             12
    Active SIM silent: no usage in the last 14 days                  15
    Uses less than 20% of the plan's data (may feel overpriced)       8
    Overdue bill                                                     20
    Open High-priority support ticket                                15
    3 or more support tickets in the last 90 days                    10
    Prepaid SIM not recharged for 35+ days                           10

    Level: 60+ = High, 30-59 = Medium, below 30 = Low

The usage signals only count when usage records exist (see the
DataUsage table). Customers without SIM cards are not scored.
"""

from datetime import date, timedelta

# Points for each signal (also shown on the Churn Risk page)
POINTS = {
    "no_active_sim": 25,
    "some_suspended": 10,
    "big_usage_drop": 25,
    "usage_drop": 12,
    "silent_sim": 15,
    "low_utilisation": 8,
    "overdue_bill": 20,
    "high_ticket": 15,
    "many_tickets": 10,
    "no_recharge": 10,
}

HIGH_LEVEL = 60
MEDIUM_LEVEL = 30

BIG_DROP = 0.60          # usage fell by 60% or more
DROP = 0.30              # usage fell by 30% or more
SILENT_DAYS = 14         # active SIM with no usage for this many days
LOW_UTILISATION = 0.20   # uses less than 20% of the plan's data
TICKET_WINDOW_DAYS = 90
MANY_TICKETS = 3
RECHARGE_GRACE_DAYS = 35 # 30-day plan + 5 days grace

RULES = [
    {"signal": "No active SIM left", "points": POINTS["no_active_sim"]},
    {"signal": "Some SIM cards suspended or inactive", "points": POINTS["some_suspended"]},
    {"signal": "Data use fell 60%+ (last 30 days vs the 30 before)", "points": POINTS["big_usage_drop"]},
    {"signal": "Data use fell 30–60%", "points": POINTS["usage_drop"]},
    {"signal": f"Active SIM with no usage for {SILENT_DAYS}+ days", "points": POINTS["silent_sim"]},
    {"signal": "Uses under 20% of the plan's data", "points": POINTS["low_utilisation"]},
    {"signal": "Overdue bill", "points": POINTS["overdue_bill"]},
    {"signal": "Open High-priority ticket", "points": POINTS["high_ticket"]},
    {"signal": f"{MANY_TICKETS}+ tickets in the last {TICKET_WINDOW_DAYS} days", "points": POINTS["many_tickets"]},
    {"signal": f"Prepaid SIM not recharged for {RECHARGE_GRACE_DAYS}+ days", "points": POINTS["no_recharge"]},
]


def _day(value) -> date | None:
    """'2026-10-20' or '2026-10-20 10:30:00' or a date -> date (None if empty/invalid)."""
    if value is None:
        return None
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def level_for(score: int) -> str:
    if score >= HIGH_LEVEL:
        return "High"
    if score >= MEDIUM_LEVEL:
        return "Medium"
    return "Low"


def money(value) -> str:
    return f"₹{float(value or 0):,.2f}"


def cheaper_plan(current: dict, plans: list, used_gb: float, used_minutes: float):
    """
    The cheapest plan of the same type that costs less than the current plan
    and still covers what the customer actually used (+20% headroom).
    """
    options = [
        p for p in plans
        if p["PlanID"] != current["PlanID"]
        and p["PlanType"] == current["PlanType"]
        and float(p["MonthlyPrice"]) < float(current["MonthlyPrice"])
        and float(p["DataAllowanceGB"]) >= used_gb * 1.2
        and float(p["VoiceMinutes"] or 0) >= used_minutes * 1.2
    ]
    return min(options, key=lambda p: float(p["MonthlyPrice"]), default=None)


def score_customer(customer: dict, sims: list, plans_by_id: dict, all_plans: list,
                   bills: list, tickets: list, recharges: list, usage: dict, as_of: date) -> dict:
    """
    Scores one customer. All lists must already be only this customer's records.
    usage: SIMID -> {"curMB", "curMinutes", "prevMB", "lastDate", "hasData"}
    """

    reasons, actions = [], []

    def add(key: str, reason: str, action: str, points: int | None = None):
        reasons.append({"signal": key, "text": reason, "points": points if points is not None else POINTS[key]})
        if action and action not in actions:
            actions.append(action)

    active = [s for s in sims if s["Status"] == "Active"]
    not_active = [s for s in sims if s["Status"] != "Active"]

    # ---------- 1. SIM status ----------
    if not active:
        add("no_active_sim",
            f"No active SIM card (its only SIM is {sims[0]['Status'].lower()})" if len(sims) == 1
            else f"No active SIM card (all {len(sims)} are suspended or inactive)",
            "Call the customer with a reactivation offer")
    elif not_active:
        numbers = ", ".join(s["SIMNumber"] for s in not_active)
        add("some_suspended",
            f"{len(not_active)} of {len(sims)} SIM cards not active ({numbers})",
            "Find out why the SIM was suspended and help reactivate it")

    # ---------- 2. Usage (only when usage records exist) ----------
    with_data = [s for s in sims if usage.get(s["SIMID"], {}).get("hasData")]
    cur_mb = sum(usage[s["SIMID"]]["curMB"] for s in with_data)
    prev_mb = sum(usage[s["SIMID"]]["prevMB"] for s in with_data)

    change = None
    if prev_mb > 0:
        change = (cur_mb - prev_mb) / prev_mb
        if change <= -BIG_DROP:
            add("big_usage_drop",
                f"Data use fell {abs(change):.0%}: {prev_mb / 1024:.1f} GB → {cur_mb / 1024:.1f} GB (30 days before → last 30 days)",
                f"Check network quality in {customer.get('City') or 'their area'} and ask about their experience")
        elif change <= -DROP:
            add("usage_drop",
                f"Data use fell {abs(change):.0%}: {prev_mb / 1024:.1f} GB → {cur_mb / 1024:.1f} GB (30 days before → last 30 days)",
                f"Check network quality in {customer.get('City') or 'their area'} and ask about their experience")

    silent = []
    for s in active:
        u = usage.get(s["SIMID"])
        if not u or not u.get("hasData"):
            continue
        last = _day(u.get("lastDate"))
        if last is None or (as_of - last).days >= SILENT_DAYS:
            silent.append((s, last))

    if silent:
        s, last = silent[0]
        since = f"since {last.isoformat()}" if last else f"in the last {SILENT_DAYS} days"
        extra = f" (+{len(silent) - 1} more)" if len(silent) > 1 else ""
        add("silent_sim",
            f"Active SIM {s['SIMNumber']} has no usage {since}{extra}",
            "Contact the customer — they may be using another network")

    # Low use of the plan -> the customer may feel they are overpaying
    for s in active:
        u = usage.get(s["SIMID"])
        plan = plans_by_id.get(s["PlanID"])
        if not u or not u.get("hasData") or not plan or float(plan["DataAllowanceGB"]) <= 0:
            continue

        used_gb = u["curMB"] / 1024
        share = used_gb / float(plan["DataAllowanceGB"])

        if share < LOW_UTILISATION:
            better = cheaper_plan(plan, all_plans, used_gb, u["curMinutes"])
            action = (f"Offer {better['PlanName']} ({money(better['MonthlyPrice'])}/month) — it still covers their usage"
                      if better else "Offer a smaller plan or extra benefits so the plan feels worth the price")
            add("low_utilisation",
                f"SIM {s['SIMNumber']} used {used_gb:.1f} of {float(plan['DataAllowanceGB']):g} GB ({share:.0%}) "
                f"on {plan['PlanName']} ({money(plan['MonthlyPrice'])})",
                action)
            break   # count once per customer

    # ---------- 3. Bills ----------
    overdue = [
        b for b in bills
        if float(b.get("Balance") or 0) > 0 and (
            b["Status"] == "Overdue" or (b["Status"] == "Unpaid" and (_day(b["DueDate"]) or as_of) < as_of)
        )
    ]
    if overdue:
        owed = sum(float(b["Balance"]) for b in overdue)
        add("overdue_bill",
            f"{len(overdue)} overdue bill(s), {money(owed)} unpaid",
            "Send a payment reminder and offer a part-payment")

    # ---------- 4. Support tickets ----------
    open_high = [t for t in tickets if t["Status"] in ("Open", "In Progress") and t["Priority"] == "High"]
    if open_high:
        t = open_high[0]
        add("high_ticket",
            f"Open High-priority ticket #{t['TicketID']}: {t['Subject']}",
            f"Escalate ticket #{t['TicketID']} and resolve it quickly")

    since = as_of - timedelta(days=TICKET_WINDOW_DAYS)
    recent = [t for t in tickets if (_day(t["TicketDate"]) or date.min) >= since]
    if len(recent) >= MANY_TICKETS:
        add("many_tickets",
            f"{len(recent)} support tickets in the last {TICKET_WINDOW_DAYS} days",
            "Review the ticket history for a repeating problem")

    # ---------- 5. Prepaid recharges ----------
    for s in active:
        plan = plans_by_id.get(s["PlanID"])
        if not plan or plan["PlanType"] != "Prepaid":
            continue

        dates = [_day(r["RechargeDate"]) for r in recharges if r["SIMID"] == s["SIMID"]]
        dates = [d for d in dates if d]
        last = max(dates, default=None)
        start = last or _day(s.get("ActivationDate")) or as_of
        days = (as_of - start).days

        if days >= RECHARGE_GRACE_DAYS:
            when = f"last recharge {last.isoformat()}" if last else "never recharged"
            add("no_recharge",
                f"Prepaid SIM {s['SIMNumber']}: {when} ({days} days ago)" if last
                else f"Prepaid SIM {s['SIMNumber']}: {when} since activation ({days} days)",
                "Send a recharge reminder with the plan's benefits")
            break

    score = min(100, sum(r["points"] for r in reasons))

    return {
        "CustomerID": customer["CustomerID"],
        "CustomerName": f"{customer.get('FirstName') or ''} {customer.get('LastName') or ''}".strip(),
        "City": customer.get("City"),
        "Phone": customer.get("Phone"),
        "Score": score,
        "Level": level_for(score),
        "SIMs": len(sims),
        "ActiveSIMs": len(active),
        "DataLast30GB": round(cur_mb / 1024, 2) if with_data else None,
        "DataChangePct": round(change * 100) if change is not None else None,
        "Reasons": sorted(reasons, key=lambda r: -r["points"]),
        "Actions": actions or ["No action needed — keep up the good service"],
    }


def score_all(customers: list, sims: list, plans: list, bills: list,
              tickets: list, recharges: list, usage: dict, as_of: date | None = None) -> dict:
    """Scores every customer who has at least one SIM card. Highest risk first."""

    as_of = as_of or date.today()
    plans_by_id = {p["PlanID"]: p for p in plans}

    def of(records, cid):
        return [r for r in records if r.get("CustomerID") == cid]

    scored, without_sims = [], 0

    for c in customers:
        cid = c["CustomerID"]
        own_sims = of(sims, cid)

        if not own_sims:
            without_sims += 1
            continue

        scored.append(score_customer(
            c, own_sims, plans_by_id, plans, of(bills, cid), of(tickets, cid), of(recharges, cid), usage, as_of
        ))

    scored.sort(key=lambda r: (-r["Score"], r["CustomerID"]))

    return {
        "asOf": as_of.isoformat(),
        "method": "Rule-based score (not a trained model): each warning sign adds points, capped at 100.",
        "usageDataAvailable": any(u.get("hasData") for u in usage.values()),
        "summary": {
            "High": sum(1 for r in scored if r["Level"] == "High"),
            "Medium": sum(1 for r in scored if r["Level"] == "Medium"),
            "Low": sum(1 for r in scored if r["Level"] == "Low"),
            "NotScored": without_sims,
        },
        "rules": RULES,
        "levels": {"High": HIGH_LEVEL, "Medium": MEDIUM_LEVEL},
        "customers": scored,
    }
