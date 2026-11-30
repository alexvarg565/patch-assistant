
import sys

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


class PatchWindow(QWidget):
    def __init__(self):
        super().__init__()

        self.expanded = False
        self.setWindowTitle("Patch | Desktop Companion")
        self.resize(360, 220)

        layout = QVBoxLayout(self)

        title = QLabel("PATCH")
        title.setStyleSheet("font-size: 25px; font-weight: bold;")

        self.status = QLabel("● Desktop ready | AI not connected yet")
        self.status.setStyleSheet("color: #6ee7b7;")

        self.history = QPlainTextEdit()
        self.history.setReadOnly(True)
        self.history.hide()

        self.message = QLineEdit()
        self.message.setPlaceholderText("Message Patch...")
        self.message.returnPressed.connect(self.send_message)

        send_button = QPushButton("Send")
        send_button.clicked.connect(self.send_message)

        input_row = QHBoxLayout()
        input_row.addWidget(self.message)
        input_row.addWidget(send_button)

        self.expand_button = QPushButton("Expand workspace")
        self.expand_button.clicked.connect(self.toggle_workspace)

        always_on_top = QCheckBox("Always on top")
        always_on_top.toggled.connect(self.set_on_top)

        layout.addWidget(title)
        layout.addWidget(self.status)
        layout.addWidget(self.history)
        layout.addLayout(input_row)
        layout.addWidget(self.expand_button)
        layout.addWidget(always_on_top)

    def send_message(self):
        text = self.message.text().strip()
        if not text:
            return

        if not self.expanded:
            self.toggle_workspace()

        self.history.appendPlainText(f"You: {text}")
        self.history.appendPlainText(
            "Patch: The desktop interface is working! "
            "The AI model will be connected next.\n"
        )
        self.message.clear()

    def toggle_workspace(self):
        self.expanded = not self.expanded
        self.history.setVisible(self.expanded)

        if self.expanded:
            self.resize(700, 480)
            self.expand_button.setText("Collapse workspace")
        else:
            self.resize(360, 220)
            self.expand_button.setText("Expand workspace")

    def set_on_top(self, enabled):
        self.setWindowFlag(Qt.WindowStaysOnTopHint, enabled)
        self.show()


def main():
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

    window = PatchWindow()
    window.show()

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
