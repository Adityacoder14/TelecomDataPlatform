/*
    Telecom Management System - Users table (login accounts)
    ---------------------------------------------------------
    The API creates this table AUTOMATICALLY the first time it starts,
    so you do NOT have to run this script. It is here so you can see
    exactly what is created, or run it yourself in SSMS if you prefer.

    - Adds ONE new table. No existing table or data is changed.
    - Safe to run more than once (it checks if the table exists first).
    - Passwords are never stored - only a PBKDF2-SHA256 hash.
*/

USE TelecomManagementSystem;
GO

IF OBJECT_ID('dbo.Users', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.Users
    (
        UserID       INT IDENTITY(1, 1) NOT NULL PRIMARY KEY,
        Username     NVARCHAR(50)  NOT NULL,
        PasswordHash NVARCHAR(255) NOT NULL,
        Role         NVARCHAR(20)  NOT NULL,
        CustomerID   INT NULL,
        CreatedAt    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,

        CONSTRAINT UQ_Users_Username   UNIQUE (Username),
        CONSTRAINT CK_Users_Role       CHECK (Role IN ('Admin', 'Customer')),
        CONSTRAINT FK_Users_Customers  FOREIGN KEY (CustomerID) REFERENCES dbo.Customers (CustomerID)
    );

    PRINT 'Users table created.';
END
ELSE
BEGIN
    PRINT 'Users table already exists - nothing changed.';
END
GO

-- See who can log in (password hashes are not shown):
-- SELECT UserID, Username, Role, CustomerID, CreatedAt FROM dbo.Users;
