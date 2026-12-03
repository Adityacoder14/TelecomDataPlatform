/*
    Telecom Management System - SQL Server login for Docker / AWS
    -------------------------------------------------------------
    Why: inside Docker the app runs on Linux, where Windows
    Authentication cannot be used. It needs a SQL Server login
    (username + password) instead.

    Run this in SSMS while connected with your normal Windows login.
    BEFORE running: replace CHANGE_THIS_PASSWORD with a strong password
    and put the same password in the .env file.

    Least privilege: the login can only read and write data in
    TelecomManagementSystem. It cannot change tables or other databases.
*/

USE master;
GO

IF NOT EXISTS (SELECT 1 FROM sys.server_principals WHERE name = 'tms_app')
    CREATE LOGIN tms_app
        WITH PASSWORD = 'CHANGE_THIS_PASSWORD',
             CHECK_POLICY = ON,
             DEFAULT_DATABASE = TelecomManagementSystem;
GO

USE TelecomManagementSystem;
GO

IF NOT EXISTS (SELECT 1 FROM sys.database_principals WHERE name = 'tms_app')
    CREATE USER tms_app FOR LOGIN tms_app;
GO

ALTER ROLE db_datareader ADD MEMBER tms_app;
ALTER ROLE db_datawriter ADD MEMBER tms_app;
GO

PRINT 'Login tms_app is ready (read + write data only).';
GO

/* To remove it later:
   USE TelecomManagementSystem; DROP USER tms_app;
   USE master; DROP LOGIN tms_app;
*/
