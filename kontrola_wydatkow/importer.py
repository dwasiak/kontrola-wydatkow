"""Import wyciagow do bazy bez duplikatow.

Deduplikacja:
- kazda transakcja dostaje odcisk SHA-256 z pol, ktore ja opisuja (konto, daty,
  kwota, waluta, typ operacji, opis, kontrahent, IBAN, referencje SEPA),
- identyczne transakcje w jednym pliku (np. dwa takie same przelewy tego samego
  dnia) dostaja kolejne numery wystapienia 1, 2, 3...,
- w bazie para (konto, odcisk, wystapienie) jest unikalna, wiec ponowny import
  tego samego lub nakladajacego sie wyciagu dodaje tylko nowe transakcje.

Transakcje oczekujace (``vorgemerkt``) nie maja jeszcze ostatecznych danych.
Sa zapisywane z flaga ``is_pending``, a przy kolejnym imporcie konta, ktory
obejmuje ich date, sa usuwane i zastepowane tym, co jest w nowym pliku
(zwykle juz zaksiegowana wersja tej samej transakcji).
"""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass
from datetime import date
from hashlib import sha256

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from .parsers.base import ParsedStatement, ParsedTransaction
from .repository import ensure_account, recategorize_all

FINGERPRINT_VERSION = "v1"


def fingerprint(tx: ParsedTransaction) -> str:
    parts = [
        FINGERPRINT_VERSION,
        tx.account_iban,
        tx.booking_date.isoformat(),
        tx.value_date.isoformat() if tx.value_date else "",
        f"{tx.amount:.2f}",
        tx.currency.upper(),
        tx.booking_text.upper(),
        tx.purpose,
        tx.counterparty_name,
        tx.counterparty_iban,
        tx.end_to_end_reference,
        tx.mandate_reference,
        tx.creditor_id,
        "P" if tx.is_pending else "B",
    ]
    return sha256("\x1f".join(parts).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class KeyedTransaction:
    tx: ParsedTransaction
    fingerprint: str
    occurrence: int


def assign_keys(transactions: list[ParsedTransaction]) -> list[KeyedTransaction]:
    seen: Counter[tuple[str, str]] = Counter()
    keyed: list[KeyedTransaction] = []
    for tx in transactions:
        fp = fingerprint(tx)
        seen[(tx.account_iban, fp)] += 1
        keyed.append(KeyedTransaction(tx, fp, seen[(tx.account_iban, fp)]))
    return keyed


@dataclass
class ImportResult:
    account_iban: str
    import_id: int | None
    rows_in_file: int
    rows_inserted: int
    rows_duplicate: int
    rows_pending: int
    pending_replaced: int
    period_from: date | None
    period_to: date | None
    categorized: int
    uncategorized: int


def import_statement(
    engine: Engine, statement: ParsedStatement, file_name: str, file_bytes: bytes
) -> list[ImportResult]:
    """Importuje wyciag (osobno dla kazdego konta w pliku) w jednej transakcji."""
    file_hash = sha256(file_bytes).hexdigest()
    results: list[ImportResult] = []
    with engine.begin() as conn:
        for iban in statement.account_ibans:
            txs = [t for t in statement.transactions if t.account_iban == iban]
            results.append(_import_account(conn, statement, iban, txs, file_name, file_hash))
        stats = recategorize_all(conn)
    for result in results:
        result.categorized = stats.categorized
        result.uncategorized = stats.uncategorized
    return results


def _import_account(
    conn: Connection,
    statement: ParsedStatement,
    iban: str,
    txs: list[ParsedTransaction],
    file_name: str,
    file_hash: str,
) -> ImportResult:
    account_id = ensure_account(conn, iban, statement.bank_name, txs[0].currency)
    period_from = min(t.booking_date for t in txs)
    period_to = max(t.booking_date for t in txs)

    # Oczekujace z poprzednich importow, ktore ten plik obejmuje, zastepujemy nowymi danymi.
    pending_replaced = conn.execute(
        sa.text(
            "DELETE FROM dbo.bank_transaction "
            "WHERE account_id = :a AND is_pending = 1 AND booking_date BETWEEN :f AND :t"
        ),
        {"a": account_id, "f": period_from, "t": period_to},
    ).rowcount

    keyed = assign_keys(txs)
    existing = {
        (row.fingerprint, row.occurrence)
        for row in conn.execute(
            sa.text(
                "SELECT fingerprint, occurrence FROM dbo.bank_transaction "
                "WHERE account_id = :a AND booking_date BETWEEN :f AND :t"
            ),
            {"a": account_id, "f": period_from, "t": period_to},
        )
    }
    new_rows = [k for k in keyed if (k.fingerprint, k.occurrence) not in existing]

    import_id = conn.execute(
        sa.text(
            "INSERT INTO dbo.import_batch (account_id, parser_code, file_name, file_sha256, "
            "period_from, period_to, rows_in_file, rows_inserted, rows_duplicate, rows_pending, "
            "pending_replaced) OUTPUT INSERTED.import_id "
            "VALUES (:a, :p, :fn, :fh, :pf, :pt, :n, :ins, :dup, :pend, :rep)"
        ),
        {
            "a": account_id,
            "p": statement.parser_code,
            "fn": file_name[:260],
            "fh": file_hash,
            "pf": period_from,
            "pt": period_to,
            "n": len(txs),
            "ins": len(new_rows),
            "dup": len(keyed) - len(new_rows),
            "pend": sum(1 for t in txs if t.is_pending),
            "rep": pending_replaced,
        },
    ).scalar_one()

    if new_rows:
        conn.execute(
            sa.text(
                "INSERT INTO dbo.bank_transaction (account_id, import_id, fingerprint, occurrence, "
                "booking_date, value_date, amount, currency, booking_text, purpose, "
                "counterparty_name, counterparty_iban, counterparty_bic, creditor_id, "
                "mandate_reference, end_to_end_reference, is_pending, raw_data) VALUES "
                "(:a, :imp, :fp, :occ, :bd, :vd, :amt, :cur, :bt, :pur, :cn, :ci, :cb, :cred, "
                ":mand, :e2e, :pend, :raw)"
            ),
            [
                {
                    "a": account_id,
                    "imp": import_id,
                    "fp": k.fingerprint,
                    "occ": k.occurrence,
                    "bd": k.tx.booking_date,
                    "vd": k.tx.value_date,
                    "amt": k.tx.amount,
                    "cur": k.tx.currency,
                    "bt": k.tx.booking_text[:200] or None,
                    "pur": k.tx.purpose[:2000] or None,
                    "cn": k.tx.counterparty_name[:500] or None,
                    "ci": k.tx.counterparty_iban[:50] or None,
                    "cb": k.tx.counterparty_bic[:20] or None,
                    "cred": k.tx.creditor_id[:100] or None,
                    "mand": k.tx.mandate_reference[:100] or None,
                    "e2e": k.tx.end_to_end_reference[:100] or None,
                    "pend": k.tx.is_pending,
                    "raw": json.dumps(k.tx.raw, ensure_ascii=False),
                }
                for k in new_rows
            ],
        )

    return ImportResult(
        account_iban=iban,
        import_id=import_id,
        rows_in_file=len(txs),
        rows_inserted=len(new_rows),
        rows_duplicate=len(keyed) - len(new_rows),
        rows_pending=sum(1 for t in txs if t.is_pending),
        pending_replaced=pending_replaced,
        period_from=period_from,
        period_to=period_to,
        categorized=0,
        uncategorized=0,
    )
