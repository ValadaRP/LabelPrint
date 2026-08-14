"""Orchestrates: fetch product data -> compare with print history -> print or skip -> log."""
from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional

from labelprint.config.settings import PrinterSettings
from labelprint.db.history_repository import ACTION_ERROR, ACTION_PRINTED, ACTION_SKIPPED, HistoryRepository
from labelprint.db.source_repository import Product, SourceRepository
from labelprint.printer.zebra_client import ZebraClient
from labelprint.printer.zpl_builder import build_label_zpl


@dataclass
class PrintResult:
    product: Product
    printed: bool
    message: str
    error: bool = False


class PrintService:
    def __init__(
        self,
        source_repo: SourceRepository,
        history_repo: HistoryRepository,
        zebra_client: ZebraClient,
        printer_settings: PrinterSettings,
        user_name: str,
    ):
        self.source_repo = source_repo
        self.history_repo = history_repo
        self.zebra_client = zebra_client
        self.printer_settings = printer_settings
        self.user_name = user_name

    def print_product(self, product: Product, quantity: int, force: bool = True) -> PrintResult:
        if not force and not self.history_repo.has_price_changed(product):
            self.history_repo.insert_log(ACTION_SKIPPED, self.user_name, product, "Cena bez zmian - pominięto.")
            return PrintResult(product, printed=False, message="Cena bez zmian - pominięto.")

        try:
            zpl = build_label_zpl(product, quantity, self.printer_settings)
            self.zebra_client.send_zpl(zpl)
        except OSError as exc:
            message = f"Błąd drukowania: {exc}"
            self.history_repo.insert_log(ACTION_ERROR, self.user_name, product, message)
            return PrintResult(product, printed=False, message=message, error=True)

        self.history_repo.upsert_print_history(product, self.user_name)
        self.history_repo.insert_log(ACTION_PRINTED, self.user_name, product, f"Wydrukowano {quantity} szt.")
        return PrintResult(product, printed=True, message="Wydrukowano.")

    def print_selected(self, items: List[tuple[Product, int]]) -> List[PrintResult]:
        return [self.print_product(product, quantity, force=True) for product, quantity in items]

    def print_bulk_changed(self, cennik_tytul: str, limit: Optional[int] = None) -> List[PrintResult]:
        products = self.source_repo.get_active_products(cennik_tytul, limit=limit)
        history_map = self.history_repo.get_history_map(p.asortyment_id for p in products)

        results: List[PrintResult] = []
        for product in products:
            record = history_map.get(product.asortyment_id)
            changed = record is None or round(record.cena_brutto, 2) != round(product.cena_brutto, 2)
            if not changed:
                self.history_repo.insert_log(ACTION_SKIPPED, self.user_name, product, "Cena bez zmian.")
                results.append(PrintResult(product, printed=False, message="Cena bez zmian."))
                continue
            results.append(self.print_product(product, quantity=1, force=True))
        return results
