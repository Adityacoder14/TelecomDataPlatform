import os

from sqlalchemy import create_engine

# Same connection string as before (Windows Authentication, local SQL Server).
# You can override it later with an environment variable called DATABASE_URL
# (needed for Docker/AWS) without editing this file.
DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "mssql+pyodbc://localhost/TelecomManagementSystem"
    "?driver=ODBC+Driver+18+for+SQL+Server"
    "&trusted_connection=yes"
    "&TrustServerCertificate=yes"
)

# pool_pre_ping=True: before reusing a pooled connection, check it is still
# alive. Prevents errors after SQL Server restarts while the API keeps running.
engine = create_engine(DATABASE_URL, pool_pre_ping=True)

# Note: this does NOT connect yet. The first real connection happens on the
# first request. Open http://127.0.0.1:8001/health to test the database.
print("Database engine configured")
