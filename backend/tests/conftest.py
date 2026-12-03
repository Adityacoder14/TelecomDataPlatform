"""
Test setup
==========

The automated tests do NOT touch your SQL Server database.
They run the real API code against a small temporary SQLite
database with the same tables and sample rows.

Run them from the backend folder:

    python -m pip install -r requirements-dev.txt
    python -m pytest

(SQLite is used only for testing. SQL Server's "OUTPUT INSERTED.X"
syntax is translated to SQLite's "RETURNING X" below.)
"""

import os
import re
import sqlite3
import sys
import tempfile
from pathlib import Path

import pytest

# ---- Must happen BEFORE the app is imported ----
TEST_DB = Path(tempfile.mkdtemp()) / "telecom_test.db"
os.environ["DATABASE_URL"] = f"sqlite:///{TEST_DB}"
os.environ["SECRET_KEY"] = "test-secret-key-not-for-real-use"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import sqlalchemy                      # noqa: E402
from fastapi.testclient import TestClient   # noqa: E402

import auth                            # noqa: E402
import main                            # noqa: E402
import usage                           # noqa: E402


# Translate SQL Server's OUTPUT INSERTED.<col> to SQLite RETURNING
_original_text = sqlalchemy.text


def _sqlite_text(sql: str):
    match = re.search(r"OUTPUT INSERTED\.(\w+)", sql)
    if match:
        sql = sql.replace(match.group(0), "").rstrip() + f" RETURNING {match.group(1)}"
    return _original_text(sql)


main.text = _sqlite_text
usage.text = _sqlite_text


SCHEMA = """
DROP TABLE IF EXISTS DataUsage;
DROP TABLE IF EXISTS Users;
DROP TABLE IF EXISTS Payments;
DROP TABLE IF EXISTS Bills;
DROP TABLE IF EXISTS Recharges;
DROP TABLE IF EXISTS SupportTickets;
DROP TABLE IF EXISTS SIMCards;
DROP TABLE IF EXISTS Plans;
DROP TABLE IF EXISTS Customers;

CREATE TABLE Customers(
    CustomerID INTEGER PRIMARY KEY, FirstName TEXT, LastName TEXT,
    Phone TEXT UNIQUE, Email TEXT UNIQUE, City TEXT,
    RegistrationDate TEXT DEFAULT CURRENT_DATE);
CREATE TABLE Plans(
    PlanID INTEGER PRIMARY KEY, PlanName TEXT, PlanType TEXT, MonthlyPrice REAL,
    DataAllowanceGB REAL, VoiceMinutes INT, SMSCount INT);
CREATE TABLE SIMCards(
    SIMID INTEGER PRIMARY KEY, SIMNumber TEXT UNIQUE, CustomerID INT, PlanID INT,
    ActivationDate TEXT, Status TEXT);
CREATE TABLE Recharges(
    RechargeID INTEGER PRIMARY KEY, SIMID INT, RechargeDate TEXT, Amount REAL, PaymentMode TEXT);
CREATE TABLE Bills(
    BillID INTEGER PRIMARY KEY, CustomerID INT, SIMID INT, BillDate TEXT, DueDate TEXT,
    BaseAmount REAL,
    GSTAmount REAL GENERATED ALWAYS AS (BaseAmount * 0.18),
    TotalAmount REAL GENERATED ALWAYS AS (BaseAmount * 1.18),
    Status TEXT);
CREATE TABLE Payments(
    PaymentID INTEGER PRIMARY KEY, BillID INT, PaymentDate TEXT, Amount REAL, PaymentMode TEXT);
CREATE TABLE SupportTickets(
    TicketID INTEGER PRIMARY KEY, CustomerID INT, Subject TEXT, Description TEXT,
    TicketDate TEXT, Status TEXT, Priority TEXT);

INSERT INTO Customers VALUES
    (1, 'Aditya', 'Pawale', '9000000001', 'aditya@example.com', 'Pune', '2026-01-01'),
    (2, 'Neha', 'Kulkarni', '9000000002', 'neha@example.com', 'Mumbai', '2026-01-02'),
    (3, 'Rahul', 'Mehta', '9000000003', 'rahul@example.com', 'Nashik', '2026-01-03');
INSERT INTO Plans VALUES (1, 'Smart 199', 'Prepaid', 199, 1.5, 1000, 100);
INSERT INTO SIMCards VALUES
    (1, 'SIM001', 1, 1, '2026-01-05', 'Active'),
    (2, 'SIM002', 2, 1, '2026-01-06', 'Suspended'),
    (3, 'SIM003', 2, 1, '2026-01-07', 'Active');
INSERT INTO Recharges VALUES (1, 1, '2026-02-01', 299, 'UPI');
INSERT INTO Bills (BillID, CustomerID, SIMID, BillDate, DueDate, BaseAmount, Status) VALUES
    (1, 1, 1, '2026-02-01', '2026-02-15', 100, 'Paid'),
    (2, 2, 2, '2026-02-01', '2026-02-15', 200, 'Unpaid');
INSERT INTO Payments VALUES (1, 1, '2026-02-10', 118, 'Card');
INSERT INTO SupportTickets VALUES
    (1, 1, 'No signal', 'x', '2026-03-01', 'Open', 'High'),
    (2, 2, 'Bill query', 'x', '2026-03-02', 'In Progress', 'Low'),
    (3, 2, 'Fixed issue', 'x', '2026-03-03', 'Resolved', 'Low');
"""


@pytest.fixture()
def client():
    """A fresh database and API client for every test."""

    main.engine.dispose()

    with sqlite3.connect(TEST_DB) as db:
        db.executescript(SCHEMA)

    auth._users_table_ready = False
    usage._usage_table_ready = False
    auth.reset_login_attempts()

    return TestClient(main.app, raise_server_exceptions=False)


ADMIN = {"Username": "admin", "Password": "AdminPass123"}
CUSTOMER = {"Username": "neha", "Password": "NehaPass123"}


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def admin_headers(client):
    """Creates the first admin and returns its login headers."""

    response = client.post("/auth/setup", json=ADMIN)
    assert response.status_code == 200, response.text
    return bearer(response.json()["token"])


@pytest.fixture()
def customer_headers(client, admin_headers):
    """Creates a login for customer #2 (Neha) and returns its headers."""

    response = client.post(
        "/users",
        json={**CUSTOMER, "Role": "Customer", "CustomerID": 2},
        headers=admin_headers
    )
    assert response.status_code == 200, response.text

    login = client.post("/auth/login", json=CUSTOMER)
    assert login.status_code == 200, login.text
    return bearer(login.json()["token"])
