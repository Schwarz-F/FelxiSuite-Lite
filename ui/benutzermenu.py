"""Gemeinsames Benutzermenü der Sidebar- und Ribbon-Shell."""
from PySide6.QtWidgets import QMenu


def benutzermenu_einrichten(shell):
    shell.user_menu = QMenu(shell.user_btn)
    shell.act_profil = shell.user_menu.addAction("Benutzerprofil bearbeiten")
    shell.act_passwort = shell.user_menu.addAction("Passwort ändern")
    shell.user_menu.addSeparator()
    shell.user_menu.addAction("Anwendung sperren", lambda: shell.sperren_requested.emit())
    shell.user_menu.addAction("Abmelden", lambda: shell.logout_requested.emit())

    def _user_menu_oeffnen(event):
        shell.user_menu.exec(
            shell.user_btn.mapToGlobal(shell.user_btn.rect().bottomLeft()))
        event.accept()

    shell.user_btn.mouseReleaseEvent = _user_menu_oeffnen
