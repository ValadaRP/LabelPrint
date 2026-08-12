"""pyodbc connection helpers for both SQL Server databases used by the app."""
from __future__ import annotations

from typing import Optional, Tuple

import pyodbc

from labelprint.config.settings import DbConnectionSettings


def build_connection_string(settings: DbConnectionSettings, password: Optional[str]) -> str:
    parts = [
        f"DRIVER={{{settings.driver}}}",
        f"SERVER={settings.server}",
        f"DATABASE={settings.database}",
        "TrustServerCertificate=yes",
    ]
    if settings.auth_type == "sql":
        parts.append(f"UID={settings.username}")
        parts.append(f"PWD={password or ''}")
    else:
        parts.append("Trusted_Connection=yes")
    return ";".join(parts) + ";"


def connect(settings: DbConnectionSettings, password: Optional[str], timeout_s: int = 5) -> pyodbc.Connection:
    conn_str = build_connection_string(settings, password)
    return pyodbc.connect(conn_str, timeout=timeout_s)


def test_connection(settings: DbConnectionSettings, password: Optional[str]) -> Tuple[bool, str]:
    if not settings.is_configured():
        return False, "Uzupełnij serwer, bazę danych i (dla auth SQL) login."
    try:
        conn = connect(settings, password, timeout_s=5)
        conn.close()
        return True, "Połączenie udane."
    except pyodbc.Error as exc:
        return False, f"Błąd połączenia: {exc}"
