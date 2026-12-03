"""
AUTHENTICATION AND USER ACCOUNTS
================================

How login works (simple version):

1. A user sends their username + password to POST /auth/login.
2. The password is checked against a HASH stored in the Users table.
   (We never store real passwords - only a one-way scrambled version.)
3. If it matches, the API returns a TOKEN: a small signed text that says
   "this is user #5, role Admin, valid until 6 pm".
4. The browser sends that token with every request:
       Authorization: Bearer <token>
5. Each protected endpoint checks the token and the user's role.

Roles:
- Admin    -> manages everything (all existing pages)
- Customer -> sees and uses only their own SIMs, bills, recharges,
              payments and tickets (the /me/... endpoints)

Only Python's standard library is used here (no extra installs).
"""

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import time
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel
from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    MetaData,
    Table,
    Unicode,
    UniqueConstraint,
    delete,
    func,
    insert,
    select,
    text,
    update,
)

from database import engine


logger = logging.getLogger("telecom_api.auth")


# ============================================================
# SETTINGS
# ============================================================

# How long a login lasts before the user must sign in again
TOKEN_LIFETIME_SECONDS = 8 * 60 * 60          # 8 hours

# Password hashing strength (higher = slower to crack)
PBKDF2_ITERATIONS = 260_000

# Too many wrong passwords -> account is locked for a while
MAX_FAILED_LOGINS = 5
LOCKOUT_SECONDS = 5 * 60                       # 5 minutes

MIN_PASSWORD_LENGTH = 8
USERNAME_PATTERN = re.compile(r"^[a-z0-9._-]{3,50}$")

ROLES = ("Admin", "Customer")


def _load_secret_key() -> bytes:
    """
    The secret key signs login tokens. Anyone who knows it could
    create fake tokens, so it must stay private.

    1. Uses the SECRET_KEY environment variable if it is set.
    2. Otherwise creates a random key once and saves it in
       backend/.secret_key (this file must NOT be shared or committed).
    """

    from_env = os.getenv("SECRET_KEY")
    if from_env:
        return from_env.encode()

    key_file = Path(__file__).with_name(".secret_key")

    if key_file.exists():
        return key_file.read_text(encoding="utf-8").strip().encode()

    new_key = secrets.token_urlsafe(48)
    key_file.write_text(new_key, encoding="utf-8")
    logger.info("Created a new secret key in %s", key_file.name)
    return new_key.encode()


SECRET_KEY = _load_secret_key()


# ============================================================
# USERS TABLE
# ------------------------------------------------------------
# A NEW table. No existing table is changed. It is created
# automatically the first time it is needed (same as running
# database/create_users_table.sql in SSMS).
# ============================================================

metadata = MetaData()

# Only used so the foreign key below knows what it points to.
# This does NOT create or change the Customers table.
Table(
    "Customers",
    metadata,
    Column("CustomerID", Integer, primary_key=True),
)

users_table = Table(
    "Users",
    metadata,
    Column("UserID", Integer, primary_key=True, autoincrement=True),
    Column("Username", Unicode(50), nullable=False),
    Column("PasswordHash", Unicode(255), nullable=False),
    Column("Role", Unicode(20), nullable=False),
    Column(
        "CustomerID",
        Integer,
        ForeignKey("Customers.CustomerID", name="FK_Users_Customers"),
        nullable=True
    ),
    Column("CreatedAt", DateTime, nullable=False, server_default=func.current_timestamp()),
    UniqueConstraint("Username", name="UQ_Users_Username"),
    CheckConstraint("Role IN ('Admin', 'Customer')", name="CK_Users_Role"),
)

_users_table_ready = False


def ensure_users_table() -> None:
    """Creates the Users table if it does not exist yet."""

    global _users_table_ready

    if _users_table_ready:
        return

    metadata.create_all(engine, tables=[users_table], checkfirst=True)
    _users_table_ready = True


# ============================================================
# PASSWORD HASHING
# ------------------------------------------------------------
# Stored format:  pbkdf2_sha256$<iterations>$<salt>$<hash>
# A random "salt" makes two identical passwords hash differently.
# ============================================================

def _b64encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _b64decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def hash_password(password: str) -> str:

    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, PBKDF2_ITERATIONS)

    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${_b64encode(salt)}${_b64encode(digest)}"


def verify_password(password: str, stored_hash: str) -> bool:

    try:
        algorithm, iterations, salt, expected = stored_hash.split("$")
        if algorithm != "pbkdf2_sha256":
            return False

        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode(), _b64decode(salt), int(iterations)
        )

    except (ValueError, TypeError):
        return False

    # compare_digest takes the same time whether the first or last
    # character differs, so attackers learn nothing from timing.
    return hmac.compare_digest(digest, _b64decode(expected))


# ============================================================
# LOGIN TOKENS
# ------------------------------------------------------------
# Format:  <data>.<signature>
# The signature proves the data was created by this server and
# was not changed. Changing even one character breaks it.
# ============================================================

def _sign(data: str) -> str:
    return _b64encode(hmac.new(SECRET_KEY, data.encode(), hashlib.sha256).digest())


def create_token(user_id: int, role: str) -> str:

    payload = {
        "sub": user_id,
        "role": role,
        "exp": int(time.time()) + TOKEN_LIFETIME_SECONDS
    }

    data = _b64encode(json.dumps(payload, separators=(",", ":")).encode())
    return f"{data}.{_sign(data)}"


def read_token(token: str):
    """Returns the token's data, or None if it is fake or expired."""

    try:
        data, signature = token.split(".")
    except ValueError:
        return None

    if not hmac.compare_digest(signature, _sign(data)):
        return None

    try:
        payload = json.loads(_b64decode(data))
    except ValueError:
        return None

    if not isinstance(payload, dict) or payload.get("exp", 0) < time.time():
        return None

    return payload


# ============================================================
# WHO IS CALLING? (used by every protected endpoint)
# ============================================================

# HTTPBearer also adds an "Authorize" button to /docs
bearer_scheme = HTTPBearer(auto_error=False)


def _user_to_dict(row) -> dict:
    return {
        "UserID": row.UserID,
        "Username": row.Username,
        "Role": row.Role,
        "CustomerID": row.CustomerID
    }


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme)
) -> dict:

    if credentials is None or not credentials.credentials:
        raise HTTPException(
            status_code=401,
            detail="Please log in first",
            headers={"WWW-Authenticate": "Bearer"}
        )

    payload = read_token(credentials.credentials)

    if payload is None:
        raise HTTPException(
            status_code=401,
            detail="Your session has expired. Please log in again.",
            headers={"WWW-Authenticate": "Bearer"}
        )

    ensure_users_table()

    # Look the user up every time, so a deleted account or a
    # changed role takes effect immediately.
    with engine.connect() as connection:
        row = connection.execute(
            select(
                users_table.c.UserID,
                users_table.c.Username,
                users_table.c.Role,
                users_table.c.CustomerID
            ).where(users_table.c.UserID == payload.get("sub"))
        ).fetchone()

    if row is None:
        raise HTTPException(
            status_code=401,
            detail="This account no longer exists. Please log in again.",
            headers={"WWW-Authenticate": "Bearer"}
        )

    return _user_to_dict(row)


def require_admin(user: dict = Depends(get_current_user)) -> dict:

    if user["Role"] != "Admin":
        raise HTTPException(status_code=403, detail="Only administrators can do this")

    return user


def require_customer(user: dict = Depends(get_current_user)) -> dict:

    if user["Role"] != "Customer" or user["CustomerID"] is None:
        raise HTTPException(status_code=403, detail="This is only available to customer accounts")

    return user


# Shortcuts for route decorators, e.g. @app.get("/x", dependencies=ADMIN_ONLY)
ADMIN_ONLY = [Depends(require_admin)]
LOGGED_IN = [Depends(get_current_user)]


# ============================================================
# INPUT CHECKS
# ============================================================

def clean_username(username: str) -> str:
    """Usernames are stored in lower case so 'Aditya' and 'aditya' are the same."""

    username = (username or "").strip().lower()

    if not USERNAME_PATTERN.match(username):
        raise HTTPException(
            status_code=400,
            detail="Username must be 3-50 characters: letters, numbers, dot, dash or underscore"
        )

    return username


def check_password_strength(password: str) -> None:

    if len(password or "") < MIN_PASSWORD_LENGTH:
        raise HTTPException(
            status_code=400,
            detail=f"Password must be at least {MIN_PASSWORD_LENGTH} characters"
        )

    if password.strip() != password:
        raise HTTPException(status_code=400, detail="Password cannot start or end with a space")


# ============================================================
# WRONG-PASSWORD LOCKOUT (kept in memory)
# ============================================================

_failed_logins: dict[str, tuple[int, float]] = {}


def _seconds_locked(username: str) -> int:

    count, first_failure = _failed_logins.get(username, (0, 0.0))

    if count < MAX_FAILED_LOGINS:
        return 0

    remaining = int(first_failure + LOCKOUT_SECONDS - time.time())

    if remaining <= 0:
        _failed_logins.pop(username, None)
        return 0

    return remaining


def _record_failed_login(username: str) -> None:

    count, first_failure = _failed_logins.get(username, (0, time.time()))

    if time.time() - first_failure > LOCKOUT_SECONDS:
        count, first_failure = 0, time.time()

    _failed_logins[username] = (count + 1, first_failure)


def reset_login_attempts() -> None:
    """Used by the automated tests."""
    _failed_logins.clear()


# ============================================================
# REQUEST MODELS
# ============================================================

class LoginRequest(BaseModel):
    Username: str
    Password: str


class ChangePasswordRequest(BaseModel):
    CurrentPassword: str
    NewPassword: str


class UserCreate(BaseModel):
    Username: str
    Password: str
    Role: str
    CustomerID: int | None = None


class PasswordReset(BaseModel):
    NewPassword: str


# ============================================================
# HELPERS
# ============================================================

def _count_users(connection, role: str | None = None) -> int:

    query = select(func.count()).select_from(users_table)

    if role:
        query = query.where(users_table.c.Role == role)

    return connection.execute(query).scalar_one()


def _new_id(result) -> int:
    """The UserID that SQL Server just generated for an INSERT."""

    key = result.inserted_primary_key

    if not key or key[0] is None:
        raise HTTPException(status_code=500, detail="Could not read the new user's ID")

    return int(key[0])


def _session_response(user: dict) -> dict:
    """What the browser receives after logging in."""

    return {
        "token": create_token(user["UserID"], user["Role"]),
        "expiresIn": TOKEN_LIFETIME_SECONDS,
        "user": user
    }


def _customer_name(connection, customer_id) -> str:

    if customer_id is None:
        return ""

    row = connection.execute(
        text("SELECT FirstName, LastName FROM Customers WHERE CustomerID = :id"),
        {"id": customer_id}
    ).fetchone()

    if row is None:
        return ""

    return " ".join(part for part in (row.FirstName, row.LastName) if part)


# ============================================================
# ROUTES
# ============================================================

router = APIRouter()


@router.get("/auth/status", tags=["Authentication"])
def auth_status():
    """Tells the login page whether the first admin account still has to be created."""

    ensure_users_table()

    with engine.connect() as connection:
        needs_setup = _count_users(connection) == 0

    return {"needsSetup": needs_setup}


@router.post("/auth/setup", tags=["Authentication"])
def create_first_admin(request: LoginRequest):
    """Creates the FIRST administrator. Only works while there are no users at all."""

    ensure_users_table()

    username = clean_username(request.Username)
    check_password_strength(request.Password)

    with engine.begin() as connection:

        if _count_users(connection) > 0:
            raise HTTPException(
                status_code=409,
                detail="Setup is already complete. Please log in."
            )

        result = connection.execute(
            insert(users_table).values(
                Username=username,
                PasswordHash=hash_password(request.Password),
                Role="Admin",
                CustomerID=None
            )
        )

        user_id = _new_id(result)

    logger.info("First administrator account created: %s", username)

    return _session_response({
        "UserID": user_id,
        "Username": username,
        "Role": "Admin",
        "CustomerID": None
    })


@router.post("/auth/login", tags=["Authentication"])
def login(request: LoginRequest):

    ensure_users_table()

    username = (request.Username or "").strip().lower()

    locked_for = _seconds_locked(username)

    if locked_for:
        raise HTTPException(
            status_code=429,
            detail=f"Too many wrong passwords. Try again in {max(1, round(locked_for / 60))} minute(s)."
        )

    with engine.connect() as connection:
        row = connection.execute(
            select(users_table).where(users_table.c.Username == username)
        ).fetchone()

    if row is None or not verify_password(request.Password or "", row.PasswordHash):

        _record_failed_login(username)

        # Never log the password itself
        logger.warning("Failed login for username '%s'", username)

        # Same message whether the username or the password was wrong,
        # so attackers can't discover which usernames exist.
        raise HTTPException(status_code=401, detail="Wrong username or password")

    _failed_logins.pop(username, None)
    logger.info("User '%s' logged in (%s)", username, row.Role)

    return _session_response(_user_to_dict(row))


@router.get("/auth/me", tags=["Authentication"])
def who_am_i(user: dict = Depends(get_current_user)):

    with engine.connect() as connection:
        name = _customer_name(connection, user["CustomerID"])

    return {**user, "CustomerName": name}


@router.post("/auth/change-password", tags=["Authentication"])
def change_my_password(request: ChangePasswordRequest, user: dict = Depends(get_current_user)):

    check_password_strength(request.NewPassword)

    with engine.begin() as connection:

        stored_hash = connection.execute(
            select(users_table.c.PasswordHash).where(users_table.c.UserID == user["UserID"])
        ).scalar_one()

        if not verify_password(request.CurrentPassword or "", stored_hash):
            raise HTTPException(status_code=400, detail="Current password is wrong")

        if request.CurrentPassword == request.NewPassword:
            raise HTTPException(status_code=400, detail="New password must be different from the current one")

        connection.execute(
            update(users_table)
            .where(users_table.c.UserID == user["UserID"])
            .values(PasswordHash=hash_password(request.NewPassword))
        )

    logger.info("User '%s' changed their password", user["Username"])

    return {"message": "Password changed successfully"}


# ---------------- User management (admin only) ----------------

@router.get("/users", tags=["Users"], dependencies=ADMIN_ONLY)
def list_users():

    ensure_users_table()

    with engine.connect() as connection:

        result = connection.execute(
            text("""
                SELECT
                    u.UserID,
                    u.Username,
                    u.Role,
                    u.CustomerID,
                    u.CreatedAt,
                    c.FirstName,
                    c.LastName
                FROM Users u
                LEFT JOIN Customers c ON c.CustomerID = u.CustomerID
                ORDER BY u.UserID
            """)
        )

        users = []

        for row in result:

            users.append({
                "UserID": row.UserID,
                "Username": row.Username,
                "Role": row.Role,
                "CustomerID": row.CustomerID,
                "CustomerName": " ".join(p for p in (row.FirstName, row.LastName) if p),
                "CreatedAt": str(row.CreatedAt)[:16]
            })

        return users


@router.post("/users", tags=["Users"], dependencies=ADMIN_ONLY)
def create_user(new_user: UserCreate):

    ensure_users_table()

    username = clean_username(new_user.Username)
    check_password_strength(new_user.Password)

    role = (new_user.Role or "").strip()

    if role not in ROLES:
        raise HTTPException(status_code=400, detail="Role must be Admin or Customer")

    customer_id = new_user.CustomerID if role == "Customer" else None

    if role == "Customer" and customer_id is None:
        raise HTTPException(status_code=400, detail="Choose which customer this login belongs to")

    with engine.begin() as connection:

        taken = connection.execute(
            select(users_table.c.UserID).where(users_table.c.Username == username)
        ).fetchone()

        if taken:
            raise HTTPException(status_code=409, detail="Username is already taken")

        if customer_id is not None:

            customer = connection.execute(
                text("SELECT CustomerID FROM Customers WHERE CustomerID = :id"),
                {"id": customer_id}
            ).fetchone()

            if customer is None:
                raise HTTPException(status_code=404, detail="Customer not found")

            existing_login = connection.execute(
                select(users_table.c.Username).where(users_table.c.CustomerID == customer_id)
            ).fetchone()

            if existing_login:
                raise HTTPException(
                    status_code=409,
                    detail=f"This customer already has a login ({existing_login.Username})"
                )

        result = connection.execute(
            insert(users_table).values(
                Username=username,
                PasswordHash=hash_password(new_user.Password),
                Role=role,
                CustomerID=customer_id
            )
        )

        user_id = _new_id(result)

    logger.info("User '%s' created with role %s", username, role)

    return {
        "message": "User created successfully",
        "UserID": user_id,
        "Username": username
    }


@router.put("/users/{user_id}/password", tags=["Users"], dependencies=ADMIN_ONLY)
def reset_user_password(user_id: int, request: PasswordReset):

    check_password_strength(request.NewPassword)

    with engine.begin() as connection:

        result = connection.execute(
            update(users_table)
            .where(users_table.c.UserID == user_id)
            .values(PasswordHash=hash_password(request.NewPassword))
        )

        if result.rowcount == 0:
            raise HTTPException(status_code=404, detail="User not found")

    return {"message": "Password reset successfully", "UserID": user_id}


@router.delete("/users/{user_id}", tags=["Users"])
def delete_user(user_id: int, admin: dict = Depends(require_admin)):

    if user_id == admin["UserID"]:
        raise HTTPException(status_code=400, detail="You cannot delete your own account")

    with engine.begin() as connection:

        row = connection.execute(
            select(users_table.c.Role).where(users_table.c.UserID == user_id)
        ).fetchone()

        if row is None:
            raise HTTPException(status_code=404, detail="User not found")

        if row.Role == "Admin" and _count_users(connection, "Admin") <= 1:
            raise HTTPException(status_code=400, detail="You cannot delete the last administrator")

        connection.execute(delete(users_table).where(users_table.c.UserID == user_id))

    return {"message": "User deleted successfully"}
