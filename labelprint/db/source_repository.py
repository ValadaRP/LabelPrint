"""Queries against the Comarch Nexo ERP database.

Adapted from a query supplied by the user that fixed a real bug in the unit-conversion
factor: it must be resolved between the "podstawowa" (base) unit and the "porównawcza"
(comparative) unit, not between "sprzedaży" (sales) and "porównawcza" as the very first
version of this query did. Kept from the app's existing infrastructure:
  - work for many products instead of one hardcoded Symbol,
  - expose a stable product key (AsortymentId / Symbol),
  - accept the price list name (Cennik.Tytul) as a parameter -- the user's version
    hardcoded a numeric Cennik_Id, which would break the app's Settings -> Cennik
    dropdown, so this keeps selecting by name instead,
  - de-duplicate the barcode / comparative-unit / base-unit joins with OUTER APPLY so
    each product yields exactly one row, even if it has several unit mappings,
  - the barcode (KodyKreskowe) join, which was missing from the user's version but is
    required to print the barcode on the label.

NOTE: the schema prefix in the original queries ("Nexo_TestSpozywka" / "Nexo_Spozywka")
was a specific database name. That has been dropped here -- table names are only
"ModelDanychContainer.<table>" so the query runs against whatever database is configured
in Settings (test or production).

NOTE: `a.isInRecycleBin = 0` (not-deleted/active flag) -- confirmed by the user's latest
query, matches what we already had.

NOTE: the "Lokalizacja (regał)" join reads the custom field `apwaa.I5` (Asortymenty_
PolaWlasneAsortyment_Adv2) resolved through PozycjeSlownikowWlasnych.Wartosc, as supplied
by the user. The "I5" column name is specific to this Nexo instance's custom-field layout.

NOTE: `WAREHOUSE_ID` (StanyMagazynowe.Magazyn_Id) is specific to the user's Nexo instance
(given as 100000). Adjust in one place if printing labels for a different warehouse/company.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional

import pyodbc

# Adjust this single condition if the real "active/not deleted" column differs.
ACTIVE_FLAG_CONDITION = "a.isInRecycleBin = 0"

# Adjust if labels should reflect stock from a different Nexo warehouse.
WAREHOUSE_ID = 100000

# Dostępna ilość w jednostce sprzedaży (nie przeliczana) -- każdy składnik osobno
# zabezpieczony COALESCE, żeby pojedyncza wartość NULL (np. brak rezerwacji) nie
# zerowała całego wyniku, tylko brakujący produkt (brak wiersza StanyMagazynowe w ogóle).
_STOCK_EXPRESSION = """CASE
        WHEN (
            COALESCE(sm.IloscDostepna, 0)
            - COALESCE(sm.IloscZarezerwowanaIlosciowo, 0)
            - COALESCE(sm.IloscZadysponowana, 0)
            - COALESCE(sm.IloscZarezerwowanaDostawowo, 0)
        ) <= 0
        THEN 0
        ELSE
            COALESCE(sm.IloscDostepna, 0)
            - COALESCE(sm.IloscZarezerwowanaIlosciowo, 0)
            - COALESCE(sm.IloscZadysponowana, 0)
            - COALESCE(sm.IloscZarezerwowanaDostawowo, 0)
    END"""

_BASE_QUERY = f"""
SELECT {{top_clause}}
    a.Id AS AsortymentId,
    a.Symbol,
    a.Nazwa,
    lokacja.Wartosc AS LokalizacjaRegal,
    jmSprzedazy.Symbol AS JednostkaSprzedazy,
    kk.Kod AS KodKreskowy,
    jmPorownawcza.Symbol AS JednostkaPorownawcza,
    przelicznik.LiczbaJednostkiNadrzednej AS Przelicznik,
    CAST(pc.CenaBrutto AS DECIMAL(18,2)) AS CenaBrutto,
    CASE
        WHEN jmaSprzedazy.JednostkaMiary_Id <> jmaPorownawczaSel.JednostkaMiary_Id
             AND przelicznik.LiczbaJednostkiNadrzednej IS NOT NULL
        THEN CAST(pc.CenaBrutto * przelicznik.LiczbaJednostkiNadrzednej AS DECIMAL(18,2))
        ELSE CAST(pc.CenaBrutto AS DECIMAL(18,2))
    END AS CenaPorownawcza,
    {_STOCK_EXPRESSION} AS Stan
FROM ModelDanychContainer.Asortymenty a
-- SPRZEDAŻ (zakładamy jedną jednostkę sprzedaży na produkt, więc bez dedup TOP 1)
INNER JOIN ModelDanychContainer.JednostkiMiarAsortymentow jmaSprzedazy
    ON jmaSprzedazy.AsortymentSprzedazy_Id = a.Id
INNER JOIN ModelDanychContainer.JednostkiMiar jmSprzedazy
    ON jmSprzedazy.Id = jmaSprzedazy.JednostkaMiary_Id
-- PORÓWNAWCZA (opcjonalna -- LEFT/OUTER APPLY, żeby brak jej konfiguracji nie ukrywał produktu)
OUTER APPLY (
    SELECT TOP 1 jmap.Id, jmap.JednostkaMiary_Id
    FROM ModelDanychContainer.JednostkiMiarAsortymentow jmap
    WHERE jmap.AsortymentPorownawczy_Id = a.Id
    ORDER BY jmap.Id
) jmaPorownawczaSel
LEFT JOIN ModelDanychContainer.JednostkiMiar jmPorownawcza
    ON jmPorownawcza.Id = jmaPorownawczaSel.JednostkaMiary_Id
-- PODSTAWOWA (opcjonalna -- potrzebna tylko do poprawnego przelicznika sprzedaż<->porównawcza)
OUTER APPLY (
    SELECT TOP 1 jmab.Id, jmab.JednostkaMiary_Id
    FROM ModelDanychContainer.JednostkiMiarAsortymentow jmab
    WHERE jmab.AsortymentPodstawowej_Id = a.Id
    ORDER BY jmab.Id
) jmaPodstawowaSel
-- PRZELICZNIK: między jednostką PODSTAWOWĄ a PORÓWNAWCZĄ (nie sprzedaży -- to był błąd
-- w poprzedniej wersji zapytania, poprawiony przez użytkownika)
OUTER APPLY (
    SELECT TOP 1 p.LiczbaJednostkiNadrzednej
    FROM ModelDanychContainer.PrzelicznikiJednostekMiarAsortymentu p
    WHERE p.JednostkaNadrzedna_Id = jmaPodstawowaSel.Id
      AND p.JednostkaPodrzedna_Id = jmaPorownawczaSel.Id
    ORDER BY p.Id
) przelicznik
-- LOKALIZACJA (regał) z pól własnych asortymentu
LEFT JOIN ModelDanychContainer.Asortymenty_PolaWlasneAsortyment_Adv2 apwaa
    ON apwaa.Id = a.Id
LEFT JOIN ModelDanychContainer.PozycjeSlownikowWlasnych lokacja
    ON lokacja.Id = apwaa.I5
-- STAN MAGAZYNOWY w wybranym magazynie
LEFT JOIN ModelDanychContainer.StanyMagazynowe sm
    ON sm.Asortyment_Id = a.Id AND sm.Magazyn_Id = {WAREHOUSE_ID}
-- KOD KRESKOWY jednostki sprzedaży (dedup TOP 1 -- produkt może mieć ich kilka)
OUTER APPLY (
    SELECT TOP 1 kk2.Kod
    FROM ModelDanychContainer.KodyKreskowe kk2
    WHERE kk2.JednostkaMiaryAsortymentuZKodemPodstawowym_Id = jmaSprzedazy.Id
    ORDER BY kk2.Id
) kk
-- CENNIK: po nazwie (Tytul), zgodnie z wyborem w Ustawieniach -> Cennik.
-- NIE ograniczamy dodatkowo po JednostkaMiaryAsortymentu_Id -- w praktyce ten wiersz
-- cennika nie zawsze wskazuje dokładnie na jmaSprzedazy.Id, mimo że to ta sama jednostka
-- sprzedaży, a taki dodatkowy warunek potrafił całkowicie ukryć produkt z wyników.
LEFT JOIN ModelDanychContainer.PozycjeCennika pc
    ON pc.Asortyment_Id = a.Id
INNER JOIN ModelDanychContainer.Cenniki c
    ON c.Id = pc.Cennik_Id
WHERE c.Tytul = '{{cennik_literal}}'
  AND {ACTIVE_FLAG_CONDITION}
  {{extra_where}}
  {{stock_where}}
ORDER BY a.Nazwa
"""

_STOCK_ONLY_WHERE = f"AND ({_STOCK_EXPRESSION}) > 0"


def _escape_sql_literal(value: str) -> str:
    """Escapes a value for safe inline use as a T-SQL string literal (doubles quotes).

    Used instead of `?` parameter binding for this specific query: with its many
    OUTER APPLY blocks, ODBC Driver 17 has been observed to mis-prepare the statement
    and report "COUNT field incorrect or syntax error" (SQLSTATE 07002) even when the
    number of `?` markers matches the number of bound parameters exactly. Inlining the
    (low-risk, app-controlled -- price list name, search box text) values as escaped
    literals sidesteps the driver's parameter-count handling entirely.
    """
    return (value or "").replace("'", "''")


@dataclass
class Product:
    asortyment_id: int
    symbol: str
    nazwa: str
    jednostka_sprzedazy: str
    kod_kreskowy: Optional[str]
    jednostka_porownawcza: Optional[str]
    przelicznik: Optional[float]
    cena_brutto: float
    cena_porownawcza: float
    lokacja: Optional[str] = None
    stan_magazynowy: Optional[float] = None

    @classmethod
    def from_row(cls, row) -> "Product":
        return cls(
            asortyment_id=row.AsortymentId,
            symbol=row.Symbol,
            nazwa=row.Nazwa,
            jednostka_sprzedazy=row.JednostkaSprzedazy,
            kod_kreskowy=row.KodKreskowy,
            jednostka_porownawcza=row.JednostkaPorownawcza,
            przelicznik=float(row.Przelicznik) if row.Przelicznik is not None else None,
            cena_brutto=float(row.CenaBrutto),
            cena_porownawcza=float(row.CenaPorownawcza),
            lokacja=row.LokalizacjaRegal,
            stan_magazynowy=float(row.Stan) if row.Stan is not None else None,
        )


class SourceRepository:
    def __init__(self, connection: pyodbc.Connection):
        self._conn = connection

    def search_products(
        self, term: str, cennik_tytul: str, limit: Optional[int] = 200, only_in_stock: bool = False
    ) -> List[Product]:
        like_term = _escape_sql_literal(f"%{term}%")
        query = _BASE_QUERY.format(
            top_clause=f"TOP ({limit})" if limit else "",
            extra_where=(
                f"AND (a.Nazwa LIKE '{like_term}' OR a.Symbol LIKE '{like_term}' OR kk.Kod LIKE '{like_term}')"
            ),
            stock_where=_STOCK_ONLY_WHERE if only_in_stock else "",
            cennik_literal=_escape_sql_literal(cennik_tytul),
        )
        cursor = self._conn.cursor()
        cursor.execute(query)
        return [Product.from_row(row) for row in cursor.fetchall()]

    def get_active_products(
        self, cennik_tytul: str, only_in_stock: bool = False, limit: Optional[int] = None
    ) -> List[Product]:
        query = _BASE_QUERY.format(
            top_clause=f"TOP ({limit})" if limit else "",
            extra_where="",
            stock_where=_STOCK_ONLY_WHERE if only_in_stock else "",
            cennik_literal=_escape_sql_literal(cennik_tytul),
        )
        cursor = self._conn.cursor()
        cursor.execute(query)
        return [Product.from_row(row) for row in cursor.fetchall()]

    def get_price_lists(self) -> List[str]:
        cursor = self._conn.cursor()
        cursor.execute("SELECT Tytul FROM ModelDanychContainer.Cenniki ORDER BY Tytul")
        return [row.Tytul for row in cursor.fetchall()]
