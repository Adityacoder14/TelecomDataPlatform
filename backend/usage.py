"""
DATA USAGE AND CHURN RISK
=========================

New table: DataUsage - one row per SIM card per day:
    how much data (MB), call minutes and SMS that SIM used that day.
    (Like the daily usage summary a real operator builds from call records.)

    - Adds ONE new table. No existing table or data is changed.
    - Created automatically when the API starts
      (sql/create_usage_table.sql shows exactly what is created).
    - Source = 'Manual' (typed in) or 'Demo' (generated sample data).
      Demo rows can all be removed with one click, so they never get
      mixed up with real data.

Endpoints:
    Admin
      GET    /usage                  daily usage records (filter by SIM, number of days)
      POST   /usage                  record one day's usage for a SIM
      DELETE /usage/{id}             delete one usage record
      GET    /usage/summary          per-SIM totals: last 30 days vs plan allowance and vs the 30 days before
      POST   /usage/demo             generate sample usage for the last 60 days (Source = 'Demo')
      DELETE /usage/demo             delete all sample usage
      GET    /churn-risk             rule-based churn-risk score for every customer (see ai/churn_risk.py)
    Customer
      GET    /me/usage               their own SIMs' usage
"""

import logging
import random
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import (
    CheckConstraint,
    Column,
    Date,
    ForeignKey,
    Integer,
    MetaData,
    Numeric,
    Table,
    Unicode,
    UniqueConstraint,
    text,
)

from ai import churn_risk
from auth import ADMIN_ONLY, require_customer
from database import engine


logger = logging.getLogger("telecom_api.usage")

PERIOD_DAYS = 30          # "last 30 days" (plans are monthly)
DEMO_DAYS = 60            # sample data covers two periods, so trends can be compared

# Sanity limits for one SIM on one day
MAX_DATA_MB_PER_DAY = 100 * 1024     # 100 GB
MAX_MINUTES_PER_DAY = 24 * 60
MAX_SMS_PER_DAY = 1000


# ============================================================
# TABLE
# ============================================================

metadata = MetaData()

# Only so the foreign key knows what it points to - this does NOT create
# or change the SIMCards table.
Table("SIMCards", metadata, Column("SIMID", Integer, primary_key=True))

usage_table = Table(
    "DataUsage",
    metadata,
    Column("UsageID", Integer, primary_key=True, autoincrement=True),
    Column("SIMID", Integer, ForeignKey("SIMCards.SIMID", name="FK_DataUsage_SIMCards"), nullable=False),
    Column("UsageDate", Date, nullable=False),
    Column("DataUsedMB", Numeric(10, 2), nullable=False, server_default=text("0")),
    Column("VoiceMinutes", Integer, nullable=False, server_default=text("0")),
    Column("SMSCount", Integer, nullable=False, server_default=text("0")),
    Column("Source", Unicode(10), nullable=False, server_default="Manual"),
    UniqueConstraint("SIMID", "UsageDate", name="UQ_DataUsage_SIM_Date"),
    CheckConstraint("DataUsedMB >= 0 AND VoiceMinutes >= 0 AND SMSCount >= 0", name="CK_DataUsage_NotNegative"),
    CheckConstraint("Source IN ('Manual', 'Demo')", name="CK_DataUsage_Source"),
)

_usage_table_ready = False


def ensure_usage_table() -> None:
    """Creates the DataUsage table if it does not exist yet."""

    global _usage_table_ready

    if _usage_table_ready:
        return

    metadata.create_all(engine, tables=[usage_table], checkfirst=True)
    _usage_table_ready = True


# ============================================================
# REQUEST MODEL
# ============================================================

class UsageCreate(BaseModel):
    SIMID: int
    UsageDate: str
    DataUsedMB: float = 0
    VoiceMinutes: int = 0
    SMSCount: int = 0


class DemoRequest(BaseModel):
    Days: int = DEMO_DAYS


# ============================================================
# HELPERS
# ============================================================

def _day(value) -> date | None:
    if value is None:
        return None
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _gb(mb) -> float:
    return round(float(mb or 0) / 1024, 2)


def _pct(used, allowance):
    allowance = float(allowance or 0)
    return round(float(used) / allowance * 100) if allowance > 0 else None


def usage_by_sim(as_of: date | None = None) -> dict:
    """
    SIMID -> usage in the last 30 days and in the 30 days before.
    {"curMB", "curMinutes", "curSMS", "curDays", "prevMB", "prevMinutes", "lastDate", "hasData"}
    """

    ensure_usage_table()

    as_of = as_of or date.today()
    cur_start = as_of - timedelta(days=PERIOD_DAYS - 1)
    prev_start = cur_start - timedelta(days=PERIOD_DAYS)

    params = {"cur_start": cur_start.isoformat(), "prev_start": prev_start.isoformat(), "as_of": as_of.isoformat()}

    with engine.connect() as connection:

        rows = connection.execute(text("""
            SELECT
                SIMID,
                SUM(CASE WHEN UsageDate >= :cur_start THEN DataUsedMB ELSE 0 END)   AS CurMB,
                SUM(CASE WHEN UsageDate >= :cur_start THEN VoiceMinutes ELSE 0 END) AS CurMinutes,
                SUM(CASE WHEN UsageDate >= :cur_start THEN SMSCount ELSE 0 END)     AS CurSMS,
                SUM(CASE WHEN UsageDate >= :cur_start THEN 1 ELSE 0 END)            AS CurDays,
                SUM(CASE WHEN UsageDate <  :cur_start THEN DataUsedMB ELSE 0 END)   AS PrevMB,
                SUM(CASE WHEN UsageDate <  :cur_start THEN VoiceMinutes ELSE 0 END) AS PrevMinutes
            FROM DataUsage
            WHERE UsageDate >= :prev_start AND UsageDate <= :as_of
            GROUP BY SIMID
        """), params).fetchall()

        # Last day with any usage, and whether the SIM has any record at all
        last_rows = connection.execute(text("""
            SELECT SIMID, MAX(UsageDate) AS LastDate
            FROM DataUsage
            WHERE UsageDate <= :as_of
            GROUP BY SIMID
        """), params).fetchall()

    result = {
        r.SIMID: {"curMB": 0.0, "curMinutes": 0, "curSMS": 0, "curDays": 0, "prevMB": 0.0, "prevMinutes": 0,
                  "lastDate": str(r.LastDate)[:10], "hasData": True}
        for r in last_rows
    }

    for r in rows:
        entry = result.setdefault(r.SIMID, {"lastDate": None, "hasData": True})
        entry.update({
            "curMB": float(r.CurMB or 0),
            "curMinutes": int(r.CurMinutes or 0),
            "curSMS": int(r.CurSMS or 0),
            "curDays": int(r.CurDays or 0),
            "prevMB": float(r.PrevMB or 0),
            "prevMinutes": int(r.PrevMinutes or 0),
        })

    return result


def daily_totals(sim_ids: list | None = None, as_of: date | None = None) -> list:
    """Total data and minutes per day for the last 30 days (days without records = 0)."""

    ensure_usage_table()

    as_of = as_of or date.today()
    start = as_of - timedelta(days=PERIOD_DAYS - 1)

    if sim_ids is not None and not sim_ids:
        rows = []
    else:
        sim_filter = ""
        params = {"start": start.isoformat(), "as_of": as_of.isoformat()}

        if sim_ids is not None:
            # Only whole numbers from our own query are put here (never user text)
            sim_filter = "AND SIMID IN (" + ",".join(str(int(s)) for s in sim_ids) + ")"

        with engine.connect() as connection:
            rows = connection.execute(text(f"""
                SELECT UsageDate, SUM(DataUsedMB) AS MB, SUM(VoiceMinutes) AS Minutes
                FROM DataUsage
                WHERE UsageDate >= :start AND UsageDate <= :as_of {sim_filter}
                GROUP BY UsageDate
            """), params).fetchall()

    by_day = {str(r.UsageDate)[:10]: r for r in rows}
    days = []

    for i in range(PERIOD_DAYS):
        d = (start + timedelta(days=i)).isoformat()
        r = by_day.get(d)
        days.append({"Date": d, "DataGB": _gb(r.MB) if r else 0.0, "Minutes": int(r.Minutes or 0) if r else 0})

    return days


def sim_summaries(sims: list, plans: list, usage: dict) -> list:
    """One line per SIM: last 30 days compared with the plan and with the 30 days before."""

    plans_by_id = {p["PlanID"]: p for p in plans}
    lines = []

    for s in sims:
        p = plans_by_id.get(s["PlanID"], {})
        u = usage.get(s["SIMID"], {})
        cur_mb, prev_mb = u.get("curMB", 0.0), u.get("prevMB", 0.0)

        lines.append({
            "SIMID": s["SIMID"],
            "SIMNumber": s["SIMNumber"],
            "CustomerID": s["CustomerID"],
            "CustomerName": s.get("CustomerName", ""),
            "Status": s["Status"],
            "PlanName": p.get("PlanName", ""),
            "PlanType": p.get("PlanType", ""),
            "DataAllowanceGB": p.get("DataAllowanceGB"),
            "VoiceAllowance": p.get("VoiceMinutes"),
            "SMSAllowance": p.get("SMSCount"),
            "DataUsedGB": _gb(cur_mb),
            "VoiceUsed": u.get("curMinutes", 0),
            "SMSUsed": u.get("curSMS", 0),
            "DataPct": _pct(_gb(cur_mb), p.get("DataAllowanceGB")),
            "VoicePct": _pct(u.get("curMinutes", 0), p.get("VoiceMinutes")),
            "SMSPct": _pct(u.get("curSMS", 0), p.get("SMSCount")),
            "PrevDataGB": _gb(prev_mb),
            "DataChangePct": round((cur_mb - prev_mb) / prev_mb * 100) if prev_mb > 0 else None,
            "DaysWithUsage": u.get("curDays", 0),
            "LastUsageDate": u.get("lastDate"),
            "HasData": bool(u.get("hasData")),
        })

    return lines


def _records(where: str, params: dict) -> list:

    ensure_usage_table()

    with engine.connect() as connection:
        rows = connection.execute(text(f"""
            SELECT
                u.UsageID, u.SIMID, u.UsageDate, u.DataUsedMB, u.VoiceMinutes, u.SMSCount, u.Source,
                s.SIMNumber, s.CustomerID, c.FirstName, c.LastName
            FROM DataUsage u
            LEFT JOIN SIMCards s ON s.SIMID = u.SIMID
            LEFT JOIN Customers c ON c.CustomerID = s.CustomerID
            WHERE {where}
            ORDER BY u.UsageDate DESC, u.SIMID
        """), params).fetchall()

    return [{
        "UsageID": r.UsageID,
        "SIMID": r.SIMID,
        "SIMNumber": r.SIMNumber or "",
        "CustomerID": r.CustomerID,
        "CustomerName": " ".join(part for part in (r.FirstName, r.LastName) if part),
        "UsageDate": str(r.UsageDate)[:10],
        "DataUsedMB": float(r.DataUsedMB),
        "DataUsedGB": _gb(r.DataUsedMB),
        "VoiceMinutes": r.VoiceMinutes,
        "SMSCount": r.SMSCount,
        "Source": r.Source,
    } for r in rows]


# ============================================================
# SAMPLE (DEMO) DATA
# ------------------------------------------------------------
# Realistic-looking daily usage so the pages and the churn score
# can be shown before real usage data exists. Each SIM gets a
# pattern based on its status (the same SIM always gets the
# same pattern):
#   Active    -> steady (half), falling, growing, or very light use
#   Suspended -> normal use that stops about 20 days ago
#   Inactive  -> normal use that stops about 45 days ago
# ============================================================

def _demo_rows(sim: dict, plan: dict, days: int, today: date, taken: set) -> list:

    rng = random.Random(sim["SIMID"] * 7919)

    data_gb = float(plan.get("DataAllowanceGB") or 0) if plan else 1.0
    minutes = float(plan.get("VoiceMinutes") or 0) if plan else 300
    sms = float(plan.get("SMSCount") or 0) if plan else 100

    # How much of the plan this person normally uses (40% - 95%)
    appetite = rng.uniform(0.40, 0.95)

    status = sim["Status"]
    if status == "Active":
        # Fixed rotation, so even a few SIM cards show every pattern
        pattern = ("steady", "falling", "steady", "growing", "light", "steady")[sim["SIMID"] % 6]
    else:
        pattern = "stopped"

    stop_after = {"Suspended": 20, "Inactive": 45}.get(status)   # no usage in the last N days
    activation = _day(sim.get("ActivationDate")) or (today - timedelta(days=days))
    first = max(activation, today - timedelta(days=days - 1))

    rows = []
    d = first

    while d <= today:

        age = (today - d).days                 # 0 = today
        factor = appetite

        if pattern == "falling":
            factor *= 1.0 if age >= PERIOD_DAYS else 0.30   # use dropped in the last 30 days
        elif pattern == "growing":
            factor *= 0.75 if age >= PERIOD_DAYS else 1.10
        elif pattern == "light":
            factor = rng.uniform(0.05, 0.12)               # pays for far more than it uses

        stopped = stop_after is not None and age < stop_after
        skip_day = rng.random() < 0.06                      # some days have no usage at all

        if not stopped and not skip_day and d.isoformat() not in taken:

            weekend = 1.2 if d.weekday() >= 5 else 1.0
            noise = rng.uniform(0.5, 1.5)

            rows.append({
                "sim_id": sim["SIMID"],
                "usage_date": d.isoformat(),
                "mb": round(data_gb * 1024 / PERIOD_DAYS * factor * weekend * noise, 2),
                "minutes": int(round(minutes / PERIOD_DAYS * factor * rng.uniform(0.4, 1.6))),
                "sms": int(round(sms / PERIOD_DAYS * factor * rng.uniform(0.0, 2.0))),
            })

        d += timedelta(days=1)

    return rows


# ============================================================
# ROUTER
# ------------------------------------------------------------
# main.py passes in its data functions (get_simcards, ...), so the
# SIM, plan, bill and ticket queries are not written twice.
# ============================================================

def build_router(api: dict) -> APIRouter:

    router = APIRouter(tags=["Data usage & churn risk"])

    def mine(records: list, customer_id: int) -> list:
        return [r for r in records if r.get("CustomerID") == customer_id]

    # ---------------- sample data (declared before /usage/{id}) ----------------

    @router.post("/usage/demo", dependencies=ADMIN_ONLY)
    def generate_demo_usage(request: DemoRequest | None = None):

        days = (request or DemoRequest()).Days
        if not 7 <= days <= 180:
            raise HTTPException(status_code=400, detail="Days must be between 7 and 180")

        ensure_usage_table()
        today = date.today()
        sims = api["get_simcards"]()
        plans = {p["PlanID"]: p for p in api["get_plans"]()}

        with engine.begin() as connection:

            existing = connection.execute(
                text("SELECT SIMID, UsageDate FROM DataUsage WHERE UsageDate >= :start"),
                {"start": (today - timedelta(days=days)).isoformat()}
            ).fetchall()

            taken = {}
            for r in existing:
                taken.setdefault(r.SIMID, set()).add(str(r.UsageDate)[:10])

            rows = []
            for sim in sims:
                rows += _demo_rows(sim, plans.get(sim["PlanID"]), days, today, taken.get(sim["SIMID"], set()))

            if rows:
                connection.execute(text("""
                    INSERT INTO DataUsage (SIMID, UsageDate, DataUsedMB, VoiceMinutes, SMSCount, Source)
                    VALUES (:sim_id, :usage_date, :mb, :minutes, :sms, 'Demo')
                """), rows)

        return {
            "message": f"Added {len(rows)} sample usage records for {len({r['sim_id'] for r in rows})} SIM card(s)",
            "RecordsAdded": len(rows),
        }

    @router.delete("/usage/demo", dependencies=ADMIN_ONLY)
    def delete_demo_usage():

        ensure_usage_table()

        with engine.begin() as connection:
            result = connection.execute(text("DELETE FROM DataUsage WHERE Source = 'Demo'"))

        return {"message": f"Deleted {result.rowcount} sample usage records", "RecordsDeleted": result.rowcount}

    # ---------------- records ----------------

    @router.get("/usage", dependencies=ADMIN_ONLY)
    def get_usage(
        sim_id: int | None = Query(None, description="Only this SIM card"),
        days: int = Query(PERIOD_DAYS, ge=1, le=366, description="How many days back"),
    ):
        since = (date.today() - timedelta(days=days - 1)).isoformat()

        if sim_id is None:
            return _records("u.UsageDate >= :since", {"since": since})

        return _records("u.UsageDate >= :since AND u.SIMID = :sim_id", {"since": since, "sim_id": sim_id})

    @router.post("/usage", dependencies=ADMIN_ONLY)
    def create_usage(usage: UsageCreate):

        usage_date = _day(usage.UsageDate.strip())
        if usage_date is None:
            raise HTTPException(status_code=400, detail="Usage date must look like 2026-10-20")

        if usage_date > date.today():
            raise HTTPException(status_code=400, detail="Usage date cannot be in the future")

        if not 0 <= usage.DataUsedMB <= MAX_DATA_MB_PER_DAY:
            raise HTTPException(status_code=400, detail=f"Data used must be between 0 and {MAX_DATA_MB_PER_DAY} MB")

        if not 0 <= usage.VoiceMinutes <= MAX_MINUTES_PER_DAY:
            raise HTTPException(status_code=400, detail=f"Call minutes must be between 0 and {MAX_MINUTES_PER_DAY}")

        if not 0 <= usage.SMSCount <= MAX_SMS_PER_DAY:
            raise HTTPException(status_code=400, detail=f"SMS must be between 0 and {MAX_SMS_PER_DAY}")

        ensure_usage_table()

        with engine.begin() as connection:

            sim = connection.execute(
                text("SELECT SIMID, ActivationDate FROM SIMCards WHERE SIMID = :sim_id"),
                {"sim_id": usage.SIMID}
            ).fetchone()

            if sim is None:
                raise HTTPException(status_code=404, detail="SIM card not found")

            activation = _day(sim.ActivationDate)
            if activation and usage_date < activation:
                raise HTTPException(
                    status_code=400,
                    detail=f"Usage date is before this SIM was activated ({activation.isoformat()})"
                )

            duplicate = connection.execute(
                text("SELECT UsageID FROM DataUsage WHERE SIMID = :sim_id AND UsageDate = :usage_date"),
                {"sim_id": usage.SIMID, "usage_date": usage_date.isoformat()}
            ).fetchone()

            if duplicate:
                raise HTTPException(
                    status_code=409,
                    detail=f"Usage for this SIM on {usage_date.isoformat()} is already recorded (record #{duplicate.UsageID})"
                )

            usage_id = connection.execute(
                text("""
                    INSERT INTO DataUsage (SIMID, UsageDate, DataUsedMB, VoiceMinutes, SMSCount, Source)
                    OUTPUT INSERTED.UsageID
                    VALUES (:sim_id, :usage_date, :mb, :minutes, :sms, 'Manual')
                """),
                {
                    "sim_id": usage.SIMID,
                    "usage_date": usage_date.isoformat(),
                    "mb": round(usage.DataUsedMB, 2),
                    "minutes": usage.VoiceMinutes,
                    "sms": usage.SMSCount,
                }
            ).scalar_one()

        return {"message": "Usage recorded", "UsageID": usage_id}

    @router.delete("/usage/{usage_id}", dependencies=ADMIN_ONLY)
    def delete_usage(usage_id: int):

        ensure_usage_table()

        with engine.begin() as connection:
            result = connection.execute(text("DELETE FROM DataUsage WHERE UsageID = :id"), {"id": usage_id})

        if result.rowcount == 0:
            raise HTTPException(status_code=404, detail="Usage record not found")

        return {"message": "Usage record deleted"}

    # ---------------- summaries ----------------

    @router.get("/usage/summary", dependencies=ADMIN_ONLY)
    def usage_summary():

        usage = usage_by_sim()
        lines = sim_summaries(api["get_simcards"](), api["get_plans"](), usage)
        with_data = [line for line in lines if line["HasData"]]

        return {
            "asOf": date.today().isoformat(),
            "periodDays": PERIOD_DAYS,
            "totals": {
                "DataUsedGB": round(sum(line["DataUsedGB"] for line in lines), 2),
                "VoiceMinutes": sum(line["VoiceUsed"] for line in lines),
                "SMS": sum(line["SMSUsed"] for line in lines),
                "SIMsWithUsage": len(with_data),
                "SIMs": len(lines),
                "DemoRecords": _count_demo(),
            },
            "daily": daily_totals(),
            "sims": lines,
        }

    def _count_demo() -> int:
        with engine.connect() as connection:
            return int(connection.execute(text("SELECT COUNT(*) FROM DataUsage WHERE Source = 'Demo'")).scalar_one())

    @router.get("/me/usage", tags=["Customer portal"])
    def my_usage(user: dict = Depends(require_customer)):

        sims = mine(api["get_simcards"](), user["CustomerID"])
        sim_ids = [s["SIMID"] for s in sims]
        lines = sim_summaries(sims, api["get_plans"](), usage_by_sim())

        since = (date.today() - timedelta(days=PERIOD_DAYS - 1)).isoformat()
        records = [r for r in _records("u.UsageDate >= :since", {"since": since}) if r["SIMID"] in sim_ids]

        return {
            "asOf": date.today().isoformat(),
            "periodDays": PERIOD_DAYS,
            "sims": lines,
            "daily": daily_totals(sim_ids),
            "records": records,
        }

    # ---------------- churn risk ----------------

    @router.get("/churn-risk", dependencies=ADMIN_ONLY)
    def churn_risk_report():
        return churn_report()

    def churn_report() -> dict:
        return churn_risk.score_all(
            customers=api["get_customers"](),
            sims=api["get_simcards"](),
            plans=api["get_plans"](),
            bills=api["get_bills"](),
            tickets=api["get_support_tickets"](),
            recharges=api["get_recharges"](),
            usage=usage_by_sim(),
        )

    # Used by the AI assistant ("which customers might leave?")
    router.churn_report = churn_report
    router.usage_summary = usage_summary

    return router
