import sys

from PySide6.QtWidgets import QApplication

from patch_assistant.services import ChatService
from patch_assistant.ui.window import PatchWindow


def main() -> None:
    app = QApplication(sys.argv)

    app.setStyleSheet("""
        QWidget {
            background-color: #19212d;
            color: #e2e8f0;
            font-size: 14px;
        }
        QLineEdit, QPlainTextEdit {
            background-color: #101722;
            border: 1px solid #475569;
            border-radius: 5px;
            padding: 6px;
        }
        QPushButton {
            background-color: #334155;
            border-radius: 5px;
            padding: 8px;
        }
        QPushButton:hover {
            background-color: #475569;
        }
    """)

    window = PatchWindow(chat_service=ChatService())
    window.show()

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
