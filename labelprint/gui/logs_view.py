"""Print log viewer: filter by date range / action, export to CSV."""
from __future__ import annotations

import csv
from datetime import datetime, timedelta

from PySide6.QtCore import QDate
from PySide6.QtWidgets import (
    QComboBox,
    QDateEdit,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from labelprint.db.history_repository import ACTION_ERROR, ACTION_PRINTED, ACTION_SKIPPED, HistoryRepository


class LogsDialog(QDialog):
    def __init__(self, history_repo: HistoryRepository, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Logi wydruków")
        self.resize(950, 520)
        self._history_repo = history_repo
        self._entries = []

        filter_row = QHBoxLayout()
        self.date_from = QDateEdit(QDate.currentDate().addDays(-7))
        self.date_from.setCalendarPopup(True)
        self.date_to = QDateEdit(QDate.currentDate())
        self.date_to.setCalendarPopup(True)
        self.action_combo = QComboBox()
        self.action_combo.addItem("Wszystkie", None)
        self.action_combo.addItem("Wydrukowano", ACTION_PRINTED)
        self.action_combo.addItem("Pominięto (bez zmian)", ACTION_SKIPPED)
        self.action_combo.addItem("Błędy", ACTION_ERROR)
        refresh_btn = QPushButton("Odśwież")
        refresh_btn.clicked.connect(self._refresh)
        export_btn = QPushButton("Eksportuj do CSV…")
        export_btn.clicked.connect(self._export_csv)

        filter_row.addWidget(QLabel("Od:"))
        filter_row.addWidget(self.date_from)
        filter_row.addWidget(QLabel("Do:"))
        filter_row.addWidget(self.date_to)
        filter_row.addWidget(QLabel("Akcja:"))
        filter_row.addWidget(self.action_combo)
        filter_row.addWidget(refresh_btn)
        filter_row.addStretch()
        filter_row.addWidget(export_btn)

        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(
            ["Data/godz.", "Akcja", "Nazwa", "Symbol", "Cena", "Użytkownik", "Wiadomość"]
        )
        self.table.horizontalHeader().setSectionResizeMode(6, QHeaderView.Stretch)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)

        layout = QVBoxLayout(self)
        layout.addLayout(filter_row)
        layout.addWidget(self.table)

        self._refresh()

    def _refresh(self) -> None:
        date_from = datetime(
            self.date_from.date().year(), self.date_from.date().month(), self.date_from.date().day()
        )
        date_to = datetime(
            self.date_to.date().year(), self.date_to.date().month(), self.date_to.date().day()
        ) + timedelta(days=1)
        action = self.action_combo.currentData()
        try:
            self._entries = self._history_repo.get_logs(date_from, date_to, action)
        except Exception as exc:
            QMessageBox.critical(self, "Błąd", f"Nie udało się pobrać logów: {exc}")
            self._entries = []

        self.table.setRowCount(len(self._entries))
        for row, entry in enumerate(self._entries):
            self.table.setItem(row, 0, QTableWidgetItem(entry.timestamp_utc.strftime("%Y-%m-%d %H:%M:%S")))
            self.table.setItem(row, 1, QTableWidgetItem(entry.action))
            self.table.setItem(row, 2, QTableWidgetItem(entry.nazwa or ""))
            self.table.setItem(row, 3, QTableWidgetItem(entry.symbol or ""))
            self.table.setItem(
                row, 4, QTableWidgetItem(f"{entry.cena_brutto:.2f}" if entry.cena_brutto is not None else "")
            )
            self.table.setItem(row, 5, QTableWidgetItem(entry.user_name or ""))
            self.table.setItem(row, 6, QTableWidgetItem(entry.message or ""))

    def _export_csv(self) -> None:
        if not self._entries:
            QMessageBox.information(self, "Brak danych", "Brak logów do wyeksportowania.")
            return
        path, _ = QFileDialog.getSaveFileName(self, "Eksportuj logi", "logi.csv", "Pliki CSV (*.csv)")
        if not path:
            return
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f, delimiter=";")
            writer.writerow(["Data/godz.", "Akcja", "Nazwa", "Symbol", "Cena", "Użytkownik", "Wiadomość"])
            for entry in self._entries:
                writer.writerow(
                    [
                        entry.timestamp_utc.strftime("%Y-%m-%d %H:%M:%S"),
                        entry.action,
                        entry.nazwa,
                        entry.symbol,
                        entry.cena_brutto,
                        entry.user_name,
                        entry.message,
                    ]
                )
