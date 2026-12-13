"""Zapytania do bazy uzywane przez import i aplikacje."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import pandas as pd
import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from .categorization import Rule, TransactionText, categorize, sort_rules

RULE_COLUMNS = [
    "rule_id",
    "priority",
    "is_active",
    "name",
    "category_id",
    "counterparty_ibans",
    "counterparty_keywords",
    "purpose_keywords",
    "any_text_keywords",
    "booking_text_keywords",
    "amount_sign",
    "amount_min",
    "amount_max",
    "notes",
]
RULE_TEXT_COLUMNS = [
    "name",
    "counterparty_ibans",
    "counterparty_keywords",
    "purpose_keywords",
    "any_text_keywords",
    "booking_text_keywords",
    "amount_sign",
    "notes",
]
CATEGORY_KINDS = ("wydatek", "przychod", "transfer")


# --- konta -------------------------------------------------------------------


def ensure_account(conn: Connection, iban: str, bank_name: str, currency: str) -> int:
    account_id = conn.execute(
        sa.text("SELECT account_id FROM dbo.bank_account WHERE iban = :i"), {"i": iban}
    ).scalar()
    if account_id is not None:
        return int(account_id)
    return int(
        conn.execute(
            sa.text(
                "INSERT INTO dbo.bank_account (iban, bank_name, display_name, currency) "
                "OUTPUT INSERTED.account_id VALUES (:i, :b, :d, :c)"
            ),
            {"i": iban, "b": bank_name, "d": f"{bank_name} {iban[-4:]}", "c": currency},
        ).scalar_one()
    )


def list_accounts(engine: Engine) -> pd.DataFrame:
    return pd.read_sql(
        "SELECT account_id, iban, bank_name, display_name, currency FROM dbo.bank_account ORDER BY account_id",
        engine,
    )


def update_account_name(engine: Engine, account_id: int, display_name: str) -> None:
    with engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE dbo.bank_account SET display_name = :d WHERE account_id = :a"),
            {"d": display_name.strip() or None, "a": account_id},
        )


# --- kategorie i reguly -----------------------------------------------------


def list_categories(engine_or_conn) -> pd.DataFrame:
    return pd.read_sql(
        "SELECT category_id, name, category_group, kind, sort_order, is_active "
        "FROM dbo.category ORDER BY sort_order, category_group, name",
        engine_or_conn,
    )


def list_rules(engine_or_conn) -> pd.DataFrame:
    return pd.read_sql(
        f"SELECT {', '.join(RULE_COLUMNS)} FROM dbo.category_rule ORDER BY priority, rule_id",
        engine_or_conn,
    )


def save_categories(engine: Engine, edited: pd.DataFrame) -> None:
    """Zapisuje kategorie z edytora (dodawanie i zmiany; usuwanie przez dezaktywacje)."""
    with engine.begin() as conn:
        for row in edited.to_dict("records"):
            name = str(row.get("name") or "").strip()
            if not name:
                continue
            kind = row.get("kind") or "wydatek"
            if kind not in CATEGORY_KINDS:
                raise ValueError(f"Nieznany rodzaj kategorii: {kind}")
            params = {
                "n": name,
                "g": str(row.get("category_group") or name).strip(),
                "k": kind,
                "s": int(row.get("sort_order") if pd.notna(row.get("sort_order")) else 100),
                "a": bool(row.get("is_active")) if pd.notna(row.get("is_active")) else True,
            }
            if pd.notna(row.get("category_id")):
                params["id"] = int(row["category_id"])
                conn.execute(
                    sa.text(
                        "UPDATE dbo.category SET name=:n, category_group=:g, kind=:k, "
                        "sort_order=:s, is_active=:a WHERE category_id=:id"
                    ),
                    params,
                )
            else:
                conn.execute(
                    sa.text(
                        "INSERT INTO dbo.category (name, category_group, kind, sort_order, is_active) "
                        "VALUES (:n, :g, :k, :s, :a)"
                    ),
                    params,
                )


def _clean(value):
    if value is None:
        return None
    if isinstance(value, float) and value != value:
        return None
    if isinstance(value, str):
        value = value.strip()
        return value or None
    return value


def save_rules(engine: Engine, edited: pd.DataFrame, deleted_ids: list[int] | None = None) -> None:
    """Zapisuje reguly z edytora: nowe wiersze, zmiany i usuniete reguly."""
    with engine.begin() as conn:
        for rule_id in deleted_ids or []:
            conn.execute(sa.text("DELETE FROM dbo.category_rule WHERE rule_id = :r"), {"r": int(rule_id)})
        for row in edited.to_dict("records"):
            if _clean(row.get("category_id")) is None:
                continue
            params = {col: _clean(row.get(col)) for col in RULE_COLUMNS if col != "rule_id"}
            params["name"] = params["name"] or "Regula bez nazwy"
            params["priority"] = int(params["priority"]) if params["priority"] is not None else 100
            params["is_active"] = bool(params["is_active"]) if params["is_active"] is not None else True
            params["category_id"] = int(params["category_id"])
            if params["amount_sign"] not in (None, "+", "-"):
                raise ValueError("Znak kwoty musi byc '+', '-' albo pusty")
            # sprawdzenie, czy regula da sie zbudowac i ma jakikolwiek warunek
            probe = Rule.from_row({**params, "rule_id": 0})
            if not probe.has_conditions:
                raise ValueError(
                    f"Regula '{params['name']}' nie ma zadnego warunku (IBAN lub slow kluczowych)"
                )
            cols = [c for c in RULE_COLUMNS if c != "rule_id"]
            if _clean(row.get("rule_id")) is not None:
                params["rule_id"] = int(row["rule_id"])
                assignments = ", ".join(f"{c} = :{c}" for c in cols)
                conn.execute(
                    sa.text(
                        f"UPDATE dbo.category_rule SET {assignments}, updated_at = SYSDATETIME() "
                        "WHERE rule_id = :rule_id"
                    ),
                    params,
                )
            else:
                conn.execute(
                    sa.text(
                        f"INSERT INTO dbo.category_rule ({', '.join(cols)}) "
                        f"VALUES ({', '.join(':' + c for c in cols)})"
                    ),
                    params,
                )


def add_rule(engine: Engine, **fields) -> None:
    row = {col: fields.get(col) for col in RULE_COLUMNS}
    save_rules(engine, pd.DataFrame([row]))


def load_rules(conn) -> list[Rule]:
    rows = conn.execute(
        sa.text(f"SELECT {', '.join(RULE_COLUMNS)} FROM dbo.category_rule WHERE is_active = 1")
    ).mappings()
    return sort_rules(Rule.from_row(r) for r in rows)


@dataclass
class CategorizationStats:
    total: int
    categorized: int
    uncategorized: int
    changed: int


def recategorize_all(conn: Connection) -> CategorizationStats:
    """Przelicza kategorie wszystkich transakcji wedlug aktualnych regul."""
    rules = load_rules(conn)
    rows = conn.execute(
        sa.text(
            "SELECT transaction_id, counterparty_name, purpose, booking_text, counterparty_iban, "
            "amount, category_id, rule_id, manual_category_id FROM dbo.bank_transaction"
        )
    ).mappings().all()
    updates = []
    categorized = 0
    for row in rows:
        match = categorize(TransactionText.from_row(row), rules)
        category_id = match.category_id if match else None
        rule_id = match.rule_id if match else None
        if category_id is not None or row["manual_category_id"] is not None:
            categorized += 1
        if category_id != row["category_id"] or rule_id != row["rule_id"]:
            updates.append({"c": category_id, "r": rule_id, "t": row["transaction_id"]})
    if updates:
        conn.execute(
            sa.text("UPDATE dbo.bank_transaction SET category_id = :c, rule_id = :r WHERE transaction_id = :t"),
            updates,
        )
    return CategorizationStats(len(rows), categorized, len(rows) - categorized, len(updates))


def recategorize(engine: Engine) -> CategorizationStats:
    with engine.begin() as conn:
        return recategorize_all(conn)


def preview_rule_matches(engine: Engine, rule_fields: dict, limit: int = 500) -> pd.DataFrame:
    """Pokazuje transakcje, do ktorych pasuje regula (bez zapisu)."""
    rule = Rule.from_row({**rule_fields, "rule_id": 0, "category_id": 0})
    df = transactions_frame(engine)
    if df.empty or not rule.has_conditions:
        return df.head(0)
    from .categorization import rule_matches

    mask = [
        rule_matches(rule, TransactionText.from_row(r))
        for r in df[["counterparty_name", "purpose", "booking_text", "counterparty_iban", "amount"]].to_dict("records")
    ]
    return df[mask].head(limit)


# --- transakcje --------------------------------------------------------------

TRANSACTIONS_SQL = """
SELECT
    t.transaction_id, t.account_id, a.iban AS account_iban,
    COALESCE(a.display_name, a.bank_name) AS account_name,
    t.booking_date, t.value_date, t.amount, t.currency, t.booking_text, t.purpose,
    t.counterparty_name, t.counterparty_iban, t.is_pending, t.note,
    t.category_id AS rule_category_id, t.manual_category_id, t.rule_id,
    COALESCE(t.manual_category_id, t.category_id) AS effective_category_id,
    c.name AS category, c.category_group, c.kind,
    r.name AS rule_name
FROM dbo.bank_transaction t
JOIN dbo.bank_account a ON a.account_id = t.account_id
LEFT JOIN dbo.category c ON c.category_id = COALESCE(t.manual_category_id, t.category_id)
LEFT JOIN dbo.category_rule r ON r.rule_id = t.rule_id
"""


def transactions_frame(
    engine: Engine, date_from: date | None = None, date_to: date | None = None
) -> pd.DataFrame:
    sql = TRANSACTIONS_SQL
    params: dict = {}
    conditions = []
    if date_from:
        conditions.append("t.booking_date >= :f")
        params["f"] = date_from
    if date_to:
        conditions.append("t.booking_date <= :t")
        params["t"] = date_to
    if conditions:
        sql += " WHERE " + " AND ".join(conditions)
    sql += " ORDER BY t.booking_date DESC, t.transaction_id DESC"
    with engine.connect() as conn:
        df = pd.read_sql(sa.text(sql), conn, params=params)
    if not df.empty:
        df["booking_date"] = pd.to_datetime(df["booking_date"])
        df["amount"] = df["amount"].astype(float)
        df["category"] = df["category"].fillna("Nieskategoryzowane")
        df["category_group"] = df["category_group"].fillna("Nieskategoryzowane")
        df["kind"] = df["kind"].fillna(df["amount"].map(lambda a: "wydatek" if a < 0 else "przychod"))
    return df


def update_transactions(engine: Engine, changes: list[dict]) -> int:
    """Zapisuje reczne kategorie i notatki: [{transaction_id, manual_category_id, note}]."""
    if not changes:
        return 0
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE dbo.bank_transaction SET manual_category_id = :m, note = :n "
                "WHERE transaction_id = :t"
            ),
            [
                {"m": c.get("manual_category_id"), "n": _clean(c.get("note")), "t": int(c["transaction_id"])}
                for c in changes
            ],
        )
    return len(changes)


def list_imports(engine: Engine) -> pd.DataFrame:
    return pd.read_sql(
        "SELECT i.import_id, i.imported_at, a.iban, i.file_name, i.parser_code, i.period_from, "
        "i.period_to, i.rows_in_file, i.rows_inserted, i.rows_duplicate, i.rows_pending, "
        "i.pending_replaced FROM dbo.import_batch i JOIN dbo.bank_account a "
        "ON a.account_id = i.account_id ORDER BY i.import_id DESC",
        engine,
    )


# --- ustawienia aplikacji -----------------------------------------------------


def get_setting(engine: Engine, key: str, default=None):
    """Zwraca zapisana wartosc (JSON) albo ``default``."""
    import json

    with engine.connect() as conn:
        value = conn.execute(
            sa.text("SELECT setting_value FROM dbo.app_setting WHERE setting_key = :k"), {"k": key}
        ).scalar()
    if value is None:
        return default
    try:
        return json.loads(value)
    except ValueError:
        return default


def set_setting(engine: Engine, key: str, value) -> None:
    import json

    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "MERGE dbo.app_setting WITH (HOLDLOCK) AS t "
                "USING (SELECT :k AS setting_key, :v AS setting_value) AS s "
                "ON t.setting_key = s.setting_key "
                "WHEN MATCHED THEN UPDATE SET setting_value = s.setting_value, updated_at = SYSDATETIME() "
                "WHEN NOT MATCHED THEN INSERT (setting_key, setting_value) VALUES (s.setting_key, s.setting_value);"
            ),
            {"k": key, "v": json.dumps(value, ensure_ascii=False)},
        )


def add_category(engine: Engine, name: str, category_group: str, kind: str, sort_order: int = 100) -> int:
    """Dodaje kategorie i zwraca jej ID. Rzuca ValueError, gdy nazwa jest pusta lub zajeta."""
    name = (name or "").strip()
    if not name:
        raise ValueError("Podaj nazwe kategorii")
    if kind not in CATEGORY_KINDS:
        raise ValueError(f"Nieznany rodzaj kategorii: {kind}")
    with engine.begin() as conn:
        exists = conn.execute(sa.text("SELECT 1 FROM dbo.category WHERE name = :n"), {"n": name}).scalar()
        if exists:
            raise ValueError(f"Kategoria '{name}' juz istnieje")
        return int(
            conn.execute(
                sa.text(
                    "INSERT INTO dbo.category (name, category_group, kind, sort_order) "
                    "OUTPUT INSERTED.category_id VALUES (:n, :g, :k, :s)"
                ),
                {"n": name, "g": (category_group or "").strip() or name, "k": kind, "s": sort_order},
            ).scalar_one()
        )


def count_transactions_by_rules(engine: Engine, rule_ids: list[int]) -> int:
    if not rule_ids:
        return 0
    with engine.connect() as conn:
        return int(
            conn.execute(
                sa.text("SELECT COUNT(*) FROM dbo.bank_transaction WHERE rule_id IN :ids").bindparams(
                    sa.bindparam("ids", expanding=True)
                ),
                {"ids": [int(r) for r in rule_ids]},
            ).scalar()
        )


def delete_rules(engine: Engine, rule_ids: list[int]) -> int:
    """Usuwa reguly; transakcje traca powiazanie (ON DELETE SET NULL) do czasu przeliczenia."""
    if not rule_ids:
        return 0
    with engine.begin() as conn:
        return conn.execute(
            sa.text("DELETE FROM dbo.category_rule WHERE rule_id IN :ids").bindparams(
                sa.bindparam("ids", expanding=True)
            ),
            {"ids": [int(r) for r in rule_ids]},
        ).rowcount


def rule_transaction_counts(engine: Engine) -> dict[int, int]:
    """Liczba transakcji kategoryzowanych przez kazda regule (bez recznych kategorii)."""
    with engine.connect() as conn:
        rows = conn.execute(
            sa.text(
                "SELECT rule_id, COUNT(*) AS n FROM dbo.bank_transaction "
                "WHERE rule_id IS NOT NULL AND manual_category_id IS NULL GROUP BY rule_id"
            )
        )
        return {int(r.rule_id): int(r.n) for r in rows}
