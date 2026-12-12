"""Parser eksportu CSV "CAMT52 v8" z Sparkasse (np. Sparkasse Freising Moosburg).

Cechy formatu:
- kodowanie ISO-8859-1 (czasem Windows-1252), separator ``;``, wszystkie pola w cudzyslowie
- daty ``dd.mm.rr``, kwoty z przecinkiem dziesietnym (``-1.234,56``)
- kolumna ``Info``: ``Umsatz gebucht`` (zaksiegowana) lub ``Umsatz vorgemerkt`` (oczekujaca)
- puste konto kontrahenta jest zapisywane jako ``0000000000``
"""

from __future__ import annotations

import csv
import io
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from .base import (
    ParsedStatement,
    ParsedTransaction,
    StatementParseError,
    StatementParser,
    normalize_iban,
    normalize_spaces,
)

REQUIRED_COLUMNS = (
    "Auftragskonto",
    "Buchungstag",
    "Valutadatum",
    "Buchungstext",
    "Verwendungszweck",
    "Beguenstigter/Zahlungspflichtiger",
    "Kontonummer/IBAN",
    "Betrag",
    "Waehrung",
    "Info",
)
EMPTY_ACCOUNT_VALUES = {"", "0", "0000000000"}


def _decode(content: bytes) -> str:
    if content.startswith(b"\xef\xbb\xbf"):
        return content[3:].decode("utf-8")
    try:
        return content.decode("utf-8")
    except UnicodeDecodeError:
        return content.decode("cp1252", errors="replace")


def _parse_date(value: str, *, required: bool, line: int) -> date | None:
    value = value.strip()
    if not value:
        if required:
            raise StatementParseError(f"Wiersz {line}: brak daty ksiegowania")
        return None
    for fmt in ("%d.%m.%y", "%d.%m.%Y"):
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    raise StatementParseError(f"Wiersz {line}: niepoprawna data '{value}'")


def _parse_amount(value: str, line: int) -> Decimal:
    cleaned = value.strip().replace(".", "").replace(",", ".")
    try:
        return Decimal(cleaned)
    except InvalidOperation as exc:
        raise StatementParseError(f"Wiersz {line}: niepoprawna kwota '{value}'") from exc


class SparkasseCamt52CsvParser(StatementParser):
    code = "sparkasse_camt52_csv"
    label = "Sparkasse - CSV CAMT52 v8"
    bank_name = "Sparkasse"

    def can_parse(self, content: bytes, file_name: str) -> bool:
        header = _decode(content[:2000]).splitlines()[0] if content else ""
        return all(f'"{col}"' in header for col in ("Auftragskonto", "Buchungstag", "Betrag", "Info"))

    def parse(self, content: bytes, file_name: str) -> ParsedStatement:
        reader = csv.DictReader(io.StringIO(_decode(content)), delimiter=";", quotechar='"')
        missing = [c for c in REQUIRED_COLUMNS if c not in (reader.fieldnames or [])]
        if missing:
            raise StatementParseError(
                "Plik nie wyglada na wyciag Sparkasse CAMT52 CSV. Brak kolumn: " + ", ".join(missing)
            )
        transactions: list[ParsedTransaction] = []
        for line, row in enumerate(reader, start=2):
            if not any((v or "").strip() for v in row.values()):
                continue
            counterparty_iban = normalize_iban(row.get("Kontonummer/IBAN"))
            if counterparty_iban in EMPTY_ACCOUNT_VALUES:
                counterparty_iban = ""
            bic = normalize_spaces(row.get("BIC (SWIFT-Code)"))
            if bic == "0":
                bic = ""
            transactions.append(
                ParsedTransaction(
                    account_iban=normalize_iban(row["Auftragskonto"]),
                    booking_date=_parse_date(row["Buchungstag"], required=True, line=line),
                    value_date=_parse_date(row.get("Valutadatum", ""), required=False, line=line),
                    amount=_parse_amount(row["Betrag"], line),
                    currency=normalize_spaces(row.get("Waehrung")) or "EUR",
                    booking_text=normalize_spaces(row.get("Buchungstext")),
                    purpose=normalize_spaces(row.get("Verwendungszweck")),
                    counterparty_name=normalize_spaces(row.get("Beguenstigter/Zahlungspflichtiger")),
                    counterparty_iban=counterparty_iban,
                    counterparty_bic=bic,
                    creditor_id=normalize_spaces(row.get("Glaeubiger ID")),
                    mandate_reference=normalize_spaces(row.get("Mandatsreferenz")),
                    end_to_end_reference=normalize_spaces(row.get("Kundenreferenz (End-to-End)")),
                    is_pending="vorgemerkt" in (row.get("Info") or "").lower(),
                    raw={k: v for k, v in row.items() if k is not None},
                )
            )
        if not transactions:
            raise StatementParseError("Plik nie zawiera transakcji")
        return ParsedStatement(parser_code=self.code, bank_name=self.bank_name, transactions=transactions)
