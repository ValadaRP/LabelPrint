"""Queries against the Comarch Nexo ERP database.

Based on the user-provided query, generalized to:
  - work for many products instead of one hardcoded Symbol,
  - expose a stable product key (AsortymentId / Symbol),
  - accept the price list name (Cennik.Tytul) as a parameter,
  - de-duplicate the barcode / comparative-unit joins with OUTER/CROSS APPLY so each
    product yields exactly one row, even if it has several barcodes or unit mappings.

NOTE: the schema prefix in the original query ("Nexo_TestSpozywka" / "Nexo_Spozywka") was
a specific database name. That has been dropped here -- table names are only
"ModelDanychContainer.<table>" so the query runs against whatever database is configured
in Settings (test or production).

NOTE: `a.IsInRecycleBin = 0` is a best-effort guess at the "not deleted/active" column name
described by the user. Verify it against the real schema (see ACTIVE_FLAG_CONDITION below) and
adjust in one place if the real column/name differs.

NOTE: the "Lokalizacja (regał)" join reads the custom field `apwaa.I5` (Asortymenty_
PolaWlasneAsortyment_Adv2) resolved through PozycjeSlownikowWlasnych.Wartosc, as supplied by
the user. The "I5" column name is specific to this Nexo instance's custom-field layout.

NOTE: `WAREHOUSE_ID` (StanyMagazynowe.Magazyn_Id) is specific to the user's Nexo instance
(given as 100000). Adjust in one place if printing labels for a different warehouse/company.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional

import pyodbc

# Adjust this single condition if the real "active/not deleted" column differs.
ACTIVE_FLAG_CONDITION = "a.IsInRecycleBin = 0"

# Adjust if labels should reflect stock from a different Nexo warehouse.
WAREHOUSE_ID = 100000

# Dostępna ilość (jednostka sprzedaży), przeliczona na jednostkę porównawczą gdy ma to
# sens (tak jak w zapytaniu użytkownika) -- używana zarówno w SELECT jak i (opcjonalnie)
# w WHERE przy filtrowaniu "tylko na stanie".
_STOCK_EXPRESSION = """CASE
        WHEN (sm.IloscDostepna - sm.IloscZarezerwowanaIlosciowo - sm.IloscZadysponowana - sm.IloscZarezerwowanaDostawowo) <= 0 THEN 0
        WHEN pjma.LiczbaJednostkiNadrzednej IS NOT NULL AND pjma.LiczbaJednostkiNadrzednej > 0
             AND jm.Id <> jm2.Id
        THEN (sm.IloscDostepna - sm.IloscZarezerwowanaIlosciowo - sm.IloscZadysponowana - sm.IloscZarezerwowanaDostawowo) / pjma.LiczbaJednostkiNadrzednej
        ELSE COALESCE(sm.IloscDostepna - sm.IloscZarezerwowanaIlosciowo - sm.IloscZadysponowana - sm.IloscZarezerwowanaDostawowo, 0)
    END"""

_BASE_QUERY = f"""
SELECT {{top_clause}}
    a.Id AS AsortymentId,
    a.Symbol,
    a.Nazwa,
    lokacja.Wartosc AS LokalizacjaRegal,
    jm.Symbol AS JednostkaSprzedazy,
    kk.Kod AS KodKreskowy,
    jm2.Symbol AS JednostkaPorownawcza,
    pjma.LiczbaJednostkiNadrzednej AS Przelicznik,
    CAST(pc.CenaBrutto AS DECIMAL(18,2)) AS CenaBrutto,
    CASE
        WHEN jma.JednostkaMiary_Id <> jma2sel.JednostkaMiary_Id
             AND pjma.LiczbaJednostkiNadrzednej IS NOT NULL
        THEN CAST(pc.CenaBrutto * pjma.LiczbaJednostkiNadrzednej AS DECIMAL(18,2))
        ELSE CAST(pc.CenaBrutto AS DECIMAL(18,2))
    END AS CenaPorownawcza,
    {_STOCK_EXPRESSION} AS Stan
FROM ModelDanychContainer.Asortymenty a
INNER JOIN ModelDanychContainer.JednostkiMiarAsortymentow jma
    ON a.Id = jma.AsortymentSprzedazy_Id
INNER JOIN ModelDanychContainer.JednostkiMiar jm
    ON jma.JednostkaMiary_Id = jm.Id
-- lokalizacja (regał) z pól własnych asortymentu
INNER JOIN ModelDanychContainer.Asortymenty_PolaWlasneAsortyment_Adv2 apwaa
    ON a.Id = apwaa.Id
LEFT JOIN ModelDanychContainer.PozycjeSlownikowWlasnych lokacja
    ON lokacja.Id = apwaa.I5
-- stan magazynowy w wybranym magazynie
LEFT JOIN ModelDanychContainer.StanyMagazynowe sm
    ON sm.Asortyment_Id = a.Id AND sm.Magazyn_Id = {WAREHOUSE_ID}
OUTER APPLY (
    SELECT TOP 1 kk2.Kod
    FROM ModelDanychContainer.KodyKreskowe kk2
    WHERE kk2.JednostkaMiaryAsortymentuZKodemPodstawowym_Id = jma.Id
    ORDER BY kk2.Id
) kk
OUTER APPLY (
    SELECT TOP 1 jma2b.Id, jma2b.JednostkaMiary_Id
    FROM ModelDanychContainer.JednostkiMiarAsortymentow jma2b
    WHERE jma2b.AsortymentPorownawczy_Id = a.Id
    ORDER BY jma2b.Id
) jma2sel
LEFT JOIN ModelDanychContainer.JednostkiMiar jm2
    ON jma2sel.JednostkaMiary_Id = jm2.Id
OUTER APPLY (
    SELECT TOP 1 pjma2.LiczbaJednostkiNadrzednej
    FROM ModelDanychContainer.PrzelicznikiJednostekMiarAsortymentu pjma2
    WHERE (pjma2.JednostkaNadrzedna_Id = jma.Id AND pjma2.JednostkaPodrzedna_Id = jma2sel.Id)
       OR (pjma2.JednostkaNadrzedna_Id = jma2sel.Id AND pjma2.JednostkaPodrzedna_Id = jma.Id)
    ORDER BY pjma2.Id
) pjma
INNER JOIN ModelDanychContainer.PozycjeCennika pc
    ON pc.Asortyment_Id = a.Id
INNER JOIN ModelDanychContainer.Cenniki c
    ON c.Id = pc.Cennik_Id
WHERE c.Tytul = ?
  AND {ACTIVE_FLAG_CONDITION}
  {{extra_where}}
  {{stock_where}}
ORDER BY a.Nazwa
"""

_STOCK_ONLY_WHERE = f"AND ({_STOCK_EXPRESSION}) > 0"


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
        self, term: str, cennik_tytul: str, limit: int = 200, only_in_stock: bool = False
    ) -> List[Product]:
        query = _BASE_QUERY.format(
            top_clause=f"TOP ({limit})",
            extra_where="AND (a.Nazwa LIKE ? OR a.Symbol LIKE ? OR kk.Kod LIKE ?)",
            stock_where=_STOCK_ONLY_WHERE if only_in_stock else "",
        )
        like_term = f"%{term}%"
        cursor = self._conn.cursor()
        cursor.execute(query, cennik_tytul, like_term, like_term, like_term)
        return [Product.from_row(row) for row in cursor.fetchall()]

    def get_active_products(
        self, cennik_tytul: str, only_in_stock: bool = False, limit: Optional[int] = None
    ) -> List[Product]:
        query = _BASE_QUERY.format(
            top_clause=f"TOP ({limit})" if limit else "",
            extra_where="",
            stock_where=_STOCK_ONLY_WHERE if only_in_stock else "",
        )
        cursor = self._conn.cursor()
        cursor.execute(query, cennik_tytul)
        return [Product.from_row(row) for row in cursor.fetchall()]

    def get_price_lists(self) -> List[str]:
        cursor = self._conn.cursor()
        cursor.execute("SELECT Tytul FROM ModelDanychContainer.Cenniki ORDER BY Tytul")
        return [row.Tytul for row in cursor.fetchall()]
