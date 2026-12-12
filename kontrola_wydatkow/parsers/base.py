"""Wspolny model transakcji i interfejs parsera wyciagu.

Kazdy bank ma wlasny parser, ktory zamienia plik wyciagu na liste
``ParsedTransaction``. Dalsza czesc aplikacji (deduplikacja, kategoryzacja,
baza) nie wie nic o formacie konkretnego banku.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal


@dataclass
class ParsedTransaction:
    account_iban: str
    booking_date: date
    amount: Decimal
    currency: str
    value_date: date | None = None
    booking_text: str = ""
    purpose: str = ""
    counterparty_name: str = ""
    counterparty_iban: str = ""
    counterparty_bic: str = ""
    creditor_id: str = ""
    mandate_reference: str = ""
    end_to_end_reference: str = ""
    is_pending: bool = False
    raw: dict[str, str] = field(default_factory=dict)


@dataclass
class ParsedStatement:
    parser_code: str
    bank_name: str
    transactions: list[ParsedTransaction]

    @property
    def account_ibans(self) -> list[str]:
        return sorted({t.account_iban for t in self.transactions})

    @property
    def period(self) -> tuple[date | None, date | None]:
        dates = [t.booking_date for t in self.transactions]
        return (min(dates), max(dates)) if dates else (None, None)


class StatementParseError(ValueError):
    """Plik nie pasuje do formatu parsera albo zawiera bledne dane."""


class StatementParser(ABC):
    #: krotki, staly identyfikator zapisywany w historii importow
    code: str
    #: nazwa wyswietlana w aplikacji
    label: str
    bank_name: str

    @abstractmethod
    def can_parse(self, content: bytes, file_name: str) -> bool:
        """Szybkie sprawdzenie, czy plik wyglada na format tego parsera."""

    @abstractmethod
    def parse(self, content: bytes, file_name: str) -> ParsedStatement:
        """Parsuje caly plik. Rzuca StatementParseError przy blednych danych."""


def normalize_spaces(value: str | None) -> str:
    return " ".join((value or "").split())


def normalize_iban(value: str | None) -> str:
    return "".join((value or "").split()).upper()
