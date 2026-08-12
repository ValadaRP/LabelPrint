"""Builds a ZPL label from product data."""
from __future__ import annotations

from labelprint.config.settings import PrinterSettings
from labelprint.db.source_repository import Product

_VALID_EAN_LENGTHS = (8, 12, 13)


def mm_to_dots(mm: float, dpi: int) -> int:
    return int(round(mm * dpi / 25.4))


def is_valid_ean(code: str) -> bool:
    return bool(code) and code.isdigit() and len(code) in _VALID_EAN_LENGTHS


def format_price(value: float) -> str:
    return f"{value:.2f}".replace(".", ",") + " zł"


def _escape_zpl_text(text: str) -> str:
    # ^FD field data is terminated by the next ^ or ~ command, so strip characters
    # that would prematurely break a label if they ever appeared in a product name.
    return (text or "").replace("^", " ").replace("~", " ")


def build_label_zpl(product: Product, quantity: int, printer: PrinterSettings) -> str:
    """Lays the label out top-to-bottom, using the full label area: a (up to 2-line)
    centered name, a large centered price, an optional centered comparative price, and
    a barcode filling the remaining height. Every size is derived from mm so it scales
    automatically with the configured label size / DPI.
    """
    dpi = printer.dpi
    width_dots = mm_to_dots(printer.width_mm, dpi)
    height_dots = mm_to_dots(printer.height_mm, dpi)
    margin = mm_to_dots(3, dpi)
    gap = mm_to_dots(1.5, dpi)
    usable_width = max(width_dots - 2 * margin, 1)

    lines = ["^XA", "^CI28", f"^PW{width_dots}", f"^LL{height_dots}", "^LH0,0"]
    if printer.cutter_enabled:
        # Cutter mode: printer cuts after every label (including every ^PQ copy).
        lines.append("^MMC")

    y = margin
    name_font_h = mm_to_dots(5, dpi)
    name = _escape_zpl_text(product.nazwa)
    lines.append(
        f"^FO{margin},{y}^A0N,{name_font_h},{name_font_h}"
        f"^FB{usable_width},2,0,C,0^FD{name}^FS"
    )
    y += name_font_h * 2 + gap

    price_font_h = mm_to_dots(13, dpi)
    unit_suffix = f"/{product.jednostka_sprzedazy}" if product.jednostka_sprzedazy else ""
    price_text = _escape_zpl_text(f"{format_price(product.cena_brutto)}{unit_suffix}")
    lines.append(
        f"^FO{margin},{y}^A0N,{price_font_h},{price_font_h}"
        f"^FB{usable_width},1,0,C,0^FD{price_text}^FS"
    )
    y += price_font_h + gap

    if product.jednostka_porownawcza and product.jednostka_porownawcza != product.jednostka_sprzedazy:
        cmp_font_h = mm_to_dots(4, dpi)
        cmp_text = _escape_zpl_text(
            f"{format_price(product.cena_porownawcza)}/{product.jednostka_porownawcza}"
        )
        lines.append(
            f"^FO{margin},{y}^A0N,{cmp_font_h},{cmp_font_h}"
            f"^FB{usable_width},1,0,C,0^FD{cmp_text}^FS"
        )
        y += cmp_font_h + gap

    if product.kod_kreskowy and is_valid_ean(product.kod_kreskowy):
        barcode_h = max(height_dots - y - margin - mm_to_dots(3, dpi), mm_to_dots(8, dpi))
        lines.append(f"^BY3,3,{barcode_h}")
        lines.append(f"^FO{margin},{y}^BEN,{barcode_h},Y,N^FD{product.kod_kreskowy}^FS")

    lines.append(f"^PQ{max(1, quantity)}")
    lines.append("^XZ")
    return "\n".join(lines)
