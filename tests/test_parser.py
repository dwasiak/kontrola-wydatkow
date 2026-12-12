from datetime import date
from decimal import Decimal

import pytest

from kontrola_wydatkow.parsers import StatementParseError, detect_parser, get_parser


def test_detects_sparkasse_format(sample_bytes):
    parser = detect_parser(sample_bytes, "x.csv")
    assert parser is not None and parser.code == "sparkasse_camt52_csv"


def test_parses_fields(sample_bytes):
    statement = get_parser("sparkasse_camt52_csv").parse(sample_bytes, "x.csv")
    assert statement.account_ibans == ["DE11700510030000000001"]
    assert len(statement.transactions) == 5
    first, second = statement.transactions[:2]
    assert first.booking_date == date(2026, 11, 3)
    assert first.amount == Decimal("-45.10")
    assert first.counterparty_iban == "DE53700202700015820760"
    assert second.amount == Decimal("-1234.56")
    assert second.counterparty_name == "Müller Versicherung AG"  # latin1 zdekodowany poprawnie
    assert second.purpose == "Beitrag November"  # spacje przyciete


def test_pending_row(sample_bytes):
    pending = get_parser("sparkasse_camt52_csv").parse(sample_bytes, "x.csv").transactions[-1]
    assert pending.is_pending
    assert pending.value_date is None
    assert pending.counterparty_iban == ""  # 0000000000 traktowane jako brak


def test_rejects_other_files():
    parser = get_parser("sparkasse_camt52_csv")
    assert not parser.can_parse(b'"a";"b"\n"1";"2"\n', "x.csv")
    with pytest.raises(StatementParseError):
        parser.parse(b'"a";"b"\n"1";"2"\n', "x.csv")
