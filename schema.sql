-- Schema for the LabelPrint application database.
-- The app also creates these tables automatically at startup if they are missing
-- (see labelprint/db/history_repository.py::ensure_schema), so running this script
-- by hand is optional.

IF NOT EXISTS (SELECT 1 FROM sys.tables WHERE name = 'PrintHistory')
BEGIN
    CREATE TABLE PrintHistory (
        Id INT IDENTITY PRIMARY KEY,
        AsortymentId INT NOT NULL UNIQUE,
        Symbol NVARCHAR(100) NULL,
        Nazwa NVARCHAR(255) NULL,
        Ean NVARCHAR(50) NULL,
        CenaBrutto DECIMAL(18,2) NOT NULL,
        CenaPorownawcza DECIMAL(18,2) NULL,
        JednostkaSprzedazy NVARCHAR(20) NULL,
        JednostkaPorownawcza NVARCHAR(20) NULL,
        Przelicznik DECIMAL(18,4) NULL,
        LastPrintedAtUtc DATETIME2 NOT NULL,
        LastPrintedBy NVARCHAR(100) NULL
    );
END;

IF NOT EXISTS (SELECT 1 FROM sys.tables WHERE name = 'PrintLog')
BEGIN
    CREATE TABLE PrintLog (
        Id BIGINT IDENTITY PRIMARY KEY,
        TimestampUtc DATETIME2 NOT NULL,
        AsortymentId INT NULL,
        Symbol NVARCHAR(100) NULL,
        Nazwa NVARCHAR(255) NULL,
        CenaBrutto DECIMAL(18,2) NULL,
        Action NVARCHAR(20) NOT NULL,
        Message NVARCHAR(500) NULL,
        UserName NVARCHAR(100) NULL
    );
    CREATE INDEX IX_PrintLog_TimestampUtc ON PrintLog(TimestampUtc DESC);
END;
