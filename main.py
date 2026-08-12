"""Entry point for the LabelPrint application."""
import sys

from PySide6.QtWidgets import QApplication

from labelprint.gui.main_window import MainWindow


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("LabelPrint")
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
