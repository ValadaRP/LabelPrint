"""Settings dialog: ERP DB connection, LabelPrint DB connection, printer, price list."""
from __future__ import annotations

import copy
from typing import Optional

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from labelprint.config.settings import (
    KEYRING_SERVICE_HISTORY_DB,
    KEYRING_SERVICE_SOURCE_DB,
    AppSettings,
    DbConnectionSettings,
    PrinterSettings,
    get_password,
    set_password,
)
from labelprint.db.connection import connect, test_connection
from labelprint.db.source_repository import SourceRepository
from labelprint.printer.zebra_client import ZebraClient


class DbSettingsTab(QWidget):
    def __init__(self, db_settings: DbConnectionSettings, keyring_service: str, title: str):
        super().__init__()
        self._keyring_service = keyring_service

        self.server_input = QLineEdit(db_settings.server)
        self.database_input = QLineEdit(db_settings.database)
        self.driver_input = QLineEdit(db_settings.driver)
        self.auth_combo = QComboBox()
        self.auth_combo.addItems(["Windows", "SQL Server"])
        self.auth_combo.setCurrentIndex(0 if db_settings.auth_type == "windows" else 1)
        self.username_input = QLineEdit(db_settings.username)
        self.password_input = QLineEdit()
        self.password_input.setEchoMode(QLineEdit.Password)
        existing_password = get_password(keyring_service, db_settings.username) if db_settings.username else None
        if existing_password:
            self.password_input.setText(existing_password)
        self.test_button = QPushButton("Testuj połączenie")
        self.test_button.clicked.connect(self._on_test)
        self.test_result_label = QLabel("")

        form = QFormLayout(self)
        form.addRow(QLabel(f"<b>{title}</b>"))
        form.addRow("Serwer:", self.server_input)
        form.addRow("Baza danych:", self.database_input)
        form.addRow("Sterownik ODBC:", self.driver_input)
        form.addRow("Autoryzacja:", self.auth_combo)
        form.addRow("Login:", self.username_input)
        form.addRow("Hasło:", self.password_input)
        form.addRow(self.test_button)
        form.addRow(self.test_result_label)

        self.auth_combo.currentIndexChanged.connect(self._update_auth_fields)
        self._update_auth_fields()

    def _update_auth_fields(self) -> None:
        is_sql = self.auth_combo.currentIndex() == 1
        self.username_input.setEnabled(is_sql)
        self.password_input.setEnabled(is_sql)

    def current_db_settings(self) -> DbConnectionSettings:
        return DbConnectionSettings(
            server=self.server_input.text().strip(),
            database=self.database_input.text().strip(),
            auth_type="sql" if self.auth_combo.currentIndex() == 1 else "windows",
            username=self.username_input.text().strip(),
            driver=self.driver_input.text().strip() or "ODBC Driver 17 for SQL Server",
        )

    def apply_to(self, target: DbConnectionSettings) -> None:
        current = self.current_db_settings()
        target.server = current.server
        target.database = current.database
        target.auth_type = current.auth_type
        target.username = current.username
        target.driver = current.driver

    def password(self) -> str:
        return self.password_input.text()

    def _on_test(self) -> None:
        db = self.current_db_settings()
        pwd = self.password() if db.auth_type == "sql" else None
        ok, message = test_connection(db, pwd)
        self.test_result_label.setText(message)
        self.test_result_label.setStyleSheet("color: green;" if ok else "color: red;")


class PrinterSettingsTab(QWidget):
    def __init__(self, printer_settings: PrinterSettings):
        super().__init__()
        self.ip_input = QLineEdit(printer_settings.ip)
        self.port_input = QSpinBox()
        self.port_input.setRange(1, 65535)
        self.port_input.setValue(printer_settings.port)
        self.dpi_input = QComboBox()
        self.dpi_input.addItems(["203", "300"])
        self.dpi_input.setCurrentText(str(printer_settings.dpi))
        self.width_input = QDoubleSpinBox()
        self.width_input.setRange(10, 200)
        self.width_input.setValue(printer_settings.width_mm)
        self.height_input = QDoubleSpinBox()
        self.height_input.setRange(10, 200)
        self.height_input.setValue(printer_settings.height_mm)
        self.timeout_input = QDoubleSpinBox()
        self.timeout_input.setRange(1, 30)
        self.timeout_input.setValue(printer_settings.timeout_s)
        self.cutter_checkbox = QCheckBox("Drukarka ma gilotynę — obcinaj po każdej etykiecie")
        self.cutter_checkbox.setChecked(printer_settings.cutter_enabled)
        self.darkness_input = QSpinBox()
        self.darkness_input.setRange(0, 30)
        self.darkness_input.setValue(printer_settings.darkness)
        self.darkness_input.setToolTip(
            "0 = najjaśniej, 30 = najciemniej. Zwiększ, jeśli wydruki wychodzą blade."
        )
        self.test_button = QPushButton("Testuj połączenie z drukarką")
        self.test_button.clicked.connect(self._on_test)
        self.test_result_label = QLabel("")

        form = QFormLayout(self)
        form.addRow("Adres IP:", self.ip_input)
        form.addRow("Port:", self.port_input)
        form.addRow("DPI:", self.dpi_input)
        form.addRow("Szerokość etykiety (mm):", self.width_input)
        form.addRow("Wysokość etykiety (mm):", self.height_input)
        form.addRow("Timeout (s):", self.timeout_input)
        form.addRow("Ciemność wydruku (0-30):", self.darkness_input)
        form.addRow(self.cutter_checkbox)
        form.addRow(self.test_button)
        form.addRow(self.test_result_label)

    def current_printer_settings(self) -> PrinterSettings:
        return PrinterSettings(
            ip=self.ip_input.text().strip(),
            port=self.port_input.value(),
            dpi=int(self.dpi_input.currentText()),
            width_mm=self.width_input.value(),
            height_mm=self.height_input.value(),
            timeout_s=self.timeout_input.value(),
            cutter_enabled=self.cutter_checkbox.isChecked(),
            darkness=self.darkness_input.value(),
        )

    def apply_to(self, target: PrinterSettings) -> None:
        current = self.current_printer_settings()
        target.ip = current.ip
        target.port = current.port
        target.dpi = current.dpi
        target.width_mm = current.width_mm
        target.height_mm = current.height_mm
        target.timeout_s = current.timeout_s
        target.cutter_enabled = current.cutter_enabled
        target.darkness = current.darkness

    def _on_test(self) -> None:
        client = ZebraClient.from_settings(self.current_printer_settings())
        ok, message = client.check_status()
        self.test_result_label.setText(message)
        self.test_result_label.setStyleSheet("color: green;" if ok else "color: red;")


class PriceListTab(QWidget):
    def __init__(self, app_settings: AppSettings, erp_tab: DbSettingsTab):
        super().__init__()
        self._erp_tab = erp_tab

        self.combo = QComboBox()
        self.combo.setEditable(True)
        if app_settings.cennik_tytul:
            self.combo.addItem(app_settings.cennik_tytul)
            self.combo.setCurrentText(app_settings.cennik_tytul)
        refresh_button = QPushButton("Pobierz listę cenników z bazy ERP")
        refresh_button.clicked.connect(self._on_refresh)
        self.status_label = QLabel("")

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Nazwa cennika używanego do pobierania cen (pole Cenniki.Tytul):"))
        layout.addWidget(self.combo)
        layout.addWidget(refresh_button)
        layout.addWidget(self.status_label)
        layout.addStretch()

    def _on_refresh(self) -> None:
        db = self._erp_tab.current_db_settings()
        pwd = self._erp_tab.password() if db.auth_type == "sql" else None
        try:
            conn = connect(db, pwd)
            try:
                titles = SourceRepository(conn).get_price_lists()
            finally:
                conn.close()
        except Exception as exc:
            self.status_label.setText(f"Błąd: {exc}")
            self.status_label.setStyleSheet("color: red;")
            return
        current = self.combo.currentText()
        self.combo.clear()
        self.combo.addItems(titles)
        if current in titles:
            self.combo.setCurrentText(current)
        self.status_label.setText(f"Pobrano {len(titles)} cenników.")
        self.status_label.setStyleSheet("color: green;")

    def selected_tytul(self) -> str:
        return self.combo.currentText().strip()


class SettingsDialog(QDialog):
    def __init__(self, settings: AppSettings, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Ustawienia")
        self.resize(540, 500)
        self._settings = copy.deepcopy(settings)
        self.result_settings: Optional[AppSettings] = None

        self.erp_tab = DbSettingsTab(self._settings.source_db, KEYRING_SERVICE_SOURCE_DB, "Baza ERP (Comarch Nexo)")
        self.history_tab = DbSettingsTab(self._settings.history_db, KEYRING_SERVICE_HISTORY_DB, "Baza LabelPrint")
        self.printer_tab = PrinterSettingsTab(self._settings.printer)
        self.pricelist_tab = PriceListTab(self._settings, self.erp_tab)

        tabs = QTabWidget()
        tabs.addTab(self.erp_tab, "Baza ERP")
        tabs.addTab(self.history_tab, "Baza LabelPrint")
        tabs.addTab(self.printer_tab, "Drukarka")
        tabs.addTab(self.pricelist_tab, "Cennik")

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._on_save)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(tabs)
        layout.addWidget(buttons)

    def _on_save(self) -> None:
        self.erp_tab.apply_to(self._settings.source_db)
        self.history_tab.apply_to(self._settings.history_db)
        self.printer_tab.apply_to(self._settings.printer)
        self._settings.cennik_tytul = self.pricelist_tab.selected_tytul()

        if self._settings.source_db.auth_type == "sql" and self._settings.source_db.username:
            set_password(KEYRING_SERVICE_SOURCE_DB, self._settings.source_db.username, self.erp_tab.password())
        if self._settings.history_db.auth_type == "sql" and self._settings.history_db.username:
            set_password(KEYRING_SERVICE_HISTORY_DB, self._settings.history_db.username, self.history_tab.password())

        self.result_settings = self._settings
        self.accept()
