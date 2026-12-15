"""Formatowanie kwot: kropka jako separator tysiecy, przecinek dziesietny, waluta za kwota."""

from __future__ import annotations

import math

CURRENCY_SYMBOLS = {"EUR": "€", "PLN": "zł", "USD": "$", "GBP": "£", "CHF": "CHF"}


def format_amount(value, currency: str | None = "EUR", *, decimals: int = 2) -> str:
    """``-1234.5`` -> ``-1.234,50 €``. Puste/NaN -> ``""``."""
    if value is None:
        return ""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    if math.isnan(number):
        return ""
    text = f"{number:,.{decimals}f}".replace(",", "\x00").replace(".", ",").replace("\x00", ".")
    if not currency:
        return text
    return f"{text} {CURRENCY_SYMBOLS.get(currency.upper(), currency.upper())}"


def format_number(value, decimals: int = 2) -> str:
    """Kwota bez waluty, np. ``1.234,50``."""
    return format_amount(value, None, decimals=decimals)


def parse_amount(text) -> float | None:
    """Odczytuje kwote wpisana przez uzytkownika: ``1.234,56``, ``1234,56``, ``1234.56``, ``95``.

    Pusty tekst -> ``None``. Niepoprawny -> ``ValueError``.
    """
    if text is None:
        return None
    cleaned = str(text).strip().replace(" ", "").replace("€", "")
    if not cleaned:
        return None
    if "," in cleaned:
        cleaned = cleaned.replace(".", "").replace(",", ".")
    elif cleaned.count(".") > 1:
        cleaned = cleaned.replace(".", "")
    return float(cleaned)
