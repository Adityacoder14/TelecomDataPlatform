"""
"ASK A QUESTION" ASSISTANT
==========================

How it answers safely:

1. The question is compared with example questions for each supported
   "intent" (e.g. "unpaid bills", "top customers") using TF-IDF text
   similarity. The closest intent wins.
2. That intent runs a FIXED, pre-written calculation on data that the
   API already loaded through its normal, parameterised queries.

The AI never writes SQL and nothing typed by the user is ever run
against the database. If no intent is close enough, the assistant says
so and suggests questions it can answer.

Admins get business analytics. Customers only get questions about their
OWN account - their data is already filtered to them before it gets here.
"""

import re
from collections import Counter, defaultdict
from datetime import date

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity


# Below this similarity the assistant says it did not understand
MIN_SIMILARITY = 0.25

# Requests to change data are refused - the assistant only reads
CHANGE_WORDS = re.compile(r"\b(delete|remove|drop|update|insert|change the|modify|truncate|alter|create|add)\b")

MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9, "oct": 10,
    "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}


# ============================================================
# SMALL HELPERS
# ============================================================

def money(value) -> str:
    return f"₹{float(value or 0):,.2f}"


def table(columns: list[str], rows: list[list]) -> dict:
    return {"columns": columns, "rows": rows}


def result(title: str, answer: str, data_table: dict | None = None) -> dict:
    return {"title": title, "answer": answer, "table": data_table}


def find_number(question: str, default: int, maximum: int = 50) -> int:
    match = re.search(r"\b(?:top|first|best|last)\s*(\d{1,3})\b", question) \
        or re.search(r"\b(\d{1,3})\s+(?:customers|plans|bills|people)\b", question)
    if match:
        return max(1, min(maximum, int(match.group(1))))
    return default


def find_year(question: str):
    match = re.search(r"\b(20\d\d)\b", question)
    return int(match.group(1)) if match else None


def find_month(question: str):
    for word in re.findall(r"[a-z]+", question):
        if word in MONTHS:
            return MONTHS[word]
    return None


def is_overdue(bill: dict, today: str) -> bool:
    return bill["Status"] == "Overdue" or (bill["Status"] == "Unpaid" and str(bill["DueDate"]) < today)


# ============================================================
# ADMIN ANSWERS
# ============================================================

def a_business_summary(q, data):
    s = data["summary"]()
    return result(
        "Business summary",
        f"{s['TotalCustomers']} customers with {s['ActiveSIMCards']} active SIM cards. "
        f"Recharge revenue is {money(s['TotalRechargeRevenue'])}; {money(s['TotalBilling'])} has been billed "
        f"(incl. GST) and {money(s['TotalPayments'])} collected. {s['UnpaidBills']} bill(s) are not fully paid, "
        f"with {money(s.get('OutstandingAmount'))} outstanding. {s['OpenSupportTickets']} support ticket(s) need attention.",
        table(["Measure", "Value"], [
            ["Customers", s["TotalCustomers"]],
            ["Active SIM cards", s["ActiveSIMCards"]],
            ["Recharge revenue", money(s["TotalRechargeRevenue"])],
            ["Total billed (incl. GST)", money(s["TotalBilling"])],
            ["Payments collected", money(s["TotalPayments"])],
            ["Outstanding on bills", money(s.get("OutstandingAmount"))],
            ["Unpaid bills", s["UnpaidBills"]],
            ["Open tickets", s["OpenSupportTickets"]],
        ])
    )


def a_revenue_by_month(q, data):
    year = find_year(q)
    month = find_month(q)

    recharge_by_month = defaultdict(float)
    payments_by_month = defaultdict(float)

    for r in data["recharges"]():
        recharge_by_month[str(r["RechargeDate"])[:7]] += float(r["Amount"])
    for p in data["payments"]():
        payments_by_month[str(p["PaymentDate"])[:7]] += float(p["Amount"])

    months = sorted(set(recharge_by_month) | set(payments_by_month))
    if year:
        months = [m for m in months if m.startswith(str(year))]
    if month:
        months = [m for m in months if int(m[5:7]) == month]

    if not months:
        return result("Revenue by month", "No recharges or payments found for that period.")

    rows = [
        [m, money(recharge_by_month[m]), money(payments_by_month[m]), money(recharge_by_month[m] + payments_by_month[m])]
        for m in months
    ]
    best = max(months, key=lambda m: recharge_by_month[m] + payments_by_month[m])
    total = sum(recharge_by_month[m] + payments_by_month[m] for m in months)

    return result(
        "Revenue by month",
        f"{money(total)} received over {len(months)} month(s) (recharges + bill payments). "
        f"The best month was {best} with {money(recharge_by_month[best] + payments_by_month[best])}.",
        table(["Month", "Recharges", "Bill payments", "Total"], rows)
    )


def a_top_customers(q, data):
    n = find_number(q, 5)
    billed, paid, names = defaultdict(float), defaultdict(float), {}

    for b in data["bills"]():
        cid = b["CustomerID"]
        billed[cid] += float(b["TotalAmount"])
        paid[cid] += float(b.get("PaidAmount") or 0)
        names[cid] = b.get("CustomerName") or f"#{cid}"

    for r in data["recharges"]():
        cid = r.get("CustomerID")
        if cid is None:
            continue
        paid[cid] += float(r["Amount"])
        names.setdefault(cid, r.get("CustomerName") or f"#{cid}")

    if not paid and not billed:
        return result("Top customers", "There are no bills or recharges yet.")

    ranked = sorted(names, key=lambda cid: paid[cid], reverse=True)[:n]
    rows = [[f"{names[c]} (#{c})", money(paid[c]), money(billed[c])] for c in ranked]

    return result(
        f"Top {len(rows)} customers",
        f"Ranked by total money received (recharges + bill payments). "
        f"{names[ranked[0]]} is the top customer with {money(paid[ranked[0]])}.",
        table(["Customer", "Total paid (recharges + bills)", "Total billed"], rows)
    )


def a_unpaid_bills(q, data):
    unpaid = [b for b in data["bills"]() if b["Status"] != "Paid" and float(b.get("Balance") or 0) > 0]
    unpaid.sort(key=lambda b: float(b["Balance"]), reverse=True)

    if not unpaid:
        return result("Unpaid bills", "Every bill is fully paid.")

    total = sum(float(b["Balance"]) for b in unpaid)
    rows = [[f"#{b['BillID']}", f"{b.get('CustomerName')} (#{b['CustomerID']})", b["DueDate"],
             money(b["Balance"]), b["Status"]] for b in unpaid]

    return result(
        "Unpaid bills",
        f"{len(unpaid)} bill(s) are not fully paid, with {money(total)} still due in total.",
        table(["Bill", "Customer", "Due date", "Balance", "Status"], rows)
    )


def a_overdue_bills(q, data):
    today = date.today().isoformat()
    overdue = [b for b in data["bills"]() if is_overdue(b, today) and float(b.get("Balance") or 0) > 0]
    overdue.sort(key=lambda b: str(b["DueDate"]))

    if not overdue:
        return result("Overdue bills", "No bills are past their due date.")

    total = sum(float(b["Balance"]) for b in overdue)
    not_marked = sum(1 for b in overdue if b["Status"] != "Overdue")
    note = (f" {not_marked} of them are still marked Unpaid — use 'Mark Overdue Bills' on the Bills page."
            if not_marked else "")

    rows = [[f"#{b['BillID']}", f"{b.get('CustomerName')} (#{b['CustomerID']})", b["DueDate"],
             money(b["Balance"]), b["Status"]] for b in overdue]

    return result(
        "Overdue bills",
        f"{len(overdue)} bill(s) are past their due date, with {money(total)} overdue.{note}",
        table(["Bill", "Customer", "Due date", "Balance", "Status"], rows)
    )


def a_tickets_summary(q, data):
    tickets = data["tickets"]()

    if not tickets:
        return result("Support tickets", "There are no support tickets.")

    by_status = Counter(t["Status"] for t in tickets)
    open_tickets = [t for t in tickets if t["Status"] in ("Open", "In Progress")]
    open_by_priority = Counter(t["Priority"] for t in open_tickets)

    rows = [[status, by_status.get(status, 0)] for status in ("Open", "In Progress", "Resolved", "Closed")]

    return result(
        "Support tickets",
        f"{len(tickets)} ticket(s) in total; {len(open_tickets)} still need attention "
        f"({open_by_priority.get('High', 0)} High, {open_by_priority.get('Medium', 0)} Medium, "
        f"{open_by_priority.get('Low', 0)} Low priority).",
        table(["Status", "Tickets"], rows)
    )


def a_ticket_categories(q, data):
    tickets = data["tickets"]()

    if not tickets:
        return result("What customers are contacting us about", "There are no support tickets.")

    counts = Counter(t.get("AICategory") or "Unclassified" for t in tickets)
    open_counts = Counter(t.get("AICategory") or "Unclassified" for t in tickets if t["Status"] in ("Open", "In Progress"))
    rows = [[category, count, open_counts.get(category, 0)] for category, count in counts.most_common()]
    top_category, top_count = counts.most_common(1)[0]

    return result(
        "What customers are contacting us about",
        f"The most common topic is {top_category} ({top_count} of {len(tickets)} tickets). "
        "Categories are predicted by the AI ticket classifier.",
        table(["Category (AI)", "All tickets", "Still open"], rows)
    )


def a_recharges_by_mode(q, data):
    recharges = data["recharges"]()
    payments = data["payments"]()

    modes = sorted({r["PaymentMode"] for r in recharges} | {p["PaymentMode"] for p in payments})
    if not modes:
        return result("Payment methods", "No recharges or payments yet.")

    rows = []
    for mode in modes:
        rc = [float(r["Amount"]) for r in recharges if r["PaymentMode"] == mode]
        pc = [float(p["Amount"]) for p in payments if p["PaymentMode"] == mode]
        rows.append([mode, len(rc), money(sum(rc)), len(pc), money(sum(pc))])

    rows.sort(key=lambda row: row[1] + row[3], reverse=True)

    return result(
        "Payment methods",
        f"{rows[0][0]} is used most often ({rows[0][1] + rows[0][3]} transactions).",
        table(["Mode", "Recharges", "Recharge amount", "Bill payments", "Payment amount"], rows)
    )


def a_plan_popularity(q, data):
    sims = data["sims"]()
    plans = data["plans"]()

    all_counts = Counter(s["PlanID"] for s in sims)
    active_counts = Counter(s["PlanID"] for s in sims if s["Status"] == "Active")

    rows = [
        [p["PlanName"], p["PlanType"], money(p["MonthlyPrice"]), all_counts.get(p["PlanID"], 0),
         active_counts.get(p["PlanID"], 0), money(active_counts.get(p["PlanID"], 0) * float(p["MonthlyPrice"]))]
        for p in plans
    ]
    rows.sort(key=lambda row: row[4], reverse=True)

    if not rows:
        return result("Plan popularity", "There are no plans.")

    return result(
        "Plan popularity",
        f"{rows[0][0]} is the most popular plan with {rows[0][4]} active SIM card(s). "
        "'Monthly value' = active SIMs × plan price.",
        table(["Plan", "Type", "Price", "All SIMs", "Active SIMs", "Monthly value"], rows)
    )


def a_customers_by_city(q, data):
    customers = data["customers"]()
    cities = Counter((c.get("City") or "Unknown") for c in customers)

    asked_city = next((city for city in cities if city.lower() in q), None)

    if asked_city:
        people = [c for c in customers if (c.get("City") or "") == asked_city]
        rows = [[f"#{c['CustomerID']}", f"{c['FirstName']} {c['LastName']}", c["Phone"], c["Email"]] for c in people]
        return result(
            f"Customers in {asked_city}",
            f"{len(people)} customer(s) in {asked_city}.",
            table(["ID", "Name", "Phone", "Email"], rows)
        )

    rows = [[city, count] for city, count in cities.most_common()]
    return result(
        "Customers by city",
        f"{len(customers)} customers in {len(cities)} cities. Most are in {rows[0][0]} ({rows[0][1]})." if rows
        else "There are no customers yet.",
        table(["City", "Customers"], rows)
    )


def a_sim_status(q, data):
    sims = data["sims"]()
    counts = Counter(s["Status"] for s in sims)
    rows = [[status, counts.get(status, 0)] for status in ("Active", "Suspended", "Inactive")]

    not_active = [s for s in sims if s["Status"] != "Active"]
    detail = None
    if not_active and any(word in q for word in ("suspend", "inactive", "blocked", "not active")):
        detail = table(["SIM", "Customer", "Plan", "Status"],
                       [[s["SIMNumber"], f"{s.get('CustomerName')} (#{s['CustomerID']})", s.get("PlanName"), s["Status"]]
                        for s in not_active])

    return result(
        "SIM card status",
        f"{len(sims)} SIM cards: {counts.get('Active', 0)} active, {counts.get('Suspended', 0)} suspended, "
        f"{counts.get('Inactive', 0)} inactive.",
        detail or table(["Status", "SIM cards"], rows)
    )


def a_customer_lookup(q, data):
    customers = data["customers"]()
    words = set(re.findall(r"[a-z]+", q))

    def score(c):
        first, last = (c.get("FirstName") or "").lower(), (c.get("LastName") or "").lower()
        return (first in words) + (last in words) + (2 if f"{first} {last}" in q else 0)

    match_id = re.search(r"#\s*(\d+)|customer\s+(\d+)", q)
    if match_id:
        wanted = int(match_id.group(1) or match_id.group(2))
        matches = [c for c in customers if c["CustomerID"] == wanted]
    else:
        best = max((score(c) for c in customers), default=0)
        matches = [c for c in customers if best > 0 and score(c) == best]

    if not matches:
        return result("Customer lookup", "Which customer? Try a name or ID, e.g. \"show customer Neha\" or \"customer #3\".")

    if len(matches) > 1:
        rows = [[f"#{c['CustomerID']}", f"{c['FirstName']} {c['LastName']}", c["City"], c["Phone"]] for c in matches]
        return result("Customer lookup", f"{len(matches)} customers match. Ask again with the ID, e.g. \"customer #{matches[0]['CustomerID']}\".",
                      table(["ID", "Name", "City", "Phone"], rows))

    c = matches[0]
    cid = c["CustomerID"]
    sims = [s for s in data["sims"]() if s["CustomerID"] == cid]
    bills = [b for b in data["bills"]() if b["CustomerID"] == cid]
    tickets = [t for t in data["tickets"]() if t["CustomerID"] == cid]
    due = sum(float(b.get("Balance") or 0) for b in bills if b["Status"] != "Paid")
    open_t = sum(1 for t in tickets if t["Status"] in ("Open", "In Progress"))

    return result(
        f"{c['FirstName']} {c['LastName']} (#{cid})",
        f"{c['City']} · {c['Phone']} · {c['Email']} · customer since {c['RegistrationDate']}. "
        f"{len(sims)} SIM card(s), {money(due)} due, {open_t} open ticket(s).",
        table(["SIM", "Plan", "Status"], [[s["SIMNumber"], s.get("PlanName"), s["Status"]] for s in sims]) if sims else None
    )


def a_churn_risk(q, data):
    report = data["churn"]()
    scored = report["customers"]
    n = find_number(q, 10)

    if not scored:
        return result("Churn risk", "No customers with SIM cards to score yet.")

    at_risk = [c for c in scored if c["Level"] != "Low"][:n]
    s = report["summary"]
    note = "" if report["usageDataAvailable"] else \
        " (No usage records yet, so usage signals are not counted — add usage on the Data Usage page.)"

    rows = [[f"{c['CustomerName']} (#{c['CustomerID']})", c["Score"], c["Level"],
             c["Reasons"][0]["text"] if c["Reasons"] else "—"] for c in (at_risk or scored[:n])]

    return result(
        "Churn risk",
        f"{s['High']} customer(s) at high risk, {s['Medium']} medium, {s['Low']} low. "
        f"This is a rule-based score, not a trained model — open the Churn Risk page for every reason "
        f"and the suggested actions.{note}",
        table(["Customer", "Score", "Level", "Main reason"], rows)
    )


def a_data_usage(q, data):
    summary = data["usage"]()
    t = summary["totals"]
    sims = [x for x in summary["sims"] if x["HasData"]]

    if not sims:
        return result("Data usage", "There are no usage records yet. Add some on the Data Usage page "
                                    "(or generate sample data there).")

    n = find_number(q, 5)

    if any(word in q for word in ("drop", "fell", "fall", "decline", "less", "reduced", "down")):
        falling = sorted((x for x in sims if x["DataChangePct"] is not None and x["DataChangePct"] < 0),
                         key=lambda x: x["DataChangePct"])[:n]
        return result(
            "Biggest drops in data use",
            f"{len(falling)} SIM(s) used less data in the last 30 days than in the 30 days before." if falling
            else "No SIM card used less data than in the previous 30 days.",
            table(["SIM", "Customer", "Before", "Last 30 days", "Change"],
                  [[x["SIMNumber"], f"{x['CustomerName']} (#{x['CustomerID']})", f"{x['PrevDataGB']} GB",
                    f"{x['DataUsedGB']} GB", f"{x['DataChangePct']}%"] for x in falling]) if falling else None
        )

    top = sorted(sims, key=lambda x: -x["DataUsedGB"])[:n]
    return result(
        "Data usage (last 30 days)",
        f"{t['DataUsedGB']} GB of data, {t['VoiceMinutes']:,} call minutes and {t['SMS']:,} SMS "
        f"across {t['SIMsWithUsage']} SIM card(s). Top users:",
        table(["SIM", "Customer", "Plan", "Data used", "Of plan"],
              [[x["SIMNumber"], f"{x['CustomerName']} (#{x['CustomerID']})", x["PlanName"], f"{x['DataUsedGB']} GB",
                f"{x['DataPct']}%" if x["DataPct"] is not None else "—"] for x in top])
    )


# ============================================================
# CUSTOMER ANSWERS (data is already only this customer's)
# ============================================================

def c_my_balance(q, data):
    unpaid = [b for b in data["bills"]() if b["Status"] != "Paid" and float(b.get("Balance") or 0) > 0]

    if not unpaid:
        return result("Amount due", "You have nothing to pay — all your bills are fully paid. 🎉")

    total = sum(float(b["Balance"]) for b in unpaid)
    rows = [[f"#{b['BillID']}", b["DueDate"], money(b["Balance"]), b["Status"]] for b in unpaid]

    return result(
        "Amount due",
        f"You owe {money(total)} across {len(unpaid)} bill(s). You can pay from My Bills or My Account.",
        table(["Bill", "Due date", "Balance", "Status"], rows)
    )


def c_next_due(q, data):
    unpaid = [b for b in data["bills"]() if b["Status"] != "Paid" and float(b.get("Balance") or 0) > 0]

    if not unpaid:
        return result("Next due date", "You have no unpaid bills, so nothing is due.")

    soonest = min(unpaid, key=lambda b: str(b["DueDate"]))
    today = date.today().isoformat()
    late = " This date has already passed — please pay as soon as possible." if str(soonest["DueDate"]) < today else ""

    return result(
        "Next due date",
        f"Bill #{soonest['BillID']} for {money(soonest['Balance'])} is due on {soonest['DueDate']}.{late}"
    )


def c_my_plan(q, data):
    sims = data["sims"]()
    plans = {p["PlanID"]: p for p in data["plans"]()}

    if not sims:
        return result("My plan", "You have no SIM cards on your account yet.")

    rows = []
    for s in sims:
        p = plans.get(s["PlanID"], {})
        rows.append([s["SIMNumber"], s["Status"], p.get("PlanName", f"#{s['PlanID']}"),
                     money(p.get("MonthlyPrice")), f"{p.get('DataAllowanceGB', '?')} GB",
                     p.get("VoiceMinutes", "?"), p.get("SMSCount", "?")])

    active = [s for s in sims if s["Status"] == "Active"]
    return result(
        "My plan",
        f"You have {len(sims)} SIM card(s), {len(active)} active. Your plan details are below.",
        table(["SIM", "Status", "Plan", "Price", "Data", "Minutes", "SMS"], rows)
    )


def c_last_recharge(q, data):
    recharges = data["recharges"]()

    if not recharges:
        return result("My recharges", "You have not recharged yet. Use the Recharge button on My SIM Cards.")

    last = recharges[0]
    total = sum(float(r["Amount"]) for r in recharges)
    rows = [[r["RechargeDate"], r.get("SIMNumber"), money(r["Amount"]), r["PaymentMode"]] for r in recharges[:5]]

    return result(
        "My recharges",
        f"Your last recharge was {money(last['Amount'])} on {last['RechargeDate']} via {last['PaymentMode']}. "
        f"In total you have recharged {money(total)} ({len(recharges)} recharge(s)).",
        table(["Date", "SIM", "Amount", "Paid by"], rows)
    )


def c_my_tickets(q, data):
    tickets = data["tickets"]()

    if not tickets:
        return result("My tickets", "You have not raised any support tickets.")

    open_t = [t for t in tickets if t["Status"] in ("Open", "In Progress")]
    rows = [[f"#{t['TicketID']}", t["Subject"], t["TicketDate"], t["Status"]] for t in tickets]

    return result(
        "My tickets",
        f"{len(open_t)} of your {len(tickets)} ticket(s) are still being worked on." if open_t
        else "All your tickets have been resolved.",
        table(["Ticket", "Subject", "Date", "Status"], rows)
    )


def c_my_payments(q, data):
    payments = data["payments"]()

    if not payments:
        return result("My payments", "No bill payments yet.")

    total = sum(float(p["Amount"]) for p in payments)
    rows = [[p["PaymentDate"], f"#{p['BillID']}", money(p["Amount"]), p["PaymentMode"]] for p in payments]

    return result(
        "My payments",
        f"You have paid {money(total)} in {len(payments)} bill payment(s).",
        table(["Date", "Bill", "Amount", "Paid by"], rows)
    )


def c_my_usage(q, data):
    sims = [x for x in data["usage"]()["sims"] if x["HasData"]]

    if not sims:
        return result("My usage", "There is no usage recorded for your SIM cards yet.")

    rows = []
    for x in sims:
        left = max(float(x["DataAllowanceGB"] or 0) - x["DataUsedGB"], 0)
        rows.append([x["SIMNumber"], x["PlanName"], f"{x['DataUsedGB']} of {x['DataAllowanceGB']} GB",
                     f"{left:.2f} GB", f"{x['VoiceUsed']} of {x['VoiceAllowance']}", f"{x['SMSUsed']} of {x['SMSAllowance']}"])

    total = sum(x["DataUsedGB"] for x in sims)
    return result(
        "My usage (last 30 days)",
        f"You used {total:.2f} GB of data in the last 30 days. Details per SIM card:",
        table(["SIM", "Plan", "Data", "Data left", "Minutes", "SMS"], rows)
    )


def c_plan_advice(q, data):
    return result(
        "Choosing a better plan",
        "Use the Plan Recommender on this page: enter how much data, calls and SMS you need and your budget, "
        "and it will rank our plans for you with the reasons."
    )


# ============================================================
# INTENTS (example questions -> answer function)
# ============================================================

ADMIN_INTENTS = {
    "business_summary": (a_business_summary, [
        "give me a business summary", "how is the business doing", "overview", "total revenue",
        "how much money have we made", "key numbers", "summary of everything", "total collected",
    ]),
    "revenue_by_month": (a_revenue_by_month, [
        "revenue by month", "monthly revenue", "revenue trend", "collections per month",
        "how much did we earn in september", "recharge revenue in 2026", "income each month", "monthly sales",
    ]),
    "top_customers": (a_top_customers, [
        "top customers", "top 5 customers", "best customers", "highest paying customers",
        "who pays the most", "most valuable customers", "biggest customers by revenue",
    ]),
    "unpaid_bills": (a_unpaid_bills, [
        "unpaid bills", "who has not paid", "pending payments", "outstanding dues", "customers with balance due",
        "bills not paid", "how much money is pending", "due amount", "who owes us money", "money owed by customers",
    ]),
    "overdue_bills": (a_overdue_bills, [
        "overdue bills", "bills past due date", "late payments", "who is late paying", "bills after due date",
        "defaulters",
    ]),
    "tickets_summary": (a_tickets_summary, [
        "ticket summary", "how many open tickets", "support tickets by status", "complaints status",
        "high priority tickets", "pending complaints", "how many tickets are resolved",
    ]),
    "ticket_categories": (a_ticket_categories, [
        "what are customers complaining about", "ticket categories", "most common issues", "complaints by type",
        "common problems", "what kind of tickets do we get", "issue types", "what do people complain about most",
        "main complaint reasons",
    ]),
    "recharges_by_mode": (a_recharges_by_mode, [
        "recharges by payment mode", "how do customers pay", "upi vs card", "payment methods",
        "most used payment mode", "cash or netbanking",
    ]),
    "plan_popularity": (a_plan_popularity, [
        "most popular plan", "plans by subscribers", "which plan has most users", "plan usage",
        "how many sims per plan", "best selling plan",
    ]),
    "customers_by_city": (a_customers_by_city, [
        "customers by city", "how many customers in pune", "customers from mumbai", "where are our customers",
        "list customers in delhi", "city wise customers",
    ]),
    "sim_status": (a_sim_status, [
        "sim status summary", "how many active sims", "suspended sims", "inactive sim cards",
        "sim cards by status", "blocked sims",
    ]),
    "churn_risk": (a_churn_risk, [
        "which customers might leave", "churn risk", "customers at risk of churn", "who is likely to leave",
        "customers likely to switch network", "retention risk", "churn prediction", "customers we may lose",
    ]),
    "data_usage": (a_data_usage, [
        "data usage", "how much data was used", "top data users", "who uses the most data",
        "usage in the last 30 days", "data consumption", "whose usage dropped", "internet usage",
    ]),
    "customer_lookup": (a_customer_lookup, [
        "show customer neha", "details of aditya", "find customer rahul", "customer profile",
        "about customer neha", "look up customer", "customer 3 details", "customer details",
    ]),
}

CUSTOMER_INTENTS = {
    "my_balance": (c_my_balance, [
        "how much do i owe", "what is my balance", "amount due", "do i have unpaid bills", "my dues",
        "how much do i have to pay", "pending bill amount",
    ]),
    "next_due": (c_next_due, [
        "when is my bill due", "due date", "next payment date", "last date to pay my bill", "when should i pay",
    ]),
    "my_plan": (c_my_plan, [
        "what is my plan", "my plan details", "how much data do i get", "my sim cards", "my numbers",
        "what is my current plan", "how many minutes do i have",
    ]),
    "last_recharge": (c_last_recharge, [
        "when did i last recharge", "my last recharge", "recharge history", "how much did i recharge",
        "my recharges",
    ]),
    "my_tickets": (c_my_tickets, [
        "status of my complaint", "my tickets", "is my issue resolved", "my support requests",
        "what happened to my complaint",
    ]),
    "my_payments": (c_my_payments, [
        "how much have i paid", "my payments", "payment history", "bills i paid",
    ]),
    "my_usage": (c_my_usage, [
        "how much data have i used", "my data usage", "my usage", "how much data is left",
        "remaining data", "minutes used", "how much internet did i use",
    ]),
    "plan_advice": (c_plan_advice, [
        "suggest a better plan", "which plan should i take", "recommend a plan", "cheaper plan",
        "better plan for me", "change my plan",
    ]),
}

HELP_EXAMPLES = ["help", "what can you do", "what can i ask", "hi", "hello"]

ADMIN_SUGGESTIONS = [
    "Give me a business summary", "Revenue by month", "Top 5 customers", "Unpaid bills",
    "Overdue bills", "What are customers complaining about?", "Most popular plan",
    "Customers by city", "Show customer Neha", "Which customers might leave?", "Top data users",
]

CUSTOMER_SUGGESTIONS = [
    "How much do I owe?", "When is my bill due?", "What is my plan?",
    "When did I last recharge?", "How much data have I used?", "Status of my complaint", "Suggest a better plan",
]


# ============================================================
# MATCHING
# ============================================================

class _Matcher:
    """
    Finds the intent whose example questions are most similar to the question.

    Two similarities are combined:
    - letter pieces (copes with typos like "unpayed bills")
    - whole meaningful words ("bills", "plan"; common words like "the" are ignored)
    A question must share at least one meaningful word with an intent's
    examples, so unrelated questions ("what is the weather") are not matched.
    """

    def __init__(self, intents: dict):

        self.labels, examples = [], []

        for name, (_, phrases) in intents.items():
            for phrase in phrases:
                self.labels.append(name)
                examples.append(phrase)

        for phrase in HELP_EXAMPLES:
            self.labels.append("help")
            examples.append(phrase)

        self.char_vectorizer = TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 4), sublinear_tf=True)
        self.char_vectors = self.char_vectorizer.fit_transform(examples)

        self.word_vectorizer = TfidfVectorizer(
            analyzer="word", stop_words="english", token_pattern=r"(?u)\b[a-z]{2,}\b"
        )
        self.word_vectors = self.word_vectorizer.fit_transform(examples)

    def match(self, question: str) -> tuple[str, float]:

        char_sim = cosine_similarity(self.char_vectorizer.transform([question]), self.char_vectors)[0]
        word_sim = cosine_similarity(self.word_vectorizer.transform([question]), self.word_vectors)[0]

        combined = 0.6 * char_sim + 0.4 * word_sim
        best = int(combined.argmax())
        label = self.labels[best]

        if label != "help":
            # At least one meaningful word in common with this intent's examples
            shares_a_word = any(word_sim[i] > 0 for i, name in enumerate(self.labels) if name == label)
            if not shares_a_word:
                return "unknown", float(combined[best])

        return label, float(combined[best])


_matchers: dict[str, _Matcher] = {}


def _matcher(role: str) -> _Matcher:

    if role not in _matchers:
        _matchers[role] = _Matcher(ADMIN_INTENTS if role == "Admin" else CUSTOMER_INTENTS)

    return _matchers[role]


def answer(question: str, role: str, data: dict) -> dict:
    """
    question : what the user typed
    role     : "Admin" or "Customer"
    data     : functions that return lists of records, e.g. data["bills"]()
    """

    question = " ".join((question or "").lower().split())[:300]
    suggestions = ADMIN_SUGGESTIONS if role == "Admin" else CUSTOMER_SUGGESTIONS
    intents = ADMIN_INTENTS if role == "Admin" else CUSTOMER_INTENTS

    if not question:
        return {"intent": "help", "confidence": 1.0, **result(
            "Ask me something", "Type a question, or click one of the examples."), "suggestions": suggestions}

    if CHANGE_WORDS.search(question):
        return {"intent": "read_only", "confidence": 1.0, **result(
            "I can only read data",
            "I answer questions but never change, add or delete anything. "
            "Use the pages on the left to make changes."), "suggestions": suggestions}

    intent, similarity = _matcher(role).match(question)

    if intent in ("help", "unknown") or similarity < MIN_SIMILARITY:
        return {
            "intent": "help" if intent == "help" else "unknown",
            "confidence": round(similarity, 2),
            **result(
                "Here's what I can answer" if intent == "help" else "Sorry, I didn't understand that",
                ("I answer questions about your account." if role == "Customer"
                 else "I answer questions about customers, revenue, bills, plans, SIM cards, tickets, data usage and churn risk.")
                + " Try one of these:"
            ),
            "suggestions": suggestions,
        }

    handler = intents[intent][0]

    return {
        "intent": intent,
        "confidence": round(similarity, 2),
        **handler(question, data),
        "suggestions": [],
    }
