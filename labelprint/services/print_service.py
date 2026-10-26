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


@dataclass
class ChangedProduct:
    product: Product
    previous_cena_brutto: float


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
        """Drukuje tylko produkty, które już miały wcześniej wydrukowaną etykietę
        (mają wpis w historii) i od tamtej pory zmieniła się ich cena. Produkty nigdy
        wcześniej niedrukowane są pomijane -- to nie jest tryb "wydrukuj cały katalog".
        """
        products = self.source_repo.get_active_products(cennik_tytul, limit=limit)
        history_map = self.history_repo.get_history_map(p.asortyment_id for p in products)

        results: List[PrintResult] = []
        for product in products:
            record = history_map.get(product.asortyment_id)
            if record is None:
                self.history_repo.insert_log(
                    ACTION_SKIPPED, self.user_name, product, "Nigdy wcześniej niedrukowane - pominięto."
                )
                results.append(PrintResult(product, printed=False, message="Nigdy wcześniej niedrukowane - pominięto."))
                continue
            if round(record.cena_brutto, 2) == round(product.cena_brutto, 2):
                self.history_repo.insert_log(ACTION_SKIPPED, self.user_name, product, "Cena bez zmian.")
                results.append(PrintResult(product, printed=False, message="Cena bez zmian."))
                continue
            results.append(self.print_product(product, quantity=1, force=True))
        return results

    def get_changed_products(self, cennik_tytul: str, limit: Optional[int] = None) -> List[ChangedProduct]:
        """Read-only listing (no logging) of products already printed before whose price
        has since changed -- used by the "Zmienione ceny" tab. Same filtering rule as
        print_bulk_changed, but doesn't print anything, just returns the list to browse.
        """
        products = self.source_repo.get_active_products(cennik_tytul, limit=limit)
        history_map = self.history_repo.get_history_map(p.asortyment_id for p in products)

        changed: List[ChangedProduct] = []
        for product in products:
            record = history_map.get(product.asortyment_id)
            if record is None:
                continue
            if round(record.cena_brutto, 2) == round(product.cena_brutto, 2):
                continue
            changed.append(ChangedProduct(product, record.cena_brutto))
        return changed
