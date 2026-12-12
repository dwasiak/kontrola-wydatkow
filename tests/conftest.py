"""Testy jednostkowe dzialaja bez bazy.

Testy integracyjne (``tests/test_database.py``) wymagaja SQL Servera i uruchamiaja
sie tylko wtedy, gdy ustawiona jest zmienna ``KW_TEST_DB_NAME`` (nazwa bazy
testowej, ktora zostanie usunieta i utworzona od nowa). Pozostale parametry
polaczenia sa brane z tych samych zmiennych co aplikacja (``KW_DB_SERVER`` itd.).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

FIXTURES = Path(__file__).resolve().parent / "fixtures"


@pytest.fixture
def sample_bytes() -> bytes:
    return (FIXTURES / "sparkasse_camt52_sample.csv").read_bytes()


@pytest.fixture
def test_engine():
    name = os.environ.get("KW_TEST_DB_NAME")
    if not name:
        pytest.skip("Brak KW_TEST_DB_NAME - pomijam testy z SQL Serverem")
    if "test" not in name.lower():
        pytest.fail("KW_TEST_DB_NAME musi zawierac 'test' - baza jest usuwana przed testem")
    import sqlalchemy as sa
    from dataclasses import replace

    from kontrola_wydatkow.db import initialize
    from kontrola_wydatkow.settings import DatabaseSettings

    settings = replace(DatabaseSettings.from_env(), database=name, url_override=None)
    master = sa.create_engine(settings.sqlalchemy_url(database="master"), isolation_level="AUTOCOMMIT")
    with master.connect() as conn:
        conn.exec_driver_sql(
            f"IF DB_ID('{name}') IS NOT NULL BEGIN "
            f"ALTER DATABASE [{name}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE; DROP DATABASE [{name}]; END"
        )
    master.dispose()
    engine = initialize(settings)
    yield engine
    engine.dispose()
