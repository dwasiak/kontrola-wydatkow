"""Testy integracyjne na SQL Serverze (uruchamiane, gdy ustawiono KW_TEST_DB_NAME)."""

import pandas as pd
import sqlalchemy as sa

from kontrola_wydatkow import repository as repo
from kontrola_wydatkow.db import run_migrations
from kontrola_wydatkow.importer import import_statement
from kontrola_wydatkow.parsers import get_parser


def _import(engine, data: bytes, name="x.csv"):
    statement = get_parser("sparkasse_camt52_csv").parse(data, name)
    return import_statement(engine, statement, name, data)[0]


def test_migrations_are_idempotent(test_engine):
    assert run_migrations(test_engine) == []


def test_reimport_adds_no_duplicates(test_engine, sample_bytes):
    first = _import(test_engine, sample_bytes)
    assert first.rows_inserted == 5
    second = _import(test_engine, sample_bytes)
    assert second.rows_duplicate == 4  # zaksiegowane
    assert second.pending_replaced == 1  # oczekujaca zastapiona
    with test_engine.connect() as conn:
        assert conn.execute(sa.text("SELECT COUNT(*) FROM dbo.bank_transaction")).scalar() == 5


def test_overlapping_statement_adds_only_new_rows(test_engine, sample_bytes):
    _import(test_engine, sample_bytes)
    lines = sample_bytes.split(b"\r\n")
    # nowy plik: ten sam dzien z identycznymi przelewami + jedna nowa transakcja, bez oczekujacej
    extra = lines[1].replace(b'"03.11.26";"03.11.26"', b'"07.11.26";"07.11.26"')
    newer = b"\r\n".join([lines[0], lines[3], lines[4], extra]) + b"\r\n"
    result = _import(test_engine, newer, "newer.csv")
    assert result.rows_inserted == 1
    assert result.rows_duplicate == 2
    with test_engine.connect() as conn:
        pending = conn.execute(sa.text("SELECT COUNT(*) FROM dbo.bank_transaction WHERE is_pending = 1")).scalar()
        total = conn.execute(sa.text("SELECT COUNT(*) FROM dbo.bank_transaction")).scalar()
    # plik obejmuje 05-07.11, wiec oczekujaca z 06.11 zostala zastapiona tym, co jest w pliku
    assert pending == 0
    assert total == 5


def test_rules_categorize_and_manual_override_wins(test_engine, sample_bytes):
    _import(test_engine, sample_bytes)
    df = repo.transactions_frame(test_engine)
    rewe = df[df.counterparty_name.str.startswith("REWE")].iloc[0]
    assert rewe.category == "Zakupy spozywcze"
    cats = repo.list_categories(test_engine).set_index("name")
    repo.update_transactions(
        test_engine,
        [{"transaction_id": int(rewe.transaction_id), "manual_category_id": int(cats.loc["Inne wydatki", "category_id"]), "note": "test"}],
    )
    repo.recategorize(test_engine)
    df = repo.transactions_frame(test_engine)
    assert df.set_index("transaction_id").loc[rewe.transaction_id, "category"] == "Inne wydatki"


def test_new_rule_recategorizes(test_engine, sample_bytes):
    _import(test_engine, sample_bytes)
    cats = repo.list_categories(test_engine).set_index("name")
    repo.add_rule(test_engine, name="Broker", category_id=int(cats.loc["Inne przychody", "category_id"]),
                  priority=5, is_active=True, counterparty_keywords="Broker Ltd")
    stats = repo.recategorize(test_engine)
    assert stats.changed == 2
    views = pd.read_sql("SELECT kategoria, COUNT(*) n FROM dbo.v_transakcje GROUP BY kategoria", test_engine)
    assert views.set_index("kategoria").loc["Inne przychody", "n"] == 2


def test_rules_and_categories_roundtrip_from_editor(test_engine):
    rules = repo.list_rules(test_engine)
    before = len(rules)
    # zapis bez zmian (tak jak z edytora, z NaN w pustych polach) nie zmienia nic
    repo.save_rules(test_engine, rules, [])
    assert repo.list_rules(test_engine).fillna("").equals(rules.fillna(""))
    # usuniecie jednej reguly
    repo.save_rules(test_engine, rules.iloc[1:], [int(rules.rule_id.iloc[0])])
    assert len(repo.list_rules(test_engine)) == before - 1
    cats = repo.list_categories(test_engine)
    new = pd.concat([cats, pd.DataFrame([{"name": "Wakacje", "category_group": "Podroze", "kind": "wydatek"}])])
    repo.save_categories(test_engine, new)
    assert "Wakacje" in repo.list_categories(test_engine).name.tolist()


def test_rule_without_conditions_is_rejected(test_engine):
    import pytest

    cats = repo.list_categories(test_engine)
    with pytest.raises(ValueError):
        repo.add_rule(test_engine, name="pusta", category_id=int(cats.category_id.iloc[0]), amount_sign="-")


def test_settings_are_remembered(test_engine):
    assert repo.get_setting(test_engine, "x", {"a": 1}) == {"a": 1}
    repo.set_setting(test_engine, "x", {"iban": True, "opis": False})
    repo.set_setting(test_engine, "x", {"iban": False, "opis": True})
    assert repo.get_setting(test_engine, "x") == {"iban": False, "opis": True}


def test_add_category_and_rule_from_uncategorized(test_engine, sample_bytes):
    import pytest

    _import(test_engine, sample_bytes)
    cat_id = repo.add_category(test_engine, "Broker", "", "przychod")
    with pytest.raises(ValueError):
        repo.add_category(test_engine, "Broker", "", "przychod")
    repo.add_rule(test_engine, name="Broker", category_id=cat_id, priority=5, is_active=True,
                  counterparty_ibans="DE00100000000000000002", amount_sign="+", amount_min=12000, amount_max=12000)
    repo.recategorize(test_engine)
    df = repo.transactions_frame(test_engine)
    assert (df.category == "Broker").sum() == 2
    assert repo.list_categories(test_engine).set_index("name").loc["Broker", "category_group"] == "Broker"


def test_delete_rules_recategorizes(test_engine, sample_bytes):
    _import(test_engine, sample_bytes)
    rules = repo.list_rules(test_engine)
    supermarket = int(rules.loc[rules.name == "Supermarkety", "rule_id"].iloc[0])
    assert repo.count_transactions_by_rules(test_engine, [supermarket]) == 1
    assert repo.delete_rules(test_engine, [supermarket]) == 1
    repo.recategorize(test_engine)
    df = repo.transactions_frame(test_engine)
    assert df[df.counterparty_name.str.startswith("REWE", na=False)].category.iloc[0] == "Nieskategoryzowane"
    assert supermarket not in repo.list_rules(test_engine).rule_id.tolist()
