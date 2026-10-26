"""Access to the LabelPrint application database: price-print history and logs.

Mirrors schema.sql (kept in sync manually) so the app can self-provision its schema
on first run without requiring the user to run a script by hand.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Dict, Iterable, List, Optional

import pyodbc

from labelprint.db.source_repository import Product, _escape_sql_literal

_ENSURE_SCHEMA_SQL = """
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
"""

ACTION_PRINTED = "Printed"
ACTION_SKIPPED = "Skipped"
ACTION_ERROR = "Error"


@dataclass
class PrintHistoryRecord:
    asortyment_id: int
    cena_brutto: float
    cena_porownawcza: Optional[float]
    last_printed_at_utc: datetime
    last_printed_by: Optional[str]


@dataclass
class LogEntry:
    id: int
    timestamp_utc: datetime
    asortyment_id: Optional[int]
    symbol: Optional[str]
    nazwa: Optional[str]
    cena_brutto: Optional[float]
    action: str
    message: Optional[str]
    user_name: Optional[str]


class HistoryRepository:
    def __init__(self, connection: pyodbc.Connection):
        self._conn = connection

    def ensure_schema(self) -> None:
        cursor = self._conn.cursor()
        cursor.execute(_ENSURE_SCHEMA_SQL)
        self._conn.commit()

    def get_history_map(self, asortyment_ids: Iterable[int]) -> Dict[int, PrintHistoryRecord]:
        # Ids are inlined as literals (they're plain ints, so this is injection-safe)
        # instead of a dynamically-sized "?" list -- ODBC Driver 17 has been observed to
        # mis-prepare statements with a runtime-varying number of "?" markers and report
        # "COUNT field incorrect or syntax error" (SQLSTATE 07002) even when the count
        # matches exactly. See the identical workaround in source_repository.py.
        ids = [int(i) for i in asortyment_ids]
        if not ids:
            return {}
        id_list = ",".join(str(i) for i in ids)
        cursor = self._conn.cursor()
        cursor.execute(
            f"""
            SELECT AsortymentId, CenaBrutto, CenaPorownawcza, LastPrintedAtUtc, LastPrintedBy
            FROM PrintHistory
            WHERE AsortymentId IN ({id_list})
            """
        )
        result: Dict[int, PrintHistoryRecord] = {}
        for row in cursor.fetchall():
            result[row.AsortymentId] = PrintHistoryRecord(
                asortyment_id=row.AsortymentId,
                cena_brutto=float(row.CenaBrutto),
                cena_porownawcza=float(row.CenaPorownawcza) if row.CenaPorownawcza is not None else None,
                last_printed_at_utc=row.LastPrintedAtUtc,
                last_printed_by=row.LastPrintedBy,
            )
        return result

    def has_price_changed(self, product: Product) -> bool:
        history = self.get_history_map([product.asortyment_id])
        record = history.get(product.asortyment_id)
        if record is None:
            return True
        return round(record.cena_brutto, 2) != round(product.cena_brutto, 2)

    def upsert_print_history(self, product: Product, printed_by: str) -> None:
        now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
        cursor = self._conn.cursor()
        cursor.execute(
            """
            UPDATE PrintHistory
            SET Symbol = ?, Nazwa = ?, Ean = ?, CenaBrutto = ?, CenaPorownawcza = ?,
                JednostkaSprzedazy = ?, JednostkaPorownawcza = ?, Przelicznik = ?,
                LastPrintedAtUtc = ?, LastPrintedBy = ?
            WHERE AsortymentId = ?
            """,
            product.symbol, product.nazwa, product.kod_kreskowy, product.cena_brutto,
            product.cena_porownawcza, product.jednostka_sprzedazy, product.jednostka_porownawcza,
            product.przelicznik, now_utc, printed_by, product.asortyment_id,
        )
        if cursor.rowcount == 0:
            cursor.execute(
                """
                INSERT INTO PrintHistory
                    (AsortymentId, Symbol, Nazwa, Ean, CenaBrutto, CenaPorownawcza,
                     JednostkaSprzedazy, JednostkaPorownawcza, Przelicznik,
                     LastPrintedAtUtc, LastPrintedBy)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                product.asortyment_id, product.symbol, product.nazwa, product.kod_kreskowy,
                product.cena_brutto, product.cena_porownawcza, product.jednostka_sprzedazy,
                product.jednostka_porownawcza, product.przelicznik, now_utc, printed_by,
            )
        self._conn.commit()

    def insert_log(
        self,
        action: str,
        user_name: str,
        product: Optional[Product] = None,
        message: str = "",
    ) -> None:
        now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
        cursor = self._conn.cursor()
        cursor.execute(
            """
            INSERT INTO PrintLog
                (TimestampUtc, AsortymentId, Symbol, Nazwa, CenaBrutto, Action, Message, UserName)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            now_utc,
            product.asortyment_id if product else None,
            product.symbol if product else None,
            product.nazwa if product else None,
            product.cena_brutto if product else None,
            action,
            message,
            user_name,
        )
        self._conn.commit()

    def get_logs(
        self,
        date_from: Optional[datetime] = None,
        date_to: Optional[datetime] = None,
        action_filter: Optional[str] = None,
        limit: int = 500,
    ) -> List[LogEntry]:
        # Values inlined as escaped literals rather than "?" params -- see the note in
        # get_history_map() above for why.
        conditions = []
        if date_from is not None:
            conditions.append(f"TimestampUtc >= '{date_from.strftime('%Y-%m-%d %H:%M:%S')}'")
        if date_to is not None:
            conditions.append(f"TimestampUtc <= '{date_to.strftime('%Y-%m-%d %H:%M:%S')}'")
        if action_filter:
            conditions.append(f"Action = '{_escape_sql_literal(action_filter)}'")
        where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""
        cursor = self._conn.cursor()
        cursor.execute(
            f"""
            SELECT TOP ({int(limit)}) Id, TimestampUtc, AsortymentId, Symbol, Nazwa, CenaBrutto,
                   Action, Message, UserName
            FROM PrintLog
            {where_clause}
            ORDER BY TimestampUtc DESC
            """
        )
        return [
            LogEntry(
                id=row.Id,
                timestamp_utc=row.TimestampUtc,
                asortyment_id=row.AsortymentId,
                symbol=row.Symbol,
                nazwa=row.Nazwa,
                cena_brutto=float(row.CenaBrutto) if row.CenaBrutto is not None else None,
                action=row.Action,
                message=row.Message,
                user_name=row.UserName,
            )
            for row in cursor.fetchall()
        ]
