"""Shared small GUI components."""
from __future__ import annotations

from PySide6.QtWidgets import QHBoxLayout, QLabel, QWidget


class StatusDot(QLabel):
    def __init__(self, text: str):
        super().__init__()
        self._label_text = text
        self.set_ok(None)

    def set_ok(self, ok: bool | None) -> None:
        if ok is None:
            color, tooltip = "#999999", "Nieznany"
        elif ok:
            color, tooltip = "#2e7d32", "OK"
        else:
            color, tooltip = "#c62828", "Błąd"
        self.setText(f"● {self._label_text}")
        self.setStyleSheet(f"color: {color}; font-weight: bold;")
        self.setToolTip(tooltip)


class ConnectionStatusBar(QWidget):
    """Small permanent status-bar widget showing DB/printer connection health."""

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 0, 4, 0)
        layout.setSpacing(12)

        self.source_dot = StatusDot("Baza ERP")
        self.history_dot = StatusDot("Baza LabelPrint")
        self.printer_dot = StatusDot("Drukarka")

        for dot in (self.source_dot, self.history_dot, self.printer_dot):
            layout.addWidget(dot)

    def set_source_db(self, ok: bool | None) -> None:
        self.source_dot.set_ok(ok)

    def set_history_db(self, ok: bool | None) -> None:
        self.history_dot.set_ok(ok)

    def set_printer(self, ok: bool | None) -> None:
        self.printer_dot.set_ok(ok)
