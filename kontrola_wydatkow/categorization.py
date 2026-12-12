"""Silnik regul kategorii.

Regula pasuje do transakcji, gdy WSZYSTKIE jej wypelnione warunki sa spelnione:

- ``counterparty_ibans``    - IBAN kontrahenta jest na liscie
- ``counterparty_keywords`` - nazwa kontrahenta zawiera jedno ze slow
- ``purpose_keywords``      - opis (Verwendungszweck) zawiera jedno ze slow
- ``any_text_keywords``     - nazwa kontrahenta LUB opis zawiera jedno ze slow
- ``booking_text_keywords`` - typ operacji (np. KARTENZAHLUNG) zawiera jedno ze slow
- ``amount_sign``           - ``-`` tylko obciazenia, ``+`` tylko uznania
- ``amount_min/amount_max`` - zakres kwoty bezwzglednej

Listy sa oddzielane srednikiem. Porownanie ignoruje wielkosc liter, polskie
i niemieckie znaki diakrytyczne (``ü`` = ``ue`` = ``u``) oraz nadmiarowe spacje.
Reguly sa sprawdzane od najnizszego priorytetu; wygrywa pierwsza pasujaca.
Reczne przypisanie kategorii do transakcji ma zawsze pierwszenstwo przed regulami.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from decimal import Decimal
from typing import Iterable, Mapping, Sequence

_GERMAN = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})


def normalize_text(value: str | None) -> str:
    """Tekst do porownan: male litery, bez diakrytykow, pojedyncze spacje.

    Umlauty sa zamieniane na dwuznaki (``ü`` -> ``ue``), a dodatkowo slowo
    kluczowe jest dopasowywane tez w wariancie bez ``e`` (patrz ``_variants``),
    bo banki zapisuja raz ``Muenchen``, a raz ``Munchen``.
    """
    if not isinstance(value, str):
        return ""
    text = value.casefold().translate(_GERMAN)
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return " ".join(text.replace("ł", "l").split())


def split_list(value: str | None) -> list[str]:
    if not value:
        return []
    return [part.strip() for part in str(value).replace("\n", ";").split(";") if part.strip()]


def _variants(keyword: str) -> set[str]:
    base = normalize_text(keyword)
    simple = base.replace("ae", "a").replace("oe", "o").replace("ue", "u")
    return {base, simple} - {""}


def _normalize_iban(value: str | None) -> str:
    if not isinstance(value, str):
        return ""
    return "".join(value.split()).upper()


@dataclass(frozen=True)
class Rule:
    rule_id: int
    category_id: int
    priority: int = 100
    name: str = ""
    counterparty_ibans: frozenset[str] = frozenset()
    counterparty_keywords: tuple[frozenset[str], ...] = ()
    purpose_keywords: tuple[frozenset[str], ...] = ()
    any_text_keywords: tuple[frozenset[str], ...] = ()
    booking_text_keywords: tuple[frozenset[str], ...] = ()
    amount_sign: str | None = None
    amount_min: Decimal | None = None
    amount_max: Decimal | None = None

    @classmethod
    def from_row(cls, row: Mapping) -> "Rule":
        row = {k: (None if isinstance(v, float) and v != v else v) for k, v in dict(row).items()}

        def keywords(field: str) -> tuple[frozenset[str], ...]:
            return tuple(frozenset(_variants(k)) for k in split_list(row.get(field)) if _variants(k))

        def dec(field: str) -> Decimal | None:
            value = row.get(field)
            if value is None or value == "":
                return None
            return Decimal(str(value))

        sign = str(row.get("amount_sign") or "").strip() or None
        return cls(
            rule_id=int(row["rule_id"]),
            category_id=int(row["category_id"]),
            priority=int(row.get("priority") or 100),
            name=row.get("name") or "",
            counterparty_ibans=frozenset(_normalize_iban(i) for i in split_list(row.get("counterparty_ibans"))),
            counterparty_keywords=keywords("counterparty_keywords"),
            purpose_keywords=keywords("purpose_keywords"),
            any_text_keywords=keywords("any_text_keywords"),
            booking_text_keywords=keywords("booking_text_keywords"),
            amount_sign=sign,
            amount_min=dec("amount_min"),
            amount_max=dec("amount_max"),
        )

    @property
    def has_conditions(self) -> bool:
        return bool(
            self.counterparty_ibans
            or self.counterparty_keywords
            or self.purpose_keywords
            or self.any_text_keywords
            or self.booking_text_keywords
        )


@dataclass(frozen=True)
class TransactionText:
    """Znormalizowane pola transakcji potrzebne do dopasowania regul."""

    counterparty: str
    purpose: str
    booking_text: str
    counterparty_iban: str
    amount: Decimal

    @classmethod
    def from_row(cls, row: Mapping) -> "TransactionText":
        return cls(
            counterparty=normalize_text(row.get("counterparty_name")),
            purpose=normalize_text(row.get("purpose")),
            booking_text=normalize_text(row.get("booking_text")),
            counterparty_iban=_normalize_iban(row.get("counterparty_iban")),
            amount=Decimal(str(row.get("amount") or 0)),
        )


def _contains_any(text: str, keywords: Sequence[frozenset[str]]) -> bool:
    return any(any(variant in text for variant in variants) for variants in keywords)


def rule_matches(rule: Rule, tx: TransactionText) -> bool:
    if not rule.has_conditions:
        return False
    if rule.amount_sign == "-" and tx.amount >= 0:
        return False
    if rule.amount_sign == "+" and tx.amount <= 0:
        return False
    if rule.amount_min is not None and abs(tx.amount) < rule.amount_min:
        return False
    if rule.amount_max is not None and abs(tx.amount) > rule.amount_max:
        return False
    if rule.counterparty_ibans and tx.counterparty_iban not in rule.counterparty_ibans:
        return False
    if rule.counterparty_keywords and not _contains_any(tx.counterparty, rule.counterparty_keywords):
        return False
    if rule.purpose_keywords and not _contains_any(tx.purpose, rule.purpose_keywords):
        return False
    if rule.any_text_keywords and not (
        _contains_any(tx.counterparty, rule.any_text_keywords)
        or _contains_any(tx.purpose, rule.any_text_keywords)
    ):
        return False
    if rule.booking_text_keywords and not _contains_any(tx.booking_text, rule.booking_text_keywords):
        return False
    return True


def sort_rules(rules: Iterable[Rule]) -> list[Rule]:
    return sorted(rules, key=lambda r: (r.priority, r.rule_id))


def categorize(tx: TransactionText, rules: Sequence[Rule]) -> Rule | None:
    """Zwraca pierwsza pasujaca regule (reguly musza byc posortowane)."""
    for rule in rules:
        if rule_matches(rule, tx):
            return rule
    return None
