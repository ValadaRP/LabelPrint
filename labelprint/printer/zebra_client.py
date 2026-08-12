"""Raw TCP/ZPL communication with the Zebra ZD620 (or any ZPL printer listening on a socket)."""
from __future__ import annotations

import socket
from typing import Tuple

from labelprint.config.settings import PrinterSettings


class ZebraClient:
    def __init__(self, ip: str, port: int = 9100, timeout_s: float = 5.0):
        self.ip = ip
        self.port = port
        self.timeout_s = timeout_s

    @classmethod
    def from_settings(cls, settings: PrinterSettings) -> "ZebraClient":
        return cls(settings.ip, settings.port, settings.timeout_s)

    def send_zpl(self, zpl: str) -> None:
        with socket.create_connection((self.ip, self.port), timeout=self.timeout_s) as sock:
            sock.sendall(zpl.encode("utf-8"))

    def check_status(self) -> Tuple[bool, str]:
        """Opens a connection and sends the ZPL host-status query (~HS)."""
        try:
            with socket.create_connection((self.ip, self.port), timeout=self.timeout_s) as sock:
                sock.sendall(b"~HS")
                sock.settimeout(self.timeout_s)
                try:
                    data = sock.recv(4096)
                except socket.timeout:
                    data = b""
            if data:
                return True, data.decode("ascii", errors="replace").strip()
            return True, "Połączono z drukarką (brak odpowiedzi na ~HS)."
        except OSError as exc:
            return False, f"Błąd połączenia z drukarką: {exc}"
