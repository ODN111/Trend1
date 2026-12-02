from __future__ import annotations

from PySide6 import QtCore, QtWidgets

from licensing import LicenseError, LicenseInfo, machine_hwid, save_token, validate_installed_license


class ActivationDialog(QtWidgets.QDialog):
    def __init__(self, reason: str = "", parent=None):
        super().__init__(parent)
        self.license_info: LicenseInfo | None = None
        self.setWindowTitle("MARK 2 PRO — Активация")
        self.setMinimumWidth(680)
        self.setModal(True)

        layout = QtWidgets.QVBoxLayout(self)
        title = QtWidgets.QLabel("Активация MARK 2 PRO")
        title.setStyleSheet("font-size: 22px; font-weight: 700;")
        layout.addWidget(title)

        description = QtWidgets.QLabel(
            "Скопируйте HWID и передайте его владельцу лицензии. "
            "Полученный ключ вставьте в поле ниже."
        )
        description.setWordWrap(True)
        layout.addWidget(description)

        if reason:
            reason_label = QtWidgets.QLabel(reason)
            reason_label.setWordWrap(True)
            reason_label.setStyleSheet("color: #ffb21a;")
            layout.addWidget(reason_label)

        hwid_row = QtWidgets.QHBoxLayout()
        self.hwid_edit = QtWidgets.QLineEdit(machine_hwid())
        self.hwid_edit.setReadOnly(True)
        copy_button = QtWidgets.QPushButton("Копировать HWID")
        copy_button.clicked.connect(lambda: QtWidgets.QApplication.clipboard().setText(self.hwid_edit.text()))
        hwid_row.addWidget(self.hwid_edit, 1)
        hwid_row.addWidget(copy_button)
        layout.addLayout(hwid_row)

        layout.addWidget(QtWidgets.QLabel("Ключ активации"))
        self.key_edit = QtWidgets.QPlainTextEdit()
        self.key_edit.setPlaceholderText("Вставьте ключ активации…")
        self.key_edit.setMinimumHeight(145)
        layout.addWidget(self.key_edit)

        buttons = QtWidgets.QHBoxLayout()
        buttons.addStretch(1)
        exit_button = QtWidgets.QPushButton("Выход")
        activate_button = QtWidgets.QPushButton("Активировать")
        activate_button.setDefault(True)
        exit_button.clicked.connect(self.reject)
        activate_button.clicked.connect(self._activate)
        buttons.addWidget(exit_button)
        buttons.addWidget(activate_button)
        layout.addLayout(buttons)

    def _activate(self):
        token = self.key_edit.toPlainText().strip()
        if not token:
            QtWidgets.QMessageBox.warning(self, "MARK 2 PRO", "Вставьте ключ активации.")
            return
        try:
            self.license_info = save_token(token)
        except LicenseError as exc:
            QtWidgets.QMessageBox.critical(self, "MARK 2 PRO", str(exc))
            return
        QtWidgets.QMessageBox.information(
            self,
            "MARK 2 PRO",
            f"Активация выполнена.\nКлиент: {self.license_info.customer}",
        )
        self.accept()


def ensure_activated(parent=None) -> LicenseInfo | None:
    try:
        return validate_installed_license()
    except LicenseError as exc:
        dialog = ActivationDialog(str(exc), parent=parent)
        if dialog.exec() != QtWidgets.QDialog.DialogCode.Accepted:
            return None
        return dialog.license_info
