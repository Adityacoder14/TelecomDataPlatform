"""
DEMO SOURCE DATABASE (synthetic)
================================

A SQLite database with exactly the same tables and columns as the app's SQL Server
database (Customers, Plans, SIMCards, Recharges, Bills, Payments, SupportTickets),
filled with thousands of SYNTHETIC customers.

It lets anyone run the whole pipeline (a recruiter cloning the repo, GitHub Actions)
without access to the real SQL Server. The real database is never written to:
simulation only ever runs against this SQLite file.

simulate_day() moves the business forward one day, like a real operator:
new customers, plan changes, prepaid recharges, monthly postpaid bills, payments
(some late, some partial), overdue bills, suspensions, support tickets and their
progress, and churn. Churn is more likely for customers on a poor-quality cell,
with overdue bills or open complaints - so the warehouse has realistic patterns
to discover. These relationships are synthetic and stated as such in the README.

A hidden table, _sim_behaviour, holds simulation-only facts (how heavily a SIM is
used, its home cell, when it will churn). It is NOT part of the app's schema and
the pipeline never extracts it.
"""

import random
import sqlite3
from datetime import date, timedelta

from pipeline import config, simulation

SCHEMA = """
CREATE TABLE Customers(
    CustomerID INTEGER PRIMARY KEY, FirstName TEXT NOT NULL, LastName TEXT NOT NULL,
    Phone TEXT NOT NULL UNIQUE, Email TEXT NOT NULL UNIQUE, City TEXT NOT NULL, RegistrationDate TEXT NOT NULL);
CREATE TABLE Plans(
    PlanID INTEGER PRIMARY KEY, PlanName TEXT NOT NULL, PlanType TEXT NOT NULL CHECK (PlanType IN ('Prepaid','Postpaid')),
    MonthlyPrice REAL NOT NULL, DataAllowanceGB REAL NOT NULL, VoiceMinutes INTEGER NOT NULL, SMSCount INTEGER NOT NULL);
CREATE TABLE SIMCards(
    SIMID INTEGER PRIMARY KEY, SIMNumber TEXT NOT NULL UNIQUE, CustomerID INTEGER NOT NULL REFERENCES Customers,
    PlanID INTEGER NOT NULL REFERENCES Plans, ActivationDate TEXT NOT NULL,
    Status TEXT NOT NULL CHECK (Status IN ('Active','Suspended','Inactive')));
CREATE TABLE Recharges(
    RechargeID INTEGER PRIMARY KEY, SIMID INTEGER NOT NULL REFERENCES SIMCards, RechargeDate TEXT NOT NULL,
    Amount REAL NOT NULL, PaymentMode TEXT NOT NULL);
CREATE TABLE Bills(
    BillID INTEGER PRIMARY KEY, CustomerID INTEGER NOT NULL REFERENCES Customers, SIMID INTEGER NOT NULL REFERENCES SIMCards,
    BillDate TEXT NOT NULL, DueDate TEXT NOT NULL, BaseAmount REAL NOT NULL,
    GSTAmount REAL GENERATED ALWAYS AS (ROUND(BaseAmount * 0.18, 2)),
    TotalAmount REAL GENERATED ALWAYS AS (ROUND(BaseAmount * 1.18, 2)),
    Status TEXT NOT NULL CHECK (Status IN ('Paid','Unpaid','Overdue')));
CREATE TABLE Payments(
    PaymentID INTEGER PRIMARY KEY, BillID INTEGER NOT NULL REFERENCES Bills, PaymentDate TEXT NOT NULL,
    Amount REAL NOT NULL, PaymentMode TEXT NOT NULL);
CREATE TABLE SupportTickets(
    TicketID INTEGER PRIMARY KEY, CustomerID INTEGER NOT NULL REFERENCES Customers, Subject TEXT NOT NULL,
    Description TEXT, TicketDate TEXT NOT NULL, Status TEXT NOT NULL, Priority TEXT NOT NULL);

-- Simulation only (not part of the app, never extracted)
CREATE TABLE _sim_behaviour(
    SIMID INTEGER PRIMARY KEY, Appetite REAL NOT NULL, HomeCell TEXT NOT NULL,
    ChurnAt TEXT, ChurnReason TEXT, PayerType TEXT NOT NULL);
CREATE TABLE _sim_state(Key TEXT PRIMARY KEY, Value TEXT);

CREATE INDEX ix_recharges_sim ON Recharges(SIMID, RechargeDate);
CREATE INDEX ix_bills_status ON Bills(Status);
CREATE INDEX ix_payments_bill ON Payments(BillID);
CREATE INDEX ix_tickets_status ON SupportTickets(Status);
"""

PLANS = [
    (1, "Basic 99", "Prepaid", 99, 2, 300, 50),
    (2, "Data Saver 149", "Prepaid", 149, 10, 500, 100),
    (3, "Smart 199", "Prepaid", 199, 20, 3000, 300),
    (4, "Value 299", "Prepaid", 299, 45, 5000, 3000),
    (5, "Max 449", "Prepaid", 449, 75, 5000, 3000),
    (6, "Family 499", "Postpaid", 499, 75, 5000, 3000),
    (7, "Plus 799", "Postpaid", 799, 150, 10000, 3000),
    (8, "Elite 1199", "Postpaid", 1199, 300, 10000, 3000),
]
PLAN_WEIGHTS = [4, 8, 22, 26, 12, 14, 9, 5]

FIRST_NAMES = """Aarav Aditya Ananya Arjun Avni Dev Diya Gaurav Ishaan Kavya Kiran Meera Neha Nikhil Pooja Priya
Rahul Riya Rohan Sakshi Sana Shreya Siddharth Sneha Tanvi Varun Vikram Yash Zara Aisha Farhan Harpreet Imran
Jaya Karan Lakshmi Manish Nisha Omkar Pallavi Rajesh Sunita Tejas Usha Vivek Anjali Deepak Ritu Suresh""".split()
LAST_NAMES = """Sharma Verma Patel Kulkarni Deshmukh Joshi Iyer Nair Reddy Rao Gupta Singh Khan Mehta Desai Pawar
Shinde Chatterjee Banerjee Das Pillai Menon Agarwal Jain Kapoor Malhotra Bhat Naik Gill Saxena""".split()
CITY_WEIGHTS = {"Pune": 16, "Mumbai": 18, "Delhi": 14, "Bengaluru": 13, "Hyderabad": 9, "Chennai": 7,
                "Kolkata": 6, "Ahmedabad": 5, "Nashik": 4, "Nagpur": 3, "Jaipur": 3, "Lucknow": 2}

MODES, MODE_WEIGHTS = ["UPI", "Card", "NetBanking", "Cash"], [62, 20, 10, 8]

TICKETS = {
    "network": [("No signal at home", "Calls drop and there is no signal inside the house."),
                ("Calls keep dropping", "My calls disconnect after a minute, many times a day."),
                ("Internet very slow", "Mobile data is very slow in my area since last week.")],
    "billing": [("Charged twice", "My bill shows the same charge two times."),
                ("Wrong bill amount", "The bill amount is higher than my plan price.")],
    "recharge": [("Recharge not credited", "Money was deducted but the plan is not active.")],
    "sim": [("SIM not working", "My SIM shows no service after restarting the phone."),
            ("Lost SIM - please block", "My phone was stolen, please block the SIM.")],
    "plan": [("Want a better plan", "I need more data, which plan should I take?")],
}


def connect() -> sqlite3.Connection:
    con = sqlite3.connect(config.DEMO_SOURCE_DB)
    con.row_factory = sqlite3.Row
    return con


def exists() -> bool:
    return config.DEMO_SOURCE_DB.exists()


def _iso(d: date) -> str:
    return d.isoformat()


# ============================================================
# CREATE
# ============================================================

def create(customers: int = 2000, first_day: date | None = None, history_days: int = 180, seed: int = 42) -> dict:
    """
    Creates the demo database and simulates `history_days` days of business before
    `first_day` (so there are months of recharges, bills and payments already).
    The pipeline then starts extracting from `first_day`.
    """

    if exists():
        raise FileExistsError(f"{config.DEMO_SOURCE_DB} already exists - run 'reset' first")

    config.ensure_dirs()
    first_day = first_day or date.today()
    history_start = first_day - timedelta(days=history_days)
    rng = random.Random(seed)

    con = connect()
    con.executescript(SCHEMA)
    con.executemany("INSERT INTO Plans VALUES (?, ?, ?, ?, ?, ?, ?)", PLANS)
    con.execute("INSERT INTO _sim_state VALUES ('seed', ?)", [str(seed)])
    con.execute("INSERT INTO _sim_state VALUES ('simulated_through', ?)", [_iso(history_start - timedelta(days=1))])

    for _ in range(customers):
        registered = history_start - timedelta(days=rng.randint(1, 600))
        _add_customer(con, rng, registered)

    con.commit()

    # Move the business forward day by day up to the day before first_day
    d = history_start
    while d < first_day:
        simulate_day(d, con=con)
        d += timedelta(days=1)

    con.commit()
    counts = table_counts(con)
    con.close()
    return counts


def _add_customer(con, rng: random.Random, registered: date) -> int:

    first, last = rng.choice(FIRST_NAMES), rng.choice(LAST_NAMES)
    city = rng.choices(list(CITY_WEIGHTS), weights=list(CITY_WEIGHTS.values()))[0]
    next_id = con.execute("SELECT COALESCE(MAX(CustomerID), 0) + 1 FROM Customers").fetchone()[0]

    con.execute(
        "INSERT INTO Customers VALUES (?, ?, ?, ?, ?, ?, ?)",
        [next_id, first, last, f"9{next_id:09d}", f"{first.lower()}.{last.lower()}{next_id}@example.com",
         city, _iso(registered)],
    )

    sims = rng.choices([1, 2, 3], weights=[76, 20, 4])[0]
    for i in range(sims):
        _add_sim(con, rng, next_id, city, registered + timedelta(days=rng.randint(0, 30) if i else 0))

    return next_id


def _add_sim(con, rng, customer_id: int, city: str, activated: date) -> None:

    sim_id = con.execute("SELECT COALESCE(MAX(SIMID), 0) + 1 FROM SIMCards").fetchone()[0]
    plan_id = rng.choices([p[0] for p in PLANS], weights=PLAN_WEIGHTS)[0]

    con.execute("INSERT INTO SIMCards VALUES (?, ?, ?, ?, ?, 'Active')",
                [sim_id, f"98{sim_id:08d}", customer_id, plan_id, _iso(activated)])

    payer = rng.choices(["prompt", "late", "poor"], weights=[78, 17, 5])[0]
    con.execute("INSERT INTO _sim_behaviour VALUES (?, ?, ?, NULL, NULL, ?)",
                [sim_id, simulation.appetite(sim_id), simulation.home_cell(city, sim_id), payer])


# ============================================================
# ONE DAY OF BUSINESS
# ============================================================

def simulate_day(day: date, con=None) -> dict:
    """Moves the demo business forward to `day` (idempotent: a day is only simulated once)."""

    own = con is None
    con = con or connect()

    done = date.fromisoformat(con.execute("SELECT Value FROM _sim_state WHERE Key = 'simulated_through'").fetchone()[0])
    if day <= done:
        if own:
            con.close()
        return {"day": _iso(day), "skipped": True}

    seed = int(con.execute("SELECT Value FROM _sim_state WHERE Key = 'seed'").fetchone()[0])
    rng = random.Random(seed * 1_000_003 + day.toordinal())
    d = _iso(day)
    stats = {}

    plans = {r["PlanID"]: dict(r) for r in con.execute("SELECT * FROM Plans")}

    # 1. New customers (about 0.06% growth a day)
    active_customers = con.execute("SELECT COUNT(DISTINCT CustomerID) FROM SIMCards WHERE Status = 'Active'").fetchone()[0]
    new = int(active_customers * 0.0006) + (1 if rng.random() < (active_customers * 0.0006) % 1 else 0)
    for _ in range(new):
        _add_customer(con, rng, day)
    stats["new_customers"] = new

    # SIM facts used below
    sims = [dict(r) for r in con.execute("""
        SELECT s.SIMID, s.CustomerID, s.PlanID, s.Status, s.ActivationDate,
               b.Appetite, b.HomeCell, b.ChurnAt, b.PayerType
        FROM SIMCards s JOIN _sim_behaviour b ON b.SIMID = s.SIMID
    """)]

    overdue_customers = {r[0] for r in con.execute("SELECT DISTINCT CustomerID FROM Bills WHERE Status = 'Overdue'")}
    complaining = {r[0] for r in con.execute(
        "SELECT DISTINCT CustomerID FROM SupportTickets WHERE Status IN ('Open', 'In Progress')")}

    # 2. Plan changes (0.2% of active SIMs a day; heavy users move up, light users move down)
    changed = 0
    for s in sims:
        if s["Status"] != "Active" or rng.random() >= 0.002:
            continue
        same_type = [p for p in plans.values() if p["PlanType"] == plans[s["PlanID"]]["PlanType"] and p["PlanID"] != s["PlanID"]]
        price = plans[s["PlanID"]]["MonthlyPrice"]
        up = [p for p in same_type if p["MonthlyPrice"] > price]
        down = [p for p in same_type if p["MonthlyPrice"] < price]
        choices = (up or down) if s["Appetite"] > 0.8 else (down or up)
        if choices:
            target = min(choices, key=lambda p: abs(p["MonthlyPrice"] - price))
            con.execute("UPDATE SIMCards SET PlanID = ? WHERE SIMID = ?", [target["PlanID"], s["SIMID"]])
            s["PlanID"] = target["PlanID"]
            changed += 1
    stats["plan_changes"] = changed

    # 3. Decide who will leave (the decision shows up as falling usage first, then the SIM goes Inactive)
    scheduled = 0
    for s in sims:
        if s["Status"] != "Active" or s["ChurnAt"]:
            continue
        hazard, reasons = 0.0005, []
        if simulation.cell_drop_rate(s["HomeCell"]) > 0.03:
            hazard *= 3.0; reasons.append("poor network")
        if s["CustomerID"] in overdue_customers:
            hazard *= 2.5; reasons.append("overdue bill")
        if s["CustomerID"] in complaining:
            hazard *= 2.0; reasons.append("open complaint")
        if s["Appetite"] < 0.2:
            hazard *= 1.8; reasons.append("plan too big")
        if rng.random() < hazard:
            churn_at = day + timedelta(days=rng.randint(10, 25))
            con.execute("UPDATE _sim_behaviour SET ChurnAt = ?, ChurnReason = ? WHERE SIMID = ?",
                        [_iso(churn_at), ", ".join(reasons) or "other", s["SIMID"]])
            scheduled += 1
    stats["churn_scheduled"] = scheduled

    # 4. Churn happens
    stats["churned"] = con.execute(
        "UPDATE SIMCards SET Status = 'Inactive' WHERE Status <> 'Inactive' AND SIMID IN "
        "(SELECT SIMID FROM _sim_behaviour WHERE ChurnAt = ?)", [d]).rowcount

    # 5. Overdue bills, suspensions and reactivations
    stats["bills_overdue"] = con.execute(
        "UPDATE Bills SET Status = 'Overdue' WHERE Status = 'Unpaid' AND DueDate < ?", [d]).rowcount
    stats["suspended"] = con.execute("""
        UPDATE SIMCards SET Status = 'Suspended'
        WHERE Status = 'Active' AND SIMID IN (
            SELECT SIMID FROM Bills WHERE Status = 'Overdue' AND julianday(?) - julianday(DueDate) > 20)
    """, [d]).rowcount
    stats["reactivated"] = con.execute("""
        UPDATE SIMCards SET Status = 'Active'
        WHERE Status = 'Suspended'
          AND SIMID NOT IN (SELECT SIMID FROM Bills WHERE Status <> 'Paid')
          AND SIMID NOT IN (SELECT SIMID FROM _sim_behaviour WHERE ChurnAt IS NOT NULL AND ChurnAt <= ?)
    """, [d]).rowcount

    # 6. Prepaid recharges (every ~28 days; people about to leave often skip)
    last_recharge = {r[0]: r[1] for r in con.execute("SELECT SIMID, MAX(RechargeDate) FROM Recharges GROUP BY SIMID")}
    recharges = []
    for s in con.execute("""
        SELECT s.SIMID, s.PlanID, s.ActivationDate, b.ChurnAt FROM SIMCards s
        JOIN _sim_behaviour b ON b.SIMID = s.SIMID JOIN Plans p ON p.PlanID = s.PlanID
        WHERE s.Status = 'Active' AND p.PlanType = 'Prepaid' AND s.ActivationDate <= ?""", [d]):
        last = date.fromisoformat(last_recharge.get(s["SIMID"]) or s["ActivationDate"])
        if s["SIMID"] not in last_recharge and s["ActivationDate"] == d:
            due = True
        else:
            due = (day - last).days >= 28 + rng.randint(0, 3)
        leaving = s["ChurnAt"] and (date.fromisoformat(s["ChurnAt"]) - day).days < 25
        if due and not (leaving and rng.random() < 0.8):
            recharges.append([s["SIMID"], d, plans[s["PlanID"]]["MonthlyPrice"], rng.choices(MODES, MODE_WEIGHTS)[0]])
        elif rng.random() < 0.004:   # small data top-up
            recharges.append([s["SIMID"], d, rng.choice([19, 49, 99]), rng.choices(MODES, MODE_WEIGHTS)[0]])
    con.executemany("INSERT INTO Recharges (SIMID, RechargeDate, Amount, PaymentMode) VALUES (?, ?, ?, ?)", recharges)
    stats["recharges"] = len(recharges)

    # 7. Monthly postpaid bills (on the activation day of the month)
    bills = []
    for s in con.execute("""
        SELECT s.SIMID, s.CustomerID, s.PlanID, s.ActivationDate FROM SIMCards s JOIN Plans p ON p.PlanID = s.PlanID
        WHERE s.Status IN ('Active', 'Suspended') AND p.PlanType = 'Postpaid' AND s.ActivationDate < ?""", [d]):
        if min(date.fromisoformat(s["ActivationDate"]).day, 28) == day.day:
            extra = 0 if rng.random() < 0.7 else rng.choice([49, 99, 149, 249])
            bills.append([s["CustomerID"], s["SIMID"], d, _iso(day + timedelta(days=15)),
                          plans[s["PlanID"]]["MonthlyPrice"] + extra, "Unpaid"])
    con.executemany("INSERT INTO Bills (CustomerID, SIMID, BillDate, DueDate, BaseAmount, Status) "
                    "VALUES (?, ?, ?, ?, ?, ?)", bills)
    stats["bills"] = len(bills)

    # 8. Payments (prompt payers within ~12 days, late payers after the due date, poor payers rarely)
    payments = 0
    for b in con.execute("""
        SELECT b.BillID, b.TotalAmount, b.BillDate, sb.PayerType, sb.ChurnAt,
               COALESCE((SELECT SUM(Amount) FROM Payments p WHERE p.BillID = b.BillID), 0) AS Paid
        FROM Bills b JOIN _sim_behaviour sb ON sb.SIMID = b.SIMID
        WHERE b.Status <> 'Paid' AND b.BillDate < ?""", [d]).fetchall():
        age = (day - date.fromisoformat(b["BillDate"])).days
        chance = {"prompt": 0.18 if age <= 14 else 0.4,
                  "late": 0.02 if age <= 15 else 0.12,
                  "poor": 0.01 if age <= 30 else 0.04}[b["PayerType"]]
        if b["ChurnAt"]:
            chance *= 0.3
        if rng.random() >= chance:
            continue
        balance = round(b["TotalAmount"] - b["Paid"], 2)
        amount = balance if rng.random() < 0.9 else round(balance / 2, 2)
        con.execute("INSERT INTO Payments (BillID, PaymentDate, Amount, PaymentMode) VALUES (?, ?, ?, ?)",
                    [b["BillID"], d, amount, rng.choices(MODES, MODE_WEIGHTS)[0]])
        if amount >= balance:
            con.execute("UPDATE Bills SET Status = 'Paid' WHERE BillID = ?", [b["BillID"]])
        payments += 1
    stats["payments"] = payments

    # 9. Support tickets: new ones (more on poor-network cells) and progress on open ones
    new_tickets = []
    for s in con.execute("""
        SELECT s.CustomerID, b.HomeCell FROM SIMCards s JOIN _sim_behaviour b ON b.SIMID = s.SIMID
        WHERE s.Status = 'Active' AND s.ActivationDate <= ?""", [d]):
        bad_cell = simulation.cell_drop_rate(s["HomeCell"]) > 0.03
        if rng.random() < (0.004 if bad_cell else 0.0012):
            kind = "network" if bad_cell and rng.random() < 0.7 else rng.choice(list(TICKETS))
            subject, description = rng.choice(TICKETS[kind])
            priority = "High" if kind in ("network", "sim") and rng.random() < 0.5 else rng.choice(["Low", "Medium"])
            new_tickets.append([s["CustomerID"], subject, description, d, "Open", priority])
    con.executemany("INSERT INTO SupportTickets (CustomerID, Subject, Description, TicketDate, Status, Priority) "
                    "VALUES (?, ?, ?, ?, ?, ?)", new_tickets)
    stats["tickets"] = len(new_tickets)

    for t in con.execute("SELECT TicketID, Status FROM SupportTickets WHERE Status <> 'Closed' AND TicketDate < ?", [d]).fetchall():
        nxt = {"Open": ("In Progress", 0.5), "In Progress": ("Resolved", 0.3), "Resolved": ("Closed", 0.35)}[t["Status"]]
        if rng.random() < nxt[1]:
            con.execute("UPDATE SupportTickets SET Status = ? WHERE TicketID = ?", [nxt[0], t["TicketID"]])

    con.execute("UPDATE _sim_state SET Value = ? WHERE Key = 'simulated_through'", [d])
    con.commit()

    if own:
        con.close()

    return {"day": d, **stats}


def table_counts(con=None) -> dict:
    own = con is None
    con = con or connect()
    counts = {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
              for t in ("Customers", "Plans", "SIMCards", "Recharges", "Bills", "Payments", "SupportTickets")}
    if own:
        con.close()
    return counts


def behaviour() -> dict:
    """SIMID -> simulation facts (used by the CDR generator in demo mode)."""
    if not exists():
        return {}
    con = connect()
    rows = {r["SIMID"]: dict(r) for r in con.execute("SELECT * FROM _sim_behaviour")}
    con.close()
    return rows
