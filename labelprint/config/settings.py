"""Application configuration: non-secret settings in a local JSON file,
DB passwords in the Windows Credential Locker via `keyring`.
"""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional

import keyring

CONFIG_DIR = Path(os.getenv("APPDATA", str(Path.home()))) / "LabelPrint"
CONFIG_PATH = CONFIG_DIR / "config.json"

KEYRING_SERVICE_SOURCE_DB = "LabelPrint:SourceDB"
KEYRING_SERVICE_HISTORY_DB = "LabelPrint:HistoryDB"


@dataclass
class DbConnectionSettings:
    server: str = ""
    database: str = ""
    auth_type: str = "windows"  # "windows" or "sql"
    username: str = ""
    driver: str = "ODBC Driver 17 for SQL Server"

    def is_configured(self) -> bool:
        if not self.server or not self.database:
            return False
        if self.auth_type == "sql" and not self.username:
            return False
        return True


@dataclass
class PrinterSettings:
    ip: str = ""
    port: int = 9100
    dpi: int = 300
    width_mm: float = 100.0
    height_mm: float = 45.72  # ~LL540 @ 300dpi, dokładny wymiar referencyjnej etykiety
    timeout_s: float = 5.0
    cutter_enabled: bool = True
    darkness: int = 20  # ZPL ~SD scale: 0 (najjaśniej) - 30 (najciemniej)

    def is_configured(self) -> bool:
        return bool(self.ip)


@dataclass
class AppSettings:
    source_db: DbConnectionSettings = field(default_factory=DbConnectionSettings)
    history_db: DbConnectionSettings = field(default_factory=DbConnectionSettings)
    printer: PrinterSettings = field(default_factory=PrinterSettings)
    cennik_tytul: str = "Cena1"
    max_results: int = 200  # maksymalna liczba produktów na liście; 0 = bez limitu


def load_settings() -> AppSettings:
    if not CONFIG_PATH.exists():
        return AppSettings()
    try:
        raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return AppSettings()
    return AppSettings(
        source_db=DbConnectionSettings(**raw.get("source_db", {})),
        history_db=DbConnectionSettings(**raw.get("history_db", {})),
        printer=PrinterSettings(**raw.get("printer", {})),
        cennik_tytul=raw.get("cennik_tytul", "Cena1"),
        max_results=raw.get("max_results", 200),
    )


def save_settings(settings: AppSettings) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(
        json.dumps(asdict(settings), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def get_password(service: str, username: str) -> Optional[str]:
    if not username:
        return None
    return keyring.get_password(service, username)


def set_password(service: str, username: str, password: str) -> None:
    if not username:
        return
    keyring.set_password(service, username, password)
