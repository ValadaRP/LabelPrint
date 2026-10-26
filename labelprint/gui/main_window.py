"""Main application window: product search/scan/import, printing, status bar.

Two tabs:
  - "Wyszukiwanie": free search / barcode scan / CSV import, manual printing.
  - "Zmienione ceny": browseable list of products that were already printed before
    and whose price has since changed (same rule as the bulk-print button), with
    per-row selection or a "print all" action.
"""
from __future__ import annotations

import csv
import getpass
from typing import List, Optional

from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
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
from labelprint.services.print_service import ChangedProduct, PrintResult, PrintService

COL_NAZWA, COL_SYMBOL, COL_EAN, COL_CENA, COL_CENA_POR, COL_LOKALIZACJA, COL_STAN, COL_ILOSC = range(8)

(
    CH_COL_NAZWA,
    CH_COL_SYMBOL,
    CH_COL_EAN,
    CH_COL_CENA_POPRZEDNIA,
    CH_COL_CENA_AKTUALNA,
    CH_COL_CENA_POR,
    CH_COL_LOKALIZACJA,
    CH_COL_STAN,
    CH_COL_ILOSC,
) = range(9)

MAX_RESULTS_OPTIONS = [("200", 200), ("500", 500), ("1000", 1000), ("Wszystkie", None)]


def _format_stock(value: Optional[float]) -> str:
    if value is None:
        return ""
    if value == int(value):
        return str(int(value))
    return f"{value:.2f}"


def _cmp_price_text(product: Product) -> str:
    if not product.jednostka_porownawcza:
        return ""
    return f"{product.cena_porownawcza:.2f} / {product.jednostka_porownawcza}"


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("LabelPrint — Drukowanie etykiet cenowych")
        self.resize(1000, 650)

        self.settings: AppSettings = settings_module.load_settings()
        self.user_name = getpass.getuser()

        self.source_conn = None
        self.history_conn = None
        self.source_repo: Optional[SourceRepository] = None
        self.history_repo: Optional[HistoryRepository] = None
        self.print_service: Optional[PrintService] = None

        self._current_products: List[Product] = []
        self._current_changed_products: List[Product] = []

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

        global_row = QHBoxLayout()
        global_row.addWidget(QLabel("Maks. wyników na liście:"))
        self.max_results_combo = QComboBox()
        for label, value in MAX_RESULTS_OPTIONS:
            self.max_results_combo.addItem(label, value)
        target = self.settings.max_results or None
        idx = self.max_results_combo.findData(target)
        self.max_results_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.max_results_combo.currentIndexChanged.connect(self._on_max_results_changed)
        global_row.addWidget(self.max_results_combo)
        global_row.addStretch()
        layout.addLayout(global_row)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_search_tab(), "Wyszukiwanie")
        self.tabs.addTab(self._build_changes_tab(), "Zmienione ceny")
        layout.addWidget(self.tabs)

        self.setCentralWidget(central)

        self.status_widget = ConnectionStatusBar()
        self.statusBar().addPermanentWidget(self.status_widget)

    def _build_search_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)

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

        return tab

    def _build_changes_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)

        info_row = QHBoxLayout()
        info_row.addWidget(
            QLabel("Produkty wcześniej drukowane, których cena zmieniła się od ostatniego wydruku.")
        )
        info_row.addStretch()
        refresh_button = QPushButton("Odśwież listę")
        refresh_button.clicked.connect(self._on_refresh_changes)
        info_row.addWidget(refresh_button)
        layout.addLayout(info_row)

        self.changes_table = QTableWidget(0, 9)
        self.changes_table.setHorizontalHeaderLabels(
            [
                "Nazwa",
                "Symbol",
                "EAN",
                "Cena poprzednia",
                "Cena aktualna",
                "Cena porównawcza",
                "Lokalizacja",
                "Stan magazynowy",
                "Ilość",
            ]
        )
        self.changes_table.horizontalHeader().setSectionResizeMode(CH_COL_NAZWA, QHeaderView.Stretch)
        self.changes_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.changes_table.setSelectionBehavior(QTableWidget.SelectRows)
        layout.addWidget(self.changes_table)

        buttons_row = QHBoxLayout()
        print_selected_btn = QPushButton("Drukuj zaznaczone")
        print_selected_btn.clicked.connect(self._on_print_selected_changes)
        print_all_btn = QPushButton("Drukuj wszystkie etykiety z różnicą")
        print_all_btn.clicked.connect(self._on_print_all_changes)
        buttons_row.addWidget(print_selected_btn)
        buttons_row.addWidget(print_all_btn)
        buttons_row.addStretch()
        layout.addLayout(buttons_row)

        return tab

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

    def _get_max_results(self) -> Optional[int]:
        return self.max_results_combo.currentData()

    def _on_max_results_changed(self) -> None:
        self.settings.max_results = self.max_results_combo.currentData() or 0
        settings_module.save_settings(self.settings)

    # -- search tab: table helpers ---------------------------------------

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
        self.table.setItem(row, COL_CENA_POR, QTableWidgetItem(_cmp_price_text(product)))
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

    # -- search tab: actions -----------------------------------------------

    def _on_search(self) -> None:
        if not self.source_repo:
            QMessageBox.warning(self, "Brak połączenia", "Najpierw skonfiguruj połączenie z bazą ERP w Ustawieniach.")
            return
        term = self.search_input.text().strip()
        try:
            products = self.source_repo.search_products(
                term,
                self.settings.cennik_tytul,
                limit=self._get_max_results(),
                only_in_stock=self.stock_only_checkbox.isChecked(),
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
            f"Zostaną sprawdzone {limit_info} z wybranego cennika. Etykieta wydrukuje się "
            "tylko dla produktów, które były już wcześniej wydrukowane (mają wpis w historii) "
            "i od tamtej pory zmieniła się ich cena. Produkty nigdy wcześniej niedrukowane "
            "zostaną pominięte.\n\n"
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

    def _on_remove_selected_rows(self) -> None:
        rows = sorted({index.row() for index in self.table.selectionModel().selectedRows()}, reverse=True)
        for row in rows:
            self.table.removeRow(row)
            del self._current_products[row]

    # -- changes tab: table helpers ---------------------------------------

    def _populate_changes_table(self, changed: List[ChangedProduct]) -> None:
        self._current_changed_products = [c.product for c in changed]
        self.changes_table.setRowCount(len(changed))
        for row, c in enumerate(changed):
            product = c.product
            self.changes_table.setItem(row, CH_COL_NAZWA, QTableWidgetItem(product.nazwa))
            self.changes_table.setItem(row, CH_COL_SYMBOL, QTableWidgetItem(product.symbol))
            self.changes_table.setItem(row, CH_COL_EAN, QTableWidgetItem(product.kod_kreskowy or ""))
            self.changes_table.setItem(
                row, CH_COL_CENA_POPRZEDNIA, QTableWidgetItem(f"{c.previous_cena_brutto:.2f}")
            )
            self.changes_table.setItem(row, CH_COL_CENA_AKTUALNA, QTableWidgetItem(f"{product.cena_brutto:.2f}"))
            self.changes_table.setItem(row, CH_COL_CENA_POR, QTableWidgetItem(_cmp_price_text(product)))
            self.changes_table.setItem(row, CH_COL_LOKALIZACJA, QTableWidgetItem(product.lokacja or ""))
            self.changes_table.setItem(row, CH_COL_STAN, QTableWidgetItem(_format_stock(product.stan_magazynowy)))
            spin = QSpinBox()
            spin.setRange(1, 999)
            spin.setValue(1)
            self.changes_table.setCellWidget(row, CH_COL_ILOSC, spin)

    # -- changes tab: actions ----------------------------------------------

    def _on_refresh_changes(self) -> None:
        if not self._require_ready():
            return
        try:
            changed = self.print_service.get_changed_products(
                self.settings.cennik_tytul, limit=self._get_max_results()
            )
        except Exception as exc:
            QMessageBox.critical(self, "Błąd", str(exc))
            return
        self._populate_changes_table(changed)
        self.statusBar().showMessage(f"Znaleziono {len(changed)} produktów ze zmienioną ceną.", 5000)

    def _on_print_selected_changes(self) -> None:
        if not self._require_ready():
            return
        selected_rows = sorted({index.row() for index in self.changes_table.selectionModel().selectedRows()})
        if not selected_rows:
            QMessageBox.information(self, "Brak zaznaczenia", "Zaznacz przynajmniej jeden produkt w tabeli.")
            return
        items = []
        for row in selected_rows:
            product = self._current_changed_products[row]
            spin = self.changes_table.cellWidget(row, CH_COL_ILOSC)
            quantity = spin.value() if spin else 1
            items.append((product, quantity))
        results = self.print_service.print_selected(items)
        self._show_print_summary(results)
        self._on_refresh_changes()

    def _on_print_all_changes(self) -> None:
        if not self._require_ready():
            return
        if not self._current_changed_products:
            QMessageBox.information(
                self, "Brak pozycji", "Lista jest pusta. Kliknij najpierw „Odśwież listę”."
            )
            return
        confirm = QMessageBox.question(
            self,
            "Druk",
            f"Wydrukować etykiety dla wszystkich {len(self._current_changed_products)} pozycji z listy?",
        )
        if confirm != QMessageBox.Yes:
            return
        items = []
        for row, product in enumerate(self._current_changed_products):
            spin = self.changes_table.cellWidget(row, CH_COL_ILOSC)
            quantity = spin.value() if spin else 1
            items.append((product, quantity))
        results = self.print_service.print_selected(items)
        self._show_print_summary(results)
        self._on_refresh_changes()

    # -- shared -----------------------------------------------------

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
