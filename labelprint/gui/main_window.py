"""Main application window: product search/scan/import, printing, status bar."""
from __future__ import annotations

import csv
import getpass
from typing import List, Optional

from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from labelprint.config import settings as settings_module
from labelprint.config.settings import (
    KEYRING_SERVICE_HISTORY_DB,
    KEYRING_SERVICE_SOURCE_DB,
    AppSettings,
    get_password,
)
from labelprint.db.connection import connect
from labelprint.db.history_repository import HistoryRepository
from labelprint.db.source_repository import Product, SourceRepository
from labelprint.gui.logs_view import LogsDialog
from labelprint.gui.settings_dialog import SettingsDialog
from labelprint.gui.widgets import ConnectionStatusBar
from labelprint.printer.zebra_client import ZebraClient
from labelprint.services.print_service import PrintResult, PrintService

COL_NAZWA, COL_SYMBOL, COL_EAN, COL_CENA, COL_CENA_POR, COL_LOKALIZACJA, COL_STAN, COL_ILOSC = range(8)


def _format_stock(value: Optional[float]) -> str:
    if value is None:
        return ""
    if value == int(value):
        return str(int(value))
    return f"{value:.2f}"


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("LabelPrint — Drukowanie etykiet cenowych")
        self.resize(950, 620)

        self.settings: AppSettings = settings_module.load_settings()
        self.user_name = getpass.getuser()

        self.source_conn = None
        self.history_conn = None
        self.source_repo: Optional[SourceRepository] = None
        self.history_repo: Optional[HistoryRepository] = None
        self.print_service: Optional[PrintService] = None

        self._current_products: List[Product] = []

        self._build_ui()
        self._reload_connections()

    # -- UI construction ----------------------------------------------

    def _build_ui(self) -> None:
        menu = self.menuBar()
        settings_action = QAction("Ustawienia", self)
        settings_action.triggered.connect(self._open_settings)
        menu.addAction(settings_action)

        logs_action = QAction("Logi", self)
        logs_action.triggered.connect(self._open_logs)
        menu.addAction(logs_action)

        central = QWidget()
        layout = QVBoxLayout(central)

        search_row = QHBoxLayout()
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Szukaj po nazwie, symbolu lub kodzie kreskowym…")
        self.search_input.returnPressed.connect(self._on_search)
        search_button = QPushButton("Szukaj")
        search_button.clicked.connect(self._on_search)
        self.stock_only_checkbox = QCheckBox("Tylko towary na stanie")
        search_row.addWidget(self.search_input)
        search_row.addWidget(self.stock_only_checkbox)
        search_row.addWidget(search_button)
        layout.addLayout(search_row)

        scanner_row = QHBoxLayout()
        self.scanner_input = QLineEdit()
        self.scanner_input.setPlaceholderText("Zeskanuj kod kreskowy i naciśnij Enter…")
        self.scanner_input.returnPressed.connect(self._on_scan)
        self.instant_print_checkbox = QCheckBox("Drukuj od razu po skanie")
        self.instant_print_checkbox.setChecked(True)
        import_button = QPushButton("Importuj z CSV…")
        import_button.clicked.connect(self._on_import_csv)
        scanner_row.addWidget(self.scanner_input)
        scanner_row.addWidget(self.instant_print_checkbox)
        scanner_row.addWidget(import_button)
        layout.addLayout(scanner_row)

        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(
            ["Nazwa", "Symbol", "EAN", "Cena", "Cena porównawcza", "Lokalizacja", "Stan magazynowy", "Ilość"]
        )
        self.table.horizontalHeader().setSectionResizeMode(COL_NAZWA, QHeaderView.Stretch)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        layout.addWidget(self.table)

        buttons_row = QHBoxLayout()
        print_selected_btn = QPushButton("Drukuj zaznaczone")
        print_selected_btn.clicked.connect(self._on_print_selected)
        print_bulk_btn = QPushButton("Drukuj wszystkie zmienione ceny")
        print_bulk_btn.clicked.connect(self._on_print_bulk)
        remove_row_btn = QPushButton("Usuń zaznaczone z listy")
        remove_row_btn.clicked.connect(self._on_remove_selected_rows)
        buttons_row.addWidget(print_selected_btn)
        buttons_row.addWidget(print_bulk_btn)
        buttons_row.addStretch()
        buttons_row.addWidget(remove_row_btn)
        layout.addLayout(buttons_row)

        self.setCentralWidget(central)

        self.status_widget = ConnectionStatusBar()
        self.statusBar().addPermanentWidget(self.status_widget)

    # -- connection lifecycle ------------------------------------------

    def _reload_connections(self) -> None:
        for conn in (self.source_conn, self.history_conn):
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
        self.source_conn = None
        self.history_conn = None
        self.source_repo = None
        self.history_repo = None
        self.print_service = None

        if self.settings.source_db.is_configured():
            try:
                password = (
                    get_password(KEYRING_SERVICE_SOURCE_DB, self.settings.source_db.username)
                    if self.settings.source_db.auth_type == "sql"
                    else None
                )
                self.source_conn = connect(self.settings.source_db, password)
                self.source_repo = SourceRepository(self.source_conn)
                self.status_widget.set_source_db(True)
            except Exception as exc:
                self.status_widget.set_source_db(False)
                self.statusBar().showMessage(f"Błąd połączenia z bazą ERP: {exc}", 8000)
        else:
            self.status_widget.set_source_db(None)

        if self.settings.history_db.is_configured():
            try:
                password = (
                    get_password(KEYRING_SERVICE_HISTORY_DB, self.settings.history_db.username)
                    if self.settings.history_db.auth_type == "sql"
                    else None
                )
                self.history_conn = connect(self.settings.history_db, password)
                self.history_repo = HistoryRepository(self.history_conn)
                self.history_repo.ensure_schema()
                self.status_widget.set_history_db(True)
            except Exception as exc:
                self.status_widget.set_history_db(False)
                self.statusBar().showMessage(f"Błąd połączenia z bazą LabelPrint: {exc}", 8000)
        else:
            self.status_widget.set_history_db(None)

        self.status_widget.set_printer(None)

        if self.source_repo and self.history_repo and self.settings.printer.is_configured():
            zebra = ZebraClient.from_settings(self.settings.printer)
            self.print_service = PrintService(
                self.source_repo, self.history_repo, zebra, self.settings.printer, self.user_name
            )

    def _require_ready(self) -> bool:
        if not self.print_service:
            QMessageBox.warning(
                self,
                "Niekompletna konfiguracja",
                "Uzupełnij ustawienia połączeń (baza ERP, baza LabelPrint, drukarka) w menu „Ustawienia”.",
            )
            return False
        return True

    # -- table helpers ---------------------------------------------------

    def _populate_table(self, products: List[Product]) -> None:
        self._current_products = list(products)
        self.table.setRowCount(len(products))
        for row, product in enumerate(products):
            self._fill_row(row, product, quantity=1)

    def _fill_row(self, row: int, product: Product, quantity: int) -> None:
        self.table.setItem(row, COL_NAZWA, QTableWidgetItem(product.nazwa))
        self.table.setItem(row, COL_SYMBOL, QTableWidgetItem(product.symbol))
        self.table.setItem(row, COL_EAN, QTableWidgetItem(product.kod_kreskowy or ""))
        self.table.setItem(row, COL_CENA, QTableWidgetItem(f"{product.cena_brutto:.2f}"))
        cmp_text = (
            f"{product.cena_porownawcza:.2f} / {product.jednostka_porownawcza}"
            if product.jednostka_porownawcza
            else ""
        )
        self.table.setItem(row, COL_CENA_POR, QTableWidgetItem(cmp_text))
        self.table.setItem(row, COL_LOKALIZACJA, QTableWidgetItem(product.lokacja or ""))
        self.table.setItem(row, COL_STAN, QTableWidgetItem(_format_stock(product.stan_magazynowy)))
        spin = QSpinBox()
        spin.setRange(1, 999)
        spin.setValue(quantity)
        self.table.setCellWidget(row, COL_ILOSC, spin)

    def _add_or_increment_product(self, product: Product, quantity: int = 1) -> None:
        for row, existing in enumerate(self._current_products):
            if existing.asortyment_id == product.asortyment_id:
                spin = self.table.cellWidget(row, COL_ILOSC)
                if spin:
                    spin.setValue(min(999, spin.value() + quantity))
                self.table.selectRow(row)
                return
        row = self.table.rowCount()
        self.table.insertRow(row)
        self._current_products.append(product)
        self._fill_row(row, product, quantity)
        self.table.selectRow(row)

    # -- actions -----------------------------------------------------

    def _on_search(self) -> None:
        if not self.source_repo:
            QMessageBox.warning(self, "Brak połączenia", "Najpierw skonfiguruj połączenie z bazą ERP w Ustawieniach.")
            return
        term = self.search_input.text().strip()
        try:
            products = self.source_repo.search_products(
                term, self.settings.cennik_tytul, only_in_stock=self.stock_only_checkbox.isChecked()
            )
        except Exception as exc:
            QMessageBox.critical(self, "Błąd wyszukiwania", str(exc))
            return
        self._populate_table(products)
        self.statusBar().showMessage(f"Znaleziono {len(products)} produktów.", 5000)

    def _on_scan(self) -> None:
        code = self.scanner_input.text().strip()
        self.scanner_input.clear()
        if not code or not self.source_repo:
            return
        try:
            results = self.source_repo.search_products(code, self.settings.cennik_tytul, limit=5)
        except Exception as exc:
            QMessageBox.critical(self, "Błąd wyszukiwania", str(exc))
            return
        match = next((p for p in results if p.kod_kreskowy == code), results[0] if results else None)
        if match is None:
            self.statusBar().showMessage(f"Nie znaleziono produktu dla kodu {code}.", 5000)
            return

        if self.instant_print_checkbox.isChecked():
            self._print_scanned_product(match)
        else:
            self._add_or_increment_product(match)

    def _print_scanned_product(self, product: Product) -> None:
        if not self._require_ready():
            return
        result = self.print_service.print_product(product, quantity=1, force=True)
        self.status_widget.set_printer(not result.error)
        if result.error:
            QMessageBox.warning(self, "Błąd druku", f"{product.nazwa}: {result.message}")
        else:
            self.statusBar().showMessage(f"Zeskanowano i wydrukowano: {product.nazwa}", 4000)

    def _on_import_csv(self) -> None:
        if not self.source_repo:
            QMessageBox.warning(self, "Brak połączenia", "Najpierw skonfiguruj połączenie z bazą ERP w Ustawieniach.")
            return
        path, _ = QFileDialog.getOpenFileName(
            self, "Wybierz plik CSV (kod;ilość)", "", "Pliki CSV (*.csv)"
        )
        if not path:
            return
        added, missing = 0, []
        try:
            with open(path, newline="", encoding="utf-8-sig") as f:
                reader = csv.reader(f, delimiter=";")
                for row in reader:
                    if not row or not row[0].strip():
                        continue
                    code = row[0].strip()
                    qty = 1
                    if len(row) > 1:
                        try:
                            qty = max(1, int(row[1]))
                        except ValueError:
                            qty = 1
                    results = self.source_repo.search_products(code, self.settings.cennik_tytul, limit=5)
                    match = next(
                        (p for p in results if p.kod_kreskowy == code or p.symbol == code),
                        results[0] if results else None,
                    )
                    if match:
                        self._add_or_increment_product(match, qty)
                        added += 1
                    else:
                        missing.append(code)
        except OSError as exc:
            QMessageBox.critical(self, "Błąd importu", str(exc))
            return
        message = f"Dodano {added} pozycji."
        if missing:
            shown = ", ".join(missing[:10]) + ("…" if len(missing) > 10 else "")
            message += f" Nie znaleziono: {shown}"
        self.statusBar().showMessage(message, 8000)

    def _on_print_selected(self) -> None:
        if not self._require_ready():
            return
        selected_rows = sorted({index.row() for index in self.table.selectionModel().selectedRows()})
        if not selected_rows:
            QMessageBox.information(self, "Brak zaznaczenia", "Zaznacz przynajmniej jeden produkt w tabeli.")
            return
        items = []
        for row in selected_rows:
            product = self._current_products[row]
            spin = self.table.cellWidget(row, COL_ILOSC)
            quantity = spin.value() if spin else 1
            items.append((product, quantity))
        results = self.print_service.print_selected(items)
        self._show_print_summary(results)

    def _on_print_bulk(self) -> None:
        if not self._require_ready():
            return
        limit, ok = QInputDialog.getInt(
            self,
            "Druk masowy",
            "Maksymalna liczba produktów do sprawdzenia (0 = wszystkie):",
            5,  # tymczasowo domyślnie 5 - do testów; zmień na 0, żeby wrócić do całego katalogu
            0,
            1_000_000,
        )
        if not ok:
            return
        limit_info = f"tylko pierwsze {limit} produktów" if limit else "wszystkie aktywne produkty"
        confirm = QMessageBox.question(
            self,
            "Druk masowy",
            f"Zostaną sprawdzone {limit_info} z wybranego cennika i wydrukowane "
            "zostaną etykiety tylko dla tych, których cena zmieniła się od ostatniego wydruku.\n\n"
            "Kontynuować?",
        )
        if confirm != QMessageBox.Yes:
            return
        try:
            results = self.print_service.print_bulk_changed(self.settings.cennik_tytul, limit=limit or None)
        except Exception as exc:
            QMessageBox.critical(self, "Błąd", str(exc))
            return
        self._show_print_summary(results)

    def _show_print_summary(self, results: List[PrintResult]) -> None:
        printed = sum(1 for r in results if r.printed)
        skipped = sum(1 for r in results if not r.printed and not r.error)
        errors = [r for r in results if r.error]
        self.status_widget.set_printer(len(errors) == 0)
        message = f"Wydrukowano: {printed}, pominięto (bez zmian): {skipped}, błędy: {len(errors)}."
        if errors:
            details = "\n".join(f"{r.product.nazwa}: {r.message}" for r in errors[:10])
            QMessageBox.warning(self, "Wyniki druku", message + "\n\n" + details)
        else:
            self.statusBar().showMessage(message, 8000)

    def _on_remove_selected_rows(self) -> None:
        rows = sorted({index.row() for index in self.table.selectionModel().selectedRows()}, reverse=True)
        for row in rows:
            self.table.removeRow(row)
            del self._current_products[row]

    def _open_settings(self) -> None:
        dialog = SettingsDialog(self.settings, self)
        if dialog.exec():
            self.settings = dialog.result_settings
            settings_module.save_settings(self.settings)
            self._reload_connections()

    def _open_logs(self) -> None:
        if not self.history_repo:
            QMessageBox.warning(self, "Brak połączenia", "Najpierw skonfiguruj połączenie z bazą LabelPrint w Ustawieniach.")
            return
        LogsDialog(self.history_repo, self).exec()

    # -- lifecycle -----------------------------------------------------

    def closeEvent(self, event) -> None:
        for conn in (self.source_conn, self.history_conn):
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
        super().closeEvent(event)
