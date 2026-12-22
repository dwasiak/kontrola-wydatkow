"""Grupowanie transakcji po koncie kontrahenta, nazwie kontrahenta i opisie."""

from __future__ import annotations

import pandas as pd

UNCATEGORIZED = "Nieskategoryzowane"
EMPTY = "(brak)"

# klucz -> (etykieta, kolumna transakcji, nazwa kolumny w wyniku)
GROUP_FIELDS: dict[str, tuple[str, str, str]] = {
    "iban": ("Konto kontrahenta (IBAN)", "counterparty_iban", "Konto kontrahenta"),
    "counterparty": ("Kontrahent", "counterparty_name", "Kontrahent"),
    "purpose": ("Opis", "purpose", "Opis"),
}


def simplify_text(value, *, cut_at_slash: bool) -> str:
    """Usuwa slowa z cyframi (numery terminali, daty, godziny) i nadmiarowe spacje.

    ``REWE SAGT DANKE. 46400410/Neue Indus/Moosburg`` -> ``REWE SAGT DANKE.``
    """
    if not isinstance(value, str) or not value.strip():
        return ""
    text = value.split("/")[0] if cut_at_slash else value
    return " ".join(w for w in text.split() if not any(ch.isdigit() for ch in w))


def group_key_column(df: pd.DataFrame, field: str, full_text: bool) -> pd.Series:
    _, column, _ = GROUP_FIELDS[field]
    values = df[column]
    if field == "iban" or full_text:
        out = values.fillna("").astype(str).str.strip()
    else:
        out = values.map(lambda v: simplify_text(v, cut_at_slash=(field == "counterparty")))
    return out.replace("", EMPTY)


def group_transactions(df: pd.DataFrame, fields: list[str], full_text: bool = False) -> pd.DataFrame:
    """Zwraca grupy z agregatami i lista ``transaction_ids`` kazdej grupy."""
    if not fields:
        raise ValueError("Wybierz co najmniej jedno pole grupowania")
    key_columns = [GROUP_FIELDS[f][2] for f in fields]
    work = df.assign(**{GROUP_FIELDS[f][2]: group_key_column(df, f, full_text) for f in fields})
    work = work.assign(
        _rule=work.rule_id.where(work.manual_category_id.isna()),
        _uncat=(work.category == UNCATEGORIZED).astype(int),
    )
    grouped = work.groupby(key_columns, dropna=False, sort=False)
    result = grouped.agg(
        Suma=("amount", "sum"),
        Liczba=("amount", "size"),
        Pierwsza=("booking_date", "min"),
        Ostatnia=("booking_date", "max"),
        Reguly=("_rule", "nunique"),
        Kategorie=("category", "nunique"),
        Bez_kategorii=("_uncat", "sum"),
        _category=("category", "first"),
        _group=("category_group", "first"),
        _currency=("currency", "first"),
        transaction_ids=("transaction_id", list),
    ).reset_index()
    single = result.Kategorie == 1
    result["Kategoria"] = result._category.where(single, "(rozne)")
    result["Grupa kategorii"] = result._group.where(single, "(rozne)")
    result = result.drop(columns=["_category", "_group"]).rename(
        columns={"Bez_kategorii": "Bez kategorii", "Reguly": "Reguly", "_currency": "Waluta"}
    )
    # Domyslnie najwieksze kwoty (wydatki i wplywy) na gorze.
    order = result.Suma.abs().sort_values(ascending=False, kind="stable").index
    return result.loc[order].reset_index(drop=True)


def resolve_active_selection(
    previous: dict, rendered: set, current: dict, active
) -> tuple[dict, object]:
    """Ustala, ktore z zaznaczen w kilku tabelach jest aktywne (ostatnio klikniete).

    ``previous`` - zaznaczenia z poprzedniego przebiegu {tabela: wartosc},
    ``rendered`` - tabele widoczne teraz, ``current`` - ich obecne zaznaczenia,
    ``active`` - poprzednio aktywna tabela. Zaznaczenia tabel niewidocznych (zwinietych)
    sa zachowywane, wiec ich ponowne pokazanie nie jest traktowane jak klikniecie.
    Zwraca (nowy stan, aktywna tabela albo None).
    """
    state = {k: v for k, v in previous.items() if k not in rendered}
    state.update(current)
    changed = [k for k, v in current.items() if previous.get(k) != v]
    if changed:
        active = changed[-1]
    if active not in current:
        active = None
    return state, active
