"""Builds a ZPL label from product data.

This is a 1:1 port of a hand-tuned reference template supplied by the user and
verified on a real ZD620 (canvas 1181x540 dots @ 300 dpi, i.e. 100x45.72mm): name on
top, price/unit on the left of the middle section, comparative price right-aligned
next to it, then a location line and a Code128 barcode on the bottom line. Positions
are stored as fractions of that reference canvas and re-applied to the actual
configured width_dots/height_dots, so at the default settings (100x45.72mm @ 300dpi)
this reproduces the reference template exactly; changing label size/DPI in Settings
scales everything proportionally.

The location line prints "<lokalizacja regału> / <symbol asortymentu>" (falls back to
just the symbol if the product has no location value set in Nexo).
"""
from __future__ import annotations

from labelprint.config.settings import PrinterSettings
from labelprint.db.source_repository import Product

_REF_WIDTH_DOTS = 1181
_REF_HEIGHT_DOTS = 540

_MARGIN_X_RATIO = 24 / _REF_WIDTH_DOTS

_NAME_Y_RATIO = 64 / _REF_HEIGHT_DOTS
_NAME_FONT_RATIO = 54 / _REF_HEIGHT_DOTS

_PRICE_Y_RATIO = 261 / _REF_HEIGHT_DOTS
_PRICE_FONT_RATIO = 92 / _REF_HEIGHT_DOTS

_CMP_X_RATIO = 650 / _REF_WIDTH_DOTS
_CMP_Y_RATIO = 269 / _REF_HEIGHT_DOTS
_CMP_FONT_RATIO = 52 / _REF_HEIGHT_DOTS

# Lokacja/symbol i kod kreskowy dzielą teraz jeden wiersz: tekst zajmuje ograniczony
# blok po lewej (nie może "wjechać" na kod kreskowy, bo ^FB go przycina/zawija),
# a kod kreskowy zaczyna się dalej po prawej i rośnie w prawo -- bezpieczne, bo nawet
# jeśli wyjdzie szerszy niż zakładano, nie nachodzi na tekst po swojej lewej stronie.
_BOTTOM_ROW_Y_RATIO = 392 / _REF_HEIGHT_DOTS  # odstęp od ceny/ceny porównawczej nad nim
_LOKACJA_FONT_RATIO = 38 / _REF_HEIGHT_DOTS
_LOKACJA_BLOCK_W_RATIO = 0.46

_BARCODE_X_RATIO = _CMP_X_RATIO  # wyrównany z ceną porównawczą nad nim
_BARCODE_RIGHT_PULLBACK_RATIO = 30 / _REF_WIDTH_DOTS  # minimalny odstęp od prawej krawędzi
_BARCODE_H_RATIO = 85 / _REF_HEIGHT_DOTS
_BARCODE_MODULE_WIDTH = 3  # ^BY moduł -- większy = szerszy/dłuższy kod kreskowy


def mm_to_dots(mm: float, dpi: int) -> int:
    return int(round(mm * dpi / 25.4))


def format_price(value: float) -> str:
    return f"{value:.2f}".replace(".", ",")


def _escape_zpl_text(text: str) -> str:
    # ^FD field data is terminated by the next ^ or ~ command, so strip characters
    # that would prematurely break a label if they ever appeared in a product name.
    return (text or "").replace("^", " ").replace("~", " ")


def build_label_zpl(product: Product, quantity: int, printer: PrinterSettings) -> str:
    dpi = printer.dpi
    width_dots = mm_to_dots(printer.width_mm, dpi)
    height_dots = mm_to_dots(printer.height_mm, dpi)

    margin_x = round(width_dots * _MARGIN_X_RATIO)
    name_block_w = width_dots - 2 * margin_x

    name_y = round(height_dots * _NAME_Y_RATIO)
    name_font_h = round(height_dots * _NAME_FONT_RATIO)

    price_y = round(height_dots * _PRICE_Y_RATIO)
    price_font_h = round(height_dots * _PRICE_FONT_RATIO)

    cmp_x = round(width_dots * _CMP_X_RATIO)
    cmp_y = round(height_dots * _CMP_Y_RATIO)
    cmp_font_h = round(height_dots * _CMP_FONT_RATIO)
    cmp_block_w = width_dots - margin_x - cmp_x

    bottom_row_y = round(height_dots * _BOTTOM_ROW_Y_RATIO)
    lokacja_font_h = round(height_dots * _LOKACJA_FONT_RATIO)
    lokacja_block_w = round(width_dots * _LOKACJA_BLOCK_W_RATIO) - margin_x

    barcode_x = round(width_dots * _BARCODE_X_RATIO) - round(width_dots * _BARCODE_RIGHT_PULLBACK_RATIO)
    barcode_h = round(height_dots * _BARCODE_H_RATIO)

    darkness = max(0, min(30, printer.darkness))
    # ~SD is an absolute darkness setter (unlike the relative ^MD), so sending it on
    # every label is safe and keeps prints consistent regardless of what darkness the
    # printer itself was last set to.
    lines = [f"~SD{darkness:02d}", "^XA", "^CI28", f"^PW{width_dots}", f"^LL{height_dots}"]
    if printer.cutter_enabled:
        # Cutter mode: printer cuts after every label (including every ^PQ copy).
        lines.append("^MMC")

    name = _escape_zpl_text(product.nazwa)
    lines.append(
        f"^FO{margin_x},{name_y}^A0N,{name_font_h},{name_font_h}"
        f"^FB{name_block_w},2,0,C^FD{name}^FS"
    )

    unit = (product.jednostka_sprzedazy or "").capitalize()
    price_text = _escape_zpl_text(f"{format_price(product.cena_brutto)}zł {unit}")
    lines.append(f"^FO{margin_x},{price_y}^A0N,{price_font_h},{price_font_h}^FD{price_text}^FS")

    if product.jednostka_porownawcza:
        cmp_text = _escape_zpl_text(
            f"{format_price(product.cena_porownawcza)} za 1 {product.jednostka_porownawcza.upper()}"
        )
        lines.append(
            f"^FO{cmp_x},{cmp_y}^A0N,{cmp_font_h},{cmp_font_h}"
            f"^FB{cmp_block_w},1,0,R^FD{cmp_text}^FS"
        )

    if product.lokacja:
        lokacja_text = f"{product.lokacja} / {product.symbol}"
    else:
        lokacja_text = product.symbol
    lokacja_text = _escape_zpl_text(lokacja_text)
    lines.append(
        f"^FO{margin_x},{bottom_row_y}^A0N,{lokacja_font_h},{lokacja_font_h}"
        f"^FB{lokacja_block_w},2,0,L^FD{lokacja_text}^FS"
    )

    if product.kod_kreskowy:
        lines.append(f"^BY{_BARCODE_MODULE_WIDTH},2,{barcode_h}")
        lines.append(f"^FO{barcode_x},{bottom_row_y}^BCN,{barcode_h},Y,N,N^FD{product.kod_kreskowy}^FS")

    lines.append(f"^PQ{max(1, quantity)}")
    lines.append("^XZ")
    return "\n".join(lines)
