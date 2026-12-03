import logging
import os
import re
from contextlib import asynccontextmanager
from datetime import date

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from database import engine
from sqlalchemy import text

from auth import (
    ADMIN_ONLY,
    LOGGED_IN,
    ensure_users_table,
    require_customer,
    router as auth_router,
)
from ai.routes import ai_category, build_router as build_ai_router, warm_up as warm_up_ai
from usage import build_router as build_usage_router, ensure_usage_table
from sqlalchemy.exc import (
    DataError,
    IntegrityError,
    InterfaceError,
    OperationalError,
    SQLAlchemyError,
)


# Show INFO messages (logins, startup) in the Uvicorn terminal
logging.basicConfig(level=logging.INFO, format="%(levelname)s:     %(name)s - %(message)s")

logger = logging.getLogger("telecom_api")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Runs once when the server starts."""

    try:
        ensure_users_table()
        logger.info("Users table is ready")
    except SQLAlchemyError as exc:
        # The API still starts; the table is created on the first login instead.
        logger.warning("Could not prepare the Users table yet (is SQL Server running?): %s", exc)

    try:
        ensure_usage_table()
        logger.info("DataUsage table is ready")
    except SQLAlchemyError as exc:
        # The API still starts; the table is created on the first usage request instead.
        logger.warning("Could not prepare the DataUsage table yet: %s", exc)

    try:
        warm_up_ai()
    except Exception as exc:
        logger.warning("AI ticket model could not be prepared: %s", exc)

    yield


app = FastAPI(
    title="Telecom Management System API",
    description=(
        "Backend API for Telecom Management System.\n\n"
        "Most endpoints need a login. Use POST /auth/login, copy the token, "
        "then click **Authorize** and paste it."
    ),
    version="4.1.0",
    lifespan=lifespan
)


# ============================================================
# CORS
# ------------------------------------------------------------
# The frontend (Live Server, http://127.0.0.1:5500) and this API
# (http://127.0.0.1:8001) are different "origins". Without this,
# the browser blocks every response and the dashboard shows
# "API Offline" even while the API is running.
#
# This regex allows any port on localhost / 127.0.0.1 only, so it
# keeps working if Live Server picks 5501, 5502, ... It does NOT
# allow file:/// pages — open the frontend through Live Server.
# ============================================================

# Extra allowed websites for a deployed frontend, e.g. on AWS:
#   CORS_ORIGINS=https://telecom.example.com,https://www.telecom.example.com
# (In Docker the frontend and API share one address, so this is not needed.)
EXTRA_ORIGINS = [o.strip() for o in os.getenv("CORS_ORIGINS", "").split(",") if o.strip()]

app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"^http://(localhost|127\.0\.0\.1)(:\d+)?$",
    allow_origins=EXTRA_ORIGINS,
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    # "Authorization" carries the login token
    allow_headers=["Content-Type", "Authorization"],
)


# ============================================================
# DATABASE ERROR HANDLING
# ------------------------------------------------------------
# Turns raw SQL Server errors into short JSON messages.
# The full error is still printed in the Uvicorn terminal.
# ============================================================

@app.exception_handler(SQLAlchemyError)
async def database_error_handler(request: Request, exc: SQLAlchemyError):

    logger.error(
        "Database error on %s %s: %s",
        request.method,
        request.url.path,
        exc
    )

    if isinstance(exc, IntegrityError):

        message = str(exc.orig).upper()

        if "UNIQUE" in message or "DUPLICATE" in message:
            return JSONResponse(
                status_code=409,
                content={"detail": "This value already exists (duplicate phone, email or SIM number)."}
            )

        if "FOREIGN KEY" in message or "REFERENCE" in message:
            return JSONResponse(
                status_code=409,
                content={"detail": "This record is linked to another record that is missing or still in use."}
            )

        if "CHECK" in message:
            return JSONResponse(
                status_code=400,
                content={"detail": "A value is not allowed (check Status, Priority, PaymentMode, PlanType or amounts)."}
            )

        return JSONResponse(
            status_code=400,
            content={"detail": "The request breaks a database rule."}
        )

    if isinstance(exc, DataError):
        return JSONResponse(
            status_code=400,
            content={"detail": "Invalid value format. Dates must look like 2026-10-16 and amounts must be numbers."}
        )

    if isinstance(exc, (OperationalError, InterfaceError)):
        return JSONResponse(
            status_code=503,
            content={"detail": "Database is unavailable. Check that SQL Server is running."}
        )

    return JSONResponse(
        status_code=500,
        content={"detail": "Unexpected database error. See the backend terminal for details."}
    )


# ============================================================
# MODELS
# ============================================================

class CustomerCreate(BaseModel):
    FirstName: str
    LastName: str
    Phone: str
    Email: str
    City: str


PHONE_PATTERN = re.compile(r"^\d{10}$")
EMAIL_PATTERN = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


def clean_customer(customer: CustomerCreate) -> CustomerCreate:
    """
    Trims spaces and checks the customer fields before they reach
    SQL Server. Raises a clear 400 error instead of a database error.
    """

    customer.FirstName = customer.FirstName.strip()
    customer.LastName = customer.LastName.strip()
    customer.Phone = customer.Phone.strip()
    customer.Email = customer.Email.strip()
    customer.City = customer.City.strip()

    if not customer.FirstName or not customer.LastName:
        raise HTTPException(status_code=400, detail="First name and last name are required")

    if not customer.City:
        raise HTTPException(status_code=400, detail="City is required")

    if not PHONE_PATTERN.match(customer.Phone):
        raise HTTPException(status_code=400, detail="Phone number must be exactly 10 digits")

    if not EMAIL_PATTERN.match(customer.Email):
        raise HTTPException(status_code=400, detail="Email address is not valid")

    return customer


class SIMCardCreate(BaseModel):
    SIMNumber: str
    CustomerID: int
    PlanID: int
    ActivationDate: str
    Status: str


class SIMCardUpdate(BaseModel):
    CustomerID: int
    PlanID: int
    Status: str


SIM_STATUSES = ("Active", "Suspended", "Inactive")


def check_sim_status(status: str) -> str:
    """Status must be one of the values allowed by the SIMCards table."""

    status = status.strip()

    if status not in SIM_STATUSES:
        raise HTTPException(
            status_code=400,
            detail="Status must be Active, Suspended or Inactive"
        )

    return status


class PlanCreate(BaseModel):
    PlanName: str
    PlanType: str
    MonthlyPrice: float
    DataAllowanceGB: float
    VoiceMinutes: int
    SMSCount: int


# ------------------------------------------------------------
# Allowed values (they match the CHECK constraints in SQL Server)
# ------------------------------------------------------------

PLAN_TYPES = ("Prepaid", "Postpaid")
PAYMENT_MODES = ("UPI", "Card", "Cash", "NetBanking")
BILL_STATUSES = ("Paid", "Unpaid", "Overdue")
TICKET_STATUSES = ("Open", "In Progress", "Resolved", "Closed")
TICKET_PRIORITIES = ("Low", "Medium", "High")


def check_choice(value: str, allowed: tuple, field_name: str) -> str:
    """Makes sure a value is one of the allowed options."""

    value = (value or "").strip()

    if value not in allowed:
        raise HTTPException(
            status_code=400,
            detail=f"{field_name} must be one of: {', '.join(allowed)}"
        )

    return value


def check_date(value: str, field_name: str) -> date:
    """Makes sure a date looks like 2026-10-16."""

    try:
        return date.fromisoformat((value or "").strip()[:10])
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail=f"{field_name} must be a valid date like 2026-10-16"
        )


def full_name(first, last) -> str:
    """Joins first and last name, skipping missing parts."""
    return " ".join(part for part in (first, last) if part)


def clean_plan(plan: PlanCreate) -> PlanCreate:

    plan.PlanName = plan.PlanName.strip()
    plan.PlanType = check_choice(plan.PlanType, PLAN_TYPES, "Plan type")

    if not plan.PlanName:
        raise HTTPException(status_code=400, detail="Plan name is required")

    if plan.MonthlyPrice <= 0:
        raise HTTPException(status_code=400, detail="Monthly price must be greater than zero")

    if plan.DataAllowanceGB < 0 or plan.VoiceMinutes < 0 or plan.SMSCount < 0:
        raise HTTPException(status_code=400, detail="Data, voice minutes and SMS cannot be negative")

    return plan


class RechargeCreate(BaseModel):
    SIMID: int
    RechargeDate: str
    Amount: float
    PaymentMode: str


class BillCreate(BaseModel):
    CustomerID: int
    SIMID: int
    BillDate: str
    DueDate: str
    BaseAmount: float
    Status: str


class PaymentCreate(BaseModel):
    BillID: int
    PaymentDate: str
    Amount: float
    PaymentMode: str


class SupportTicketCreate(BaseModel):
    CustomerID: int
    Subject: str
    Description: str
    TicketDate: str
    Status: str
    Priority: str


class SupportTicketUpdate(BaseModel):
    Status: str
    Priority: str


# ============================================================
# HOME / HEALTH
# ============================================================

@app.get("/")
def home():
    return {
        "message": "Telecom Management System API is running!"
    }


@app.get("/health")
def health_check():

    # Actually talk to SQL Server, so the dashboard's
    # "SQL Server Database" status is real, not hardcoded.
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))

    except SQLAlchemyError as exc:
        logger.error("Health check: database unreachable: %s", exc)

        return JSONResponse(
            status_code=503,
            content={
                "status": "degraded",
                "api": "online",
                "database": "disconnected",
                "version": app.version
            }
        )

    return {
        "status": "healthy",
        "api": "online",
        "database": "connected",
        "version": app.version
    }


# ============================================================
# CUSTOMERS
# ============================================================

@app.get("/customers", dependencies=ADMIN_ONLY)
def get_customers():

    with engine.connect() as connection:

        result = connection.execute(
            text("""
                SELECT
                    CustomerID,
                    FirstName,
                    LastName,
                    Phone,
                    Email,
                    City,
                    RegistrationDate
                FROM Customers
                ORDER BY CustomerID
            """)
        )

        customers = []

        for row in result:

            customers.append({
                "CustomerID": row.CustomerID,
                "FirstName": row.FirstName,
                "LastName": row.LastName,
                "Phone": row.Phone,
                "Email": row.Email,
                "City": row.City,
                "RegistrationDate": str(row.RegistrationDate)
            })

        return customers


@app.post("/customers", dependencies=ADMIN_ONLY)
def create_customer(customer: CustomerCreate):

    customer = clean_customer(customer)

    with engine.begin() as connection:

        # Check duplicate phone
        phone_check = connection.execute(
            text("""
                SELECT CustomerID
                FROM Customers
                WHERE Phone = :phone
            """),
            {
                "phone": customer.Phone
            }
        ).fetchone()

        if phone_check:
            raise HTTPException(
                status_code=409,
                detail="Phone number already exists"
            )

        # Check duplicate email
        email_check = connection.execute(
            text("""
                SELECT CustomerID
                FROM Customers
                WHERE Email = :email
            """),
            {
                "email": customer.Email
            }
        ).fetchone()

        if email_check:
            raise HTTPException(
                status_code=409,
                detail="Email already exists"
            )

        result = connection.execute(
            text("""
                INSERT INTO Customers
                (
                    FirstName,
                    LastName,
                    Phone,
                    Email,
                    City
                )
                OUTPUT INSERTED.CustomerID
                VALUES
                (
                    :first_name,
                    :last_name,
                    :phone,
                    :email,
                    :city
                )
            """),
            {
                "first_name": customer.FirstName,
                "last_name": customer.LastName,
                "phone": customer.Phone,
                "email": customer.Email,
                "city": customer.City
            }
        )

        customer_id = result.scalar_one()

        return {
            "message": "Customer created successfully",
            "CustomerID": customer_id
        }


@app.get("/customers/{customer_id}", dependencies=ADMIN_ONLY)
def get_customer(customer_id: int):

    with engine.connect() as connection:

        row = connection.execute(
            text("""
                SELECT
                    CustomerID,
                    FirstName,
                    LastName,
                    Phone,
                    Email,
                    City,
                    RegistrationDate
                FROM Customers
                WHERE CustomerID = :customer_id
            """),
            {
                "customer_id": customer_id
            }
        ).fetchone()

        if row is None:
            raise HTTPException(
                status_code=404,
                detail="Customer not found"
            )

        return {
            "CustomerID": row.CustomerID,
            "FirstName": row.FirstName,
            "LastName": row.LastName,
            "Phone": row.Phone,
            "Email": row.Email,
            "City": row.City,
            "RegistrationDate": str(row.RegistrationDate)
        }


@app.put("/customers/{customer_id}", dependencies=ADMIN_ONLY)
def update_customer(
    customer_id: int,
    customer: CustomerCreate
):

    customer = clean_customer(customer)

    with engine.begin() as connection:

        existing = connection.execute(
            text("""
                SELECT CustomerID
                FROM Customers
                WHERE CustomerID = :customer_id
            """),
            {
                "customer_id": customer_id
            }
        ).fetchone()

        if existing is None:
            raise HTTPException(
                status_code=404,
                detail="Customer not found"
            )

        # Check phone belongs to another customer
        phone_check = connection.execute(
            text("""
                SELECT CustomerID
                FROM Customers
                WHERE Phone = :phone
                AND CustomerID <> :customer_id
            """),
            {
                "phone": customer.Phone,
                "customer_id": customer_id
            }
        ).fetchone()

        if phone_check:
            raise HTTPException(
                status_code=409,
                detail="Phone number already belongs to another customer"
            )

        # Check email belongs to another customer
        email_check = connection.execute(
            text("""
                SELECT CustomerID
                FROM Customers
                WHERE Email = :email
                AND CustomerID <> :customer_id
            """),
            {
                "email": customer.Email,
                "customer_id": customer_id
            }
        ).fetchone()

        if email_check:
            raise HTTPException(
                status_code=409,
                detail="Email already belongs to another customer"
            )

        connection.execute(
            text("""
                UPDATE Customers
                SET
                    FirstName = :first_name,
                    LastName = :last_name,
                    Phone = :phone,
                    Email = :email,
                    City = :city
                WHERE CustomerID = :customer_id
            """),
            {
                "first_name": customer.FirstName,
                "last_name": customer.LastName,
                "phone": customer.Phone,
                "email": customer.Email,
                "city": customer.City,
                "customer_id": customer_id
            }
        )

        return {
            "message": "Customer updated successfully",
            "CustomerID": customer_id
        }


@app.delete("/customers/{customer_id}", dependencies=ADMIN_ONLY)
def delete_customer(customer_id: int):

    with engine.begin() as connection:

        existing = connection.execute(
            text("""
                SELECT CustomerID
                FROM Customers
                WHERE CustomerID = :customer_id
            """),
            {
                "customer_id": customer_id
            }
        ).fetchone()

        if existing is None:
            raise HTTPException(
                status_code=404,
                detail="Customer not found"
            )

        # Check SIM cards
        sim_count = connection.execute(
            text("""
                SELECT COUNT(*)
                FROM SIMCards
                WHERE CustomerID = :customer_id
            """),
            {
                "customer_id": customer_id
            }
        ).scalar_one()

        if sim_count > 0:
            raise HTTPException(
                status_code=409,
                detail=f"Customer cannot be deleted because {sim_count} SIM card(s) are associated with this customer"
            )

        # Check bills
        bill_count = connection.execute(
            text("""
                SELECT COUNT(*)
                FROM Bills
                WHERE CustomerID = :customer_id
            """),
            {
                "customer_id": customer_id
            }
        ).scalar_one()

        if bill_count > 0:
            raise HTTPException(
                status_code=409,
                detail=f"Customer cannot be deleted because {bill_count} bill(s) are associated with this customer"
            )

        # Check tickets
        ticket_count = connection.execute(
            text("""
                SELECT COUNT(*)
                FROM SupportTickets
                WHERE CustomerID = :customer_id
            """),
            {
                "customer_id": customer_id
            }
        ).scalar_one()

        if ticket_count > 0:
            raise HTTPException(
                status_code=409,
                detail=f"Customer cannot be deleted because {ticket_count} support ticket(s) are associated with this customer"
            )

        # Check login accounts (Users table)
        ensure_users_table()

        login_count = connection.execute(
            text("""
                SELECT COUNT(*)
                FROM Users
                WHERE CustomerID = :customer_id
            """),
            {
                "customer_id": customer_id
            }
        ).scalar_one()

        if login_count > 0:
            raise HTTPException(
                status_code=409,
                detail="Customer cannot be deleted because they have a login account. Delete it on the Users page first."
            )

        connection.execute(
            text("""
                DELETE FROM Customers
                WHERE CustomerID = :customer_id
            """),
            {
                "customer_id": customer_id
            }
        )

        return {
            "message": "Customer deleted successfully"
        }


# ============================================================
# PLANS
# ============================================================

@app.get("/plans", dependencies=LOGGED_IN)
def get_plans():

    with engine.connect() as connection:

        result = connection.execute(
            text("""
                SELECT
                    p.PlanID,
                    p.PlanName,
                    p.PlanType,
                    p.MonthlyPrice,
                    p.DataAllowanceGB,
                    p.VoiceMinutes,
                    p.SMSCount,
                    (
                        SELECT COUNT(*)
                        FROM SIMCards s
                        WHERE s.PlanID = p.PlanID
                    ) AS SIMCount
                FROM Plans p
                ORDER BY p.PlanID
            """)
        )

        plans = []

        for row in result:

            plans.append({
                "PlanID": row.PlanID,
                "PlanName": row.PlanName,
                "PlanType": row.PlanType,
                "MonthlyPrice": float(row.MonthlyPrice),
                "DataAllowanceGB": float(row.DataAllowanceGB),
                "VoiceMinutes": row.VoiceMinutes,
                "SMSCount": row.SMSCount,
                # How many SIM cards use this plan
                "SIMCount": row.SIMCount
            })

        return plans


@app.post("/plans", dependencies=ADMIN_ONLY)
def create_plan(plan: PlanCreate):

    plan = clean_plan(plan)

    with engine.begin() as connection:

        result = connection.execute(
            text("""
                INSERT INTO Plans
                (
                    PlanName,
                    PlanType,
                    MonthlyPrice,
                    DataAllowanceGB,
                    VoiceMinutes,
                    SMSCount
                )
                OUTPUT INSERTED.PlanID
                VALUES
                (
                    :plan_name,
                    :plan_type,
                    :monthly_price,
                    :data_gb,
                    :voice_minutes,
                    :sms_count
                )
            """),
            {
                "plan_name": plan.PlanName,
                "plan_type": plan.PlanType,
                "monthly_price": plan.MonthlyPrice,
                "data_gb": plan.DataAllowanceGB,
                "voice_minutes": plan.VoiceMinutes,
                "sms_count": plan.SMSCount
            }
        )

        plan_id = result.scalar_one()

        return {
            "message": "Plan created successfully",
            "PlanID": plan_id
        }


@app.put("/plans/{plan_id}", dependencies=ADMIN_ONLY)
def update_plan(plan_id: int, plan: PlanCreate):

    plan = clean_plan(plan)

    with engine.begin() as connection:

        existing = connection.execute(
            text("SELECT PlanID FROM Plans WHERE PlanID = :plan_id"),
            {"plan_id": plan_id}
        ).fetchone()

        if existing is None:
            raise HTTPException(status_code=404, detail="Plan not found")

        connection.execute(
            text("""
                UPDATE Plans
                SET
                    PlanName = :plan_name,
                    PlanType = :plan_type,
                    MonthlyPrice = :monthly_price,
                    DataAllowanceGB = :data_gb,
                    VoiceMinutes = :voice_minutes,
                    SMSCount = :sms_count
                WHERE PlanID = :plan_id
            """),
            {
                "plan_name": plan.PlanName,
                "plan_type": plan.PlanType,
                "monthly_price": plan.MonthlyPrice,
                "data_gb": plan.DataAllowanceGB,
                "voice_minutes": plan.VoiceMinutes,
                "sms_count": plan.SMSCount,
                "plan_id": plan_id
            }
        )

        return {
            "message": "Plan updated successfully",
            "PlanID": plan_id
        }


@app.delete("/plans/{plan_id}", dependencies=ADMIN_ONLY)
def delete_plan(plan_id: int):

    with engine.begin() as connection:

        existing = connection.execute(
            text("SELECT PlanID FROM Plans WHERE PlanID = :plan_id"),
            {"plan_id": plan_id}
        ).fetchone()

        if existing is None:
            raise HTTPException(status_code=404, detail="Plan not found")

        sim_count = connection.execute(
            text("SELECT COUNT(*) FROM SIMCards WHERE PlanID = :plan_id"),
            {"plan_id": plan_id}
        ).scalar_one()

        if sim_count > 0:
            raise HTTPException(
                status_code=409,
                detail=f"Plan cannot be deleted because {sim_count} SIM card(s) use it"
            )

        connection.execute(
            text("DELETE FROM Plans WHERE PlanID = :plan_id"),
            {"plan_id": plan_id}
        )

        return {
            "message": "Plan deleted successfully"
        }


# ============================================================
# SIM CARDS
# ============================================================

@app.get("/simcards", dependencies=ADMIN_ONLY)
def get_simcards():

    with engine.connect() as connection:

        result = connection.execute(
            text("""
                SELECT
                    s.SIMID,
                    s.SIMNumber,
                    s.CustomerID,
                    s.PlanID,
                    s.ActivationDate,
                    s.Status,
                    c.FirstName,
                    c.LastName,
                    p.PlanName
                FROM SIMCards s
                LEFT JOIN Customers c ON c.CustomerID = s.CustomerID
                LEFT JOIN Plans p ON p.PlanID = s.PlanID
                ORDER BY s.SIMID
            """)
        )

        simcards = []

        for row in result:

            customer_name = " ".join(
                part for part in (row.FirstName, row.LastName) if part
            )

            simcards.append({
                "SIMID": row.SIMID,
                "SIMNumber": row.SIMNumber,
                "CustomerID": row.CustomerID,
                "PlanID": row.PlanID,
                "ActivationDate": str(row.ActivationDate),
                "Status": row.Status,
                # Extra fields so the table can show names, not just IDs
                "CustomerName": customer_name,
                "PlanName": row.PlanName or ""
            })

        return simcards


@app.post("/simcards", dependencies=ADMIN_ONLY)
def create_simcard(simcard: SIMCardCreate):

    simcard.SIMNumber = simcard.SIMNumber.strip()
    simcard.ActivationDate = simcard.ActivationDate.strip()
    simcard.Status = check_sim_status(simcard.Status)

    if not simcard.SIMNumber:
        raise HTTPException(status_code=400, detail="SIM number is required")

    if not simcard.ActivationDate:
        raise HTTPException(status_code=400, detail="Activation date is required")

    with engine.begin() as connection:

        customer = connection.execute(
            text("""
                SELECT CustomerID
                FROM Customers
                WHERE CustomerID = :customer_id
            """),
            {
                "customer_id": simcard.CustomerID
            }
        ).fetchone()

        if customer is None:
            raise HTTPException(
                status_code=404,
                detail="Customer not found"
            )

        plan = connection.execute(
            text("""
                SELECT PlanID
                FROM Plans
                WHERE PlanID = :plan_id
            """),
            {
                "plan_id": simcard.PlanID
            }
        ).fetchone()

        if plan is None:
            raise HTTPException(
                status_code=404,
                detail="Plan not found"
            )

        duplicate = connection.execute(
            text("""
                SELECT SIMID
                FROM SIMCards
                WHERE SIMNumber = :sim_number
            """),
            {
                "sim_number": simcard.SIMNumber
            }
        ).fetchone()

        if duplicate:
            raise HTTPException(
                status_code=409,
                detail="SIM number already exists"
            )

        result = connection.execute(
            text("""
                INSERT INTO SIMCards
                (
                    SIMNumber,
                    CustomerID,
                    PlanID,
                    ActivationDate,
                    Status
                )
                OUTPUT INSERTED.SIMID
                VALUES
                (
                    :sim_number,
                    :customer_id,
                    :plan_id,
                    :activation_date,
                    :status
                )
            """),
            {
                "sim_number": simcard.SIMNumber,
                "customer_id": simcard.CustomerID,
                "plan_id": simcard.PlanID,
                "activation_date": simcard.ActivationDate,
                "status": simcard.Status
            }
        )

        sim_id = result.scalar_one()

        return {
            "message": "SIM card created successfully",
            "SIMID": sim_id,
            "SIMNumber": simcard.SIMNumber,
            "CustomerID": simcard.CustomerID,
            "PlanID": simcard.PlanID,
            "ActivationDate": simcard.ActivationDate,
            "Status": simcard.Status
        }


@app.put("/simcards/{sim_id}", dependencies=ADMIN_ONLY)
def update_simcard(
    sim_id: int,
    simcard: SIMCardUpdate
):

    simcard.Status = check_sim_status(simcard.Status)

    with engine.begin() as connection:

        existing = connection.execute(
            text("""
                SELECT SIMID
                FROM SIMCards
                WHERE SIMID = :sim_id
            """),
            {
                "sim_id": sim_id
            }
        ).fetchone()

        if existing is None:
            raise HTTPException(
                status_code=404,
                detail="SIM card not found"
            )

        customer = connection.execute(
            text("""
                SELECT CustomerID
                FROM Customers
                WHERE CustomerID = :customer_id
            """),
            {
                "customer_id": simcard.CustomerID
            }
        ).fetchone()

        if customer is None:
            raise HTTPException(
                status_code=404,
                detail="Customer not found"
            )

        plan = connection.execute(
            text("""
                SELECT PlanID
                FROM Plans
                WHERE PlanID = :plan_id
            """),
            {
                "plan_id": simcard.PlanID
            }
        ).fetchone()

        if plan is None:
            raise HTTPException(
                status_code=404,
                detail="Plan not found"
            )

        connection.execute(
            text("""
                UPDATE SIMCards
                SET
                    CustomerID = :customer_id,
                    PlanID = :plan_id,
                    Status = :status
                WHERE SIMID = :sim_id
            """),
            {
                "customer_id": simcard.CustomerID,
                "plan_id": simcard.PlanID,
                "status": simcard.Status,
                "sim_id": sim_id
            }
        )

        return {
            "message": "SIM card updated successfully",
            "SIMID": sim_id
        }


@app.delete("/simcards/{sim_id}", dependencies=ADMIN_ONLY)
def delete_simcard(sim_id: int):

    with engine.begin() as connection:

        existing = connection.execute(
            text("""
                SELECT SIMID
                FROM SIMCards
                WHERE SIMID = :sim_id
            """),
            {
                "sim_id": sim_id
            }
        ).fetchone()

        if existing is None:
            raise HTTPException(
                status_code=404,
                detail="SIM card not found"
            )

        recharge_count = connection.execute(
            text("""
                SELECT COUNT(*)
                FROM Recharges
                WHERE SIMID = :sim_id
            """),
            {
                "sim_id": sim_id
            }
        ).scalar_one()

        if recharge_count > 0:
            raise HTTPException(
                status_code=409,
                detail=f"SIM card cannot be deleted because {recharge_count} recharge(s) are associated with it"
            )

        bill_count = connection.execute(
            text("""
                SELECT COUNT(*)
                FROM Bills
                WHERE SIMID = :sim_id
            """),
            {
                "sim_id": sim_id
            }
        ).scalar_one()

        if bill_count > 0:
            raise HTTPException(
                status_code=409,
                detail=f"SIM card cannot be deleted because {bill_count} bill(s) are associated with it"
            )

        connection.execute(
            text("""
                DELETE FROM SIMCards
                WHERE SIMID = :sim_id
            """),
            {
                "sim_id": sim_id
            }
        )

        return {
            "message": "SIM card deleted successfully"
        }


# ============================================================
# RECHARGES
# ============================================================

@app.get("/recharges", dependencies=ADMIN_ONLY)
def get_recharges():

    with engine.connect() as connection:

        result = connection.execute(
            text("""
                SELECT
                    r.RechargeID,
                    r.SIMID,
                    r.RechargeDate,
                    r.Amount,
                    r.PaymentMode,
                    s.SIMNumber,
                    s.CustomerID,
                    c.FirstName,
                    c.LastName
                FROM Recharges r
                LEFT JOIN SIMCards s ON s.SIMID = r.SIMID
                LEFT JOIN Customers c ON c.CustomerID = s.CustomerID
                ORDER BY r.RechargeID DESC
            """)
        )

        recharges = []

        for row in result:

            recharges.append({
                "RechargeID": row.RechargeID,
                "SIMID": row.SIMID,
                "RechargeDate": str(row.RechargeDate),
                "Amount": float(row.Amount),
                "PaymentMode": row.PaymentMode,
                "SIMNumber": row.SIMNumber or "",
                "CustomerID": row.CustomerID,
                "CustomerName": full_name(row.FirstName, row.LastName)
            })

        return recharges


@app.post("/recharges", dependencies=ADMIN_ONLY)
def create_recharge(recharge: RechargeCreate):

    if recharge.Amount <= 0:
        raise HTTPException(
            status_code=400,
            detail="Recharge amount must be greater than zero"
        )

    recharge.PaymentMode = check_choice(recharge.PaymentMode, PAYMENT_MODES, "Payment mode")
    recharge_date = check_date(recharge.RechargeDate, "Recharge date")

    with engine.begin() as connection:

        sim = connection.execute(
            text("""
                SELECT SIMID, Status
                FROM SIMCards
                WHERE SIMID = :sim_id
            """),
            {
                "sim_id": recharge.SIMID
            }
        ).fetchone()

        if sim is None:
            raise HTTPException(
                status_code=404,
                detail="SIM card not found"
            )

        if str(sim.Status).lower() != "active":
            raise HTTPException(
                status_code=400,
                detail="Recharge cannot be performed because SIM card is not active"
            )

        result = connection.execute(
            text("""
                INSERT INTO Recharges
                (
                    SIMID,
                    RechargeDate,
                    Amount,
                    PaymentMode
                )
                OUTPUT INSERTED.RechargeID
                VALUES
                (
                    :sim_id,
                    :recharge_date,
                    :amount,
                    :payment_mode
                )
            """),
            {
                "sim_id": recharge.SIMID,
                "recharge_date": recharge_date.isoformat(),
                "amount": round(recharge.Amount, 2),
                "payment_mode": recharge.PaymentMode
            }
        )

        recharge_id = result.scalar_one()

        return {
            "message": "Recharge created successfully",
            "RechargeID": recharge_id
        }


# ============================================================
# BILLS
# ------------------------------------------------------------
# GSTAmount and TotalAmount are COMPUTED by SQL Server
# (18% GST). Never insert or update them - only BaseAmount.
# ============================================================

# Total paid per bill, reused by several queries below
PAID_PER_BILL = """
    SELECT BillID, SUM(Amount) AS PaidAmount
    FROM Payments
    GROUP BY BillID
"""


@app.get("/bills", dependencies=ADMIN_ONLY)
def get_bills():

    with engine.connect() as connection:

        result = connection.execute(
            text(f"""
                SELECT
                    b.BillID,
                    b.CustomerID,
                    b.SIMID,
                    b.BillDate,
                    b.DueDate,
                    b.BaseAmount,
                    b.GSTAmount,
                    b.TotalAmount,
                    b.Status,
                    c.FirstName,
                    c.LastName,
                    s.SIMNumber,
                    COALESCE(pay.PaidAmount, 0) AS PaidAmount
                FROM Bills b
                LEFT JOIN Customers c ON c.CustomerID = b.CustomerID
                LEFT JOIN SIMCards s ON s.SIMID = b.SIMID
                LEFT JOIN ({PAID_PER_BILL}) pay ON pay.BillID = b.BillID
                ORDER BY b.BillID DESC
            """)
        )

        bills = []

        for row in result:

            total = float(row.TotalAmount)
            paid = float(row.PaidAmount)

            bills.append({
                "BillID": row.BillID,
                "CustomerID": row.CustomerID,
                "SIMID": row.SIMID,
                "BillDate": str(row.BillDate),
                "DueDate": str(row.DueDate),
                "BaseAmount": float(row.BaseAmount),
                "GSTAmount": float(row.GSTAmount),
                "TotalAmount": total,
                "Status": row.Status,
                "CustomerName": full_name(row.FirstName, row.LastName),
                "SIMNumber": row.SIMNumber or "",
                "PaidAmount": round(paid, 2),
                "Balance": round(max(total - paid, 0), 2)
            })

        return bills


@app.post("/bills", dependencies=ADMIN_ONLY)
def create_bill(bill: BillCreate):

    if bill.BaseAmount <= 0:
        raise HTTPException(
            status_code=400,
            detail="Base amount must be greater than zero"
        )

    bill.Status = check_choice(bill.Status, BILL_STATUSES, "Status")
    bill_date = check_date(bill.BillDate, "Bill date")
    due_date = check_date(bill.DueDate, "Due date")

    if due_date < bill_date:
        raise HTTPException(
            status_code=400,
            detail="Due date cannot be before the bill date"
        )

    with engine.begin() as connection:

        customer = connection.execute(
            text("""
                SELECT CustomerID
                FROM Customers
                WHERE CustomerID = :customer_id
            """),
            {
                "customer_id": bill.CustomerID
            }
        ).fetchone()

        if customer is None:
            raise HTTPException(
                status_code=404,
                detail="Customer not found"
            )

        sim = connection.execute(
            text("""
                SELECT SIMID, CustomerID
                FROM SIMCards
                WHERE SIMID = :sim_id
            """),
            {
                "sim_id": bill.SIMID
            }
        ).fetchone()

        if sim is None:
            raise HTTPException(
                status_code=404,
                detail="SIM card not found"
            )

        if sim.CustomerID != bill.CustomerID:
            raise HTTPException(
                status_code=400,
                detail="SIM card does not belong to this customer"
            )

        # GSTAmount and TotalAmount are computed by SQL Server.
        result = connection.execute(
            text("""
                INSERT INTO Bills
                (
                    CustomerID,
                    SIMID,
                    BillDate,
                    DueDate,
                    BaseAmount,
                    Status
                )
                OUTPUT INSERTED.BillID
                VALUES
                (
                    :customer_id,
                    :sim_id,
                    :bill_date,
                    :due_date,
                    :base_amount,
                    :status
                )
            """),
            {
                "customer_id": bill.CustomerID,
                "sim_id": bill.SIMID,
                "bill_date": bill_date.isoformat(),
                "due_date": due_date.isoformat(),
                "base_amount": round(bill.BaseAmount, 2),
                "status": bill.Status
            }
        )

        bill_id = result.scalar_one()

        # Read back the amounts SQL Server calculated
        totals = connection.execute(
            text("""
                SELECT GSTAmount, TotalAmount
                FROM Bills
                WHERE BillID = :bill_id
            """),
            {
                "bill_id": bill_id
            }
        ).one()

        return {
            "message": "Bill created successfully",
            "BillID": bill_id,
            "GSTAmount": float(totals.GSTAmount),
            "TotalAmount": float(totals.TotalAmount)
        }


@app.post("/bills/update-overdue", dependencies=ADMIN_ONLY)
def update_overdue_bills():
    """Marks every Unpaid bill whose due date has passed as Overdue."""

    today = date.today().isoformat()

    with engine.begin() as connection:

        result = connection.execute(
            text("""
                UPDATE Bills
                SET Status = 'Overdue'
                WHERE Status = 'Unpaid'
                AND DueDate < :today
            """),
            {
                "today": today
            }
        )

        return {
            "message": "Overdue bills updated",
            "UpdatedBills": result.rowcount
        }


# ============================================================
# PAYMENTS
# ============================================================

@app.get("/payments", dependencies=ADMIN_ONLY)
def get_payments():

    with engine.connect() as connection:

        result = connection.execute(
            text("""
                SELECT
                    p.PaymentID,
                    p.BillID,
                    p.PaymentDate,
                    p.Amount,
                    p.PaymentMode,
                    b.CustomerID,
                    c.FirstName,
                    c.LastName
                FROM Payments p
                LEFT JOIN Bills b ON b.BillID = p.BillID
                LEFT JOIN Customers c ON c.CustomerID = b.CustomerID
                ORDER BY p.PaymentID DESC
            """)
        )

        payments = []

        for row in result:

            payments.append({
                "PaymentID": row.PaymentID,
                "BillID": row.BillID,
                "PaymentDate": str(row.PaymentDate),
                "Amount": float(row.Amount),
                "PaymentMode": row.PaymentMode,
                "CustomerID": row.CustomerID,
                "CustomerName": full_name(row.FirstName, row.LastName)
            })

        return payments


@app.post("/payments", dependencies=ADMIN_ONLY)
def create_payment(payment: PaymentCreate):

    if payment.Amount <= 0:
        raise HTTPException(
            status_code=400,
            detail="Payment amount must be greater than zero"
        )

    payment.PaymentMode = check_choice(payment.PaymentMode, PAYMENT_MODES, "Payment mode")
    payment_date = check_date(payment.PaymentDate, "Payment date")
    amount = round(payment.Amount, 2)

    with engine.begin() as connection:

        bill = connection.execute(
            text("""
                SELECT
                    BillID,
                    TotalAmount,
                    Status
                FROM Bills
                WHERE BillID = :bill_id
            """),
            {
                "bill_id": payment.BillID
            }
        ).fetchone()

        if bill is None:
            raise HTTPException(
                status_code=404,
                detail="Bill not found"
            )

        if str(bill.Status).lower() == "paid":
            raise HTTPException(
                status_code=400,
                detail="This bill is already paid"
            )

        total_amount = float(bill.TotalAmount)

        # How much has already been paid on this bill
        already_paid = float(connection.execute(
            text("""
                SELECT COALESCE(SUM(Amount), 0)
                FROM Payments
                WHERE BillID = :bill_id
            """),
            {
                "bill_id": payment.BillID
            }
        ).scalar_one())

        balance = round(total_amount - already_paid, 2)

        # Do not accept more money than the bill still needs
        if amount > balance + 0.009:
            raise HTTPException(
                status_code=400,
                detail=f"Payment is more than the remaining balance of Rs. {balance:.2f}"
            )

        result = connection.execute(
            text("""
                INSERT INTO Payments
                (
                    BillID,
                    PaymentDate,
                    Amount,
                    PaymentMode
                )
                OUTPUT INSERTED.PaymentID
                VALUES
                (
                    :bill_id,
                    :payment_date,
                    :amount,
                    :payment_mode
                )
            """),
            {
                "bill_id": payment.BillID,
                "payment_date": payment_date.isoformat(),
                "amount": amount,
                "payment_mode": payment.PaymentMode
            }
        )

        payment_id = result.scalar_one()

        total_paid = round(already_paid + amount, 2)
        new_balance = round(max(total_amount - total_paid, 0), 2)
        bill_status = bill.Status

        # Fully paid -> mark the bill as Paid
        if new_balance <= 0.009:

            connection.execute(
                text("""
                    UPDATE Bills
                    SET Status = 'Paid'
                    WHERE BillID = :bill_id
                """),
                {
                    "bill_id": payment.BillID
                }
            )

            bill_status = "Paid"
            new_balance = 0.0

        return {
            "message": "Payment created successfully",
            "PaymentID": payment_id,
            "TotalPaid": total_paid,
            "Balance": new_balance,
            "BillStatus": bill_status
        }


# ============================================================
# SUPPORT TICKETS
# ============================================================

@app.get("/supporttickets", dependencies=ADMIN_ONLY)
def get_support_tickets():

    with engine.connect() as connection:

        result = connection.execute(
            text("""
                SELECT
                    t.TicketID,
                    t.CustomerID,
                    t.Subject,
                    t.Description,
                    t.TicketDate,
                    t.Status,
                    t.Priority,
                    c.FirstName,
                    c.LastName
                FROM SupportTickets t
                LEFT JOIN Customers c ON c.CustomerID = t.CustomerID
                ORDER BY t.TicketID DESC
            """)
        )

        tickets = []

        for row in result:

            tickets.append({
                "TicketID": row.TicketID,
                "CustomerID": row.CustomerID,
                "Subject": row.Subject,
                "Description": row.Description,
                "TicketDate": str(row.TicketDate),
                "Status": row.Status,
                "Priority": row.Priority,
                "CustomerName": full_name(row.FirstName, row.LastName),
                # Predicted by the AI ticket classifier (None if AI is not installed)
                "AICategory": ai_category(row.Subject, row.Description)
            })

        return tickets


@app.post("/supporttickets", dependencies=ADMIN_ONLY)
def create_support_ticket(ticket: SupportTicketCreate):

    ticket.Subject = ticket.Subject.strip()
    ticket.Description = ticket.Description.strip()
    ticket.Status = check_choice(ticket.Status, TICKET_STATUSES, "Status")
    ticket.Priority = check_choice(ticket.Priority, TICKET_PRIORITIES, "Priority")
    ticket_date = check_date(ticket.TicketDate, "Ticket date")

    if not ticket.Subject:
        raise HTTPException(status_code=400, detail="Subject is required")

    with engine.begin() as connection:

        customer = connection.execute(
            text("""
                SELECT CustomerID
                FROM Customers
                WHERE CustomerID = :customer_id
            """),
            {
                "customer_id": ticket.CustomerID
            }
        ).fetchone()

        if customer is None:
            raise HTTPException(
                status_code=404,
                detail="Customer not found"
            )

        result = connection.execute(
            text("""
                INSERT INTO SupportTickets
                (
                    CustomerID,
                    Subject,
                    Description,
                    TicketDate,
                    Status,
                    Priority
                )
                OUTPUT INSERTED.TicketID
                VALUES
                (
                    :customer_id,
                    :subject,
                    :description,
                    :ticket_date,
                    :status,
                    :priority
                )
            """),
            {
                "customer_id": ticket.CustomerID,
                "subject": ticket.Subject,
                "description": ticket.Description,
                "ticket_date": ticket_date.isoformat(),
                "status": ticket.Status,
                "priority": ticket.Priority
            }
        )

        ticket_id = result.scalar_one()

        return {
            "message": "Support ticket created successfully",
            "TicketID": ticket_id
        }


@app.put("/supporttickets/{ticket_id}", dependencies=ADMIN_ONLY)
def update_support_ticket(
    ticket_id: int,
    ticket: SupportTicketUpdate
):

    ticket.Status = check_choice(ticket.Status, TICKET_STATUSES, "Status")
    ticket.Priority = check_choice(ticket.Priority, TICKET_PRIORITIES, "Priority")

    with engine.begin() as connection:

        existing = connection.execute(
            text("""
                SELECT TicketID
                FROM SupportTickets
                WHERE TicketID = :ticket_id
            """),
            {
                "ticket_id": ticket_id
            }
        ).fetchone()

        if existing is None:
            raise HTTPException(
                status_code=404,
                detail="Support ticket not found"
            )

        connection.execute(
            text("""
                UPDATE SupportTickets
                SET
                    Status = :status,
                    Priority = :priority
                WHERE TicketID = :ticket_id
            """),
            {
                "status": ticket.Status,
                "priority": ticket.Priority,
                "ticket_id": ticket_id
            }
        )

        return {
            "message": "Support ticket updated successfully",
            "TicketID": ticket_id
        }


# ============================================================
# DASHBOARD
# ============================================================

@app.get("/dashboard/summary", dependencies=ADMIN_ONLY)
def dashboard_summary():

    with engine.connect() as connection:

        customers = connection.execute(
            text("SELECT COUNT(*) FROM Customers")
        ).scalar_one()

        active_sims = connection.execute(
            text("""
                SELECT COUNT(*)
                FROM SIMCards
                WHERE Status = 'Active'
            """)
        ).scalar_one()

        total_recharges = connection.execute(
            text("""
                SELECT COALESCE(SUM(Amount), 0)
                FROM Recharges
            """)
        ).scalar_one()

        total_billing = connection.execute(
            text("""
                SELECT COALESCE(SUM(TotalAmount), 0)
                FROM Bills
            """)
        ).scalar_one()

        total_payments = connection.execute(
            text("""
                SELECT COALESCE(SUM(Amount), 0)
                FROM Payments
            """)
        ).scalar_one()

        unpaid_bills = connection.execute(
            text("""
                SELECT COUNT(*)
                FROM Bills
                WHERE Status <> 'Paid'
            """)
        ).scalar_one()

        # Money still owed on bills that are not fully paid
        outstanding = connection.execute(
            text(f"""
                SELECT COALESCE(SUM(b.TotalAmount - COALESCE(pay.PaidAmount, 0)), 0)
                FROM Bills b
                LEFT JOIN ({PAID_PER_BILL}) pay ON pay.BillID = b.BillID
                WHERE b.Status <> 'Paid'
            """)
        ).scalar_one()

        # "Open" = still needs work. Resolved and Closed tickets
        # are not counted.
        open_tickets = connection.execute(
            text("""
                SELECT COUNT(*)
                FROM SupportTickets
                WHERE Status IN ('Open', 'In Progress')
            """)
        ).scalar_one()

        return {
            "TotalCustomers": customers,
            "ActiveSIMCards": active_sims,
            "TotalRechargeRevenue": float(total_recharges),
            "TotalBilling": float(total_billing),
            "TotalPayments": float(total_payments),
            "UnpaidBills": unpaid_bills,
            "OutstandingAmount": round(float(outstanding), 2),
            "OpenSupportTickets": open_tickets
        }



# ============================================================
# LOGIN, USER ACCOUNTS (see auth.py)
# ============================================================

app.include_router(auth_router)


# ============================================================
# CUSTOMER PORTAL  -  /me/...
# ------------------------------------------------------------
# A logged-in CUSTOMER can only see and use their own records.
# The customer ID always comes from their login token, never
# from the request, so they cannot look at someone else's data.
# ============================================================

class MyRechargeCreate(BaseModel):
    SIMID: int
    Amount: float
    PaymentMode: str


class MyPaymentCreate(BaseModel):
    BillID: int
    Amount: float
    PaymentMode: str


class MyTicketCreate(BaseModel):
    Subject: str
    Description: str = ""
    Priority: str = "Medium"


def only_mine(records: list, customer_id: int) -> list:
    return [record for record in records if record.get("CustomerID") == customer_id]


def owner_of(table_sql: str, record_id: int):
    """Returns the CustomerID that owns a SIM card or bill (None if not found)."""

    with engine.connect() as connection:
        row = connection.execute(text(table_sql), {"id": record_id}).fetchone()

    return None if row is None else row.CustomerID


@app.get("/me/profile", tags=["Customer portal"])
def my_profile(user: dict = Depends(require_customer)):
    return get_customer(user["CustomerID"])


@app.get("/me/simcards", tags=["Customer portal"])
def my_simcards(user: dict = Depends(require_customer)):
    return only_mine(get_simcards(), user["CustomerID"])


@app.get("/me/recharges", tags=["Customer portal"])
def my_recharges(user: dict = Depends(require_customer)):
    return only_mine(get_recharges(), user["CustomerID"])


@app.get("/me/bills", tags=["Customer portal"])
def my_bills(user: dict = Depends(require_customer)):
    return only_mine(get_bills(), user["CustomerID"])


@app.get("/me/payments", tags=["Customer portal"])
def my_payments(user: dict = Depends(require_customer)):
    return only_mine(get_payments(), user["CustomerID"])


@app.get("/me/supporttickets", tags=["Customer portal"])
def my_tickets(user: dict = Depends(require_customer)):
    return only_mine(get_support_tickets(), user["CustomerID"])


@app.post("/me/recharges", tags=["Customer portal"])
def my_recharge(recharge: MyRechargeCreate, user: dict = Depends(require_customer)):

    owner = owner_of("SELECT CustomerID FROM SIMCards WHERE SIMID = :id", recharge.SIMID)

    if owner != user["CustomerID"]:
        raise HTTPException(status_code=404, detail="SIM card not found")

    return create_recharge(RechargeCreate(
        SIMID=recharge.SIMID,
        RechargeDate=date.today().isoformat(),
        Amount=recharge.Amount,
        PaymentMode=recharge.PaymentMode
    ))


@app.post("/me/payments", tags=["Customer portal"])
def my_payment(payment: MyPaymentCreate, user: dict = Depends(require_customer)):

    owner = owner_of("SELECT CustomerID FROM Bills WHERE BillID = :id", payment.BillID)

    if owner != user["CustomerID"]:
        raise HTTPException(status_code=404, detail="Bill not found")

    return create_payment(PaymentCreate(
        BillID=payment.BillID,
        PaymentDate=date.today().isoformat(),
        Amount=payment.Amount,
        PaymentMode=payment.PaymentMode
    ))


@app.post("/me/supporttickets", tags=["Customer portal"])
def my_new_ticket(ticket: MyTicketCreate, user: dict = Depends(require_customer)):

    return create_support_ticket(SupportTicketCreate(
        CustomerID=user["CustomerID"],
        Subject=ticket.Subject,
        Description=ticket.Description,
        TicketDate=date.today().isoformat(),
        Status="Open",
        Priority=ticket.Priority
    ))


# ============================================================
# DATA USAGE AND CHURN RISK  -  /usage, /churn-risk, /me/usage
# (see usage.py and ai/churn_risk.py)
# ============================================================

DATA_FUNCTIONS = {
    "dashboard_summary": dashboard_summary,
    "get_customers": get_customers,
    "get_simcards": get_simcards,
    "get_plans": get_plans,
    "get_recharges": get_recharges,
    "get_bills": get_bills,
    "get_payments": get_payments,
    "get_support_tickets": get_support_tickets,
}

usage_router = build_usage_router(DATA_FUNCTIONS)
app.include_router(usage_router)


# ============================================================
# AI FEATURES  -  /ai/...   (see the ai/ folder)
# ============================================================

app.include_router(build_ai_router({
    **DATA_FUNCTIONS,
    "churn_report": usage_router.churn_report,
    "usage_summary": usage_router.usage_summary,
}))
