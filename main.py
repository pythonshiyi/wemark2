import sys
import traceback

from pathlib import Path

from PySide6.QtGui import QFont, QIcon
from PySide6.QtWidgets import QApplication

from ui.main_window import MainWindow
from core.logger import get_logger

logger = get_logger("app")


def exception_hook(exctype, value, tb):
    error_msg = "".join(traceback.format_exception(exctype, value, tb))
    logger.critical(f"Uncaught exception:\n{error_msg}")
    sys.__excepthook__(exctype, value, tb)


def main():
    sys.excepthook = exception_hook

    app = QApplication(sys.argv)
    app.setApplicationName("WeMark")
    app.setApplicationDisplayName("微墨 (WeMark)")
    app.setOrganizationName("WeMarkTeam")
    app.setStyle("Fusion")
    app.setFont(QFont("Microsoft YaHei UI", 10))
    icon_file = Path(__file__).resolve().parent / "assets" / "icons" / "app.svg"
    if icon_file.exists():
        app.setWindowIcon(QIcon(str(icon_file)))

    try:
        window = MainWindow()
        window.show()
        sys.exit(app.exec())
    except Exception as e:
        logger.critical(f"Application crash: {e}", exc_info=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
