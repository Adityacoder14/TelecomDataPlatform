/*
    Telecom Management System - DataUsage table (daily usage per SIM card)
    -----------------------------------------------------------------------
    The API creates this table AUTOMATICALLY when it starts, so you do NOT
    have to run this script. It is here so you can see exactly what is
    created, or run it yourself in SSMS if you prefer.

    - Adds ONE new table. No existing table or data is changed.
    - Safe to run more than once (it checks if the table exists first).
    - One row = one SIM card on one day (data in MB, call minutes, SMS).
    - Source = 'Manual' (typed in) or 'Demo' (sample data from the
      "Generate sample data" button). Demo rows can be removed with
      the "Remove sample data" button, or:
          DELETE FROM dbo.DataUsage WHERE Source = 'Demo';
*/

USE TelecomManagementSystem;
GO

IF OBJECT_ID('dbo.DataUsage', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.DataUsage
    (
        UsageID      INT IDENTITY(1, 1) NOT NULL PRIMARY KEY,
        SIMID        INT           NOT NULL,
        UsageDate    DATE          NOT NULL,
        DataUsedMB   DECIMAL(10,2) NOT NULL DEFAULT 0,
        VoiceMinutes INT           NOT NULL DEFAULT 0,
        SMSCount     INT           NOT NULL DEFAULT 0,
        Source       NVARCHAR(10)  NOT NULL DEFAULT 'Manual',

        CONSTRAINT UQ_DataUsage_SIM_Date     UNIQUE (SIMID, UsageDate),
        CONSTRAINT CK_DataUsage_NotNegative  CHECK (DataUsedMB >= 0 AND VoiceMinutes >= 0 AND SMSCount >= 0),
        CONSTRAINT CK_DataUsage_Source       CHECK (Source IN ('Manual', 'Demo')),
        CONSTRAINT FK_DataUsage_SIMCards     FOREIGN KEY (SIMID) REFERENCES dbo.SIMCards (SIMID)
    );

    PRINT 'DataUsage table created.';
END
ELSE
BEGIN
    PRINT 'DataUsage table already exists - nothing changed.';
END
GO

-- Usage per SIM in the last 30 days:
-- SELECT SIMID, SUM(DataUsedMB) / 1024 AS DataGB, SUM(VoiceMinutes) AS Minutes, SUM(SMSCount) AS SMS
-- FROM dbo.DataUsage
-- WHERE UsageDate >= DATEADD(DAY, -29, CAST(GETDATE() AS DATE))
-- GROUP BY SIMID;
