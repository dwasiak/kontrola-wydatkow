"""Ustawienia polaczenia z lokalnym SQL Serverem.

Domyslnie aplikacja laczy sie z lokalna instancja SQL Server Express przez
uwierzytelnianie Windows. Kazda wartosc mozna nadpisac zmienna srodowiskowa
(np. w pliku ``Uruchom_Kontrola_wydatkow.bat``):

- ``KW_DB_SERVER``   - serwer i instancja, domyslnie ``localhost\\SQLEXPRESS``
- ``KW_DB_NAME``     - nazwa bazy, domyslnie ``KontrolaWydatkow``
- ``KW_DB_DRIVER``   - sterownik ODBC, domyslnie ``ODBC Driver 17 for SQL Server``
- ``KW_DB_USER`` / ``KW_DB_PASSWORD`` - logowanie SQL zamiast Windows (opcjonalnie)
- ``KW_DB_EXTRA``    - dodatkowe parametry ODBC, np. ``TrustServerCertificate=yes``
- ``KW_DB_URL``      - pelny URL SQLAlchemy; jesli jest ustawiony, pozostale
  wartosci sa ignorowane
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from urllib.parse import quote_plus


@dataclass(frozen=True)
class DatabaseSettings:
    server: str = r"localhost\SQLEXPRESS"
    database: str = "KontrolaWydatkow"
    driver: str = "ODBC Driver 17 for SQL Server"
    user: str | None = None
    password: str | None = None
    extra: str = ""
    url_override: str | None = None

    @classmethod
    def from_env(cls) -> "DatabaseSettings":
        defaults = cls()
        return cls(
            server=os.environ.get("KW_DB_SERVER", defaults.server),
            database=os.environ.get("KW_DB_NAME", defaults.database),
            driver=os.environ.get("KW_DB_DRIVER", defaults.driver),
            user=os.environ.get("KW_DB_USER") or None,
            password=os.environ.get("KW_DB_PASSWORD") or None,
            extra=os.environ.get("KW_DB_EXTRA", defaults.extra),
            url_override=os.environ.get("KW_DB_URL") or None,
        )

    def odbc_connection_string(self, database: str | None = None) -> str:
        parts = [
            f"DRIVER={{{self.driver}}}",
            f"SERVER={self.server}",
            f"DATABASE={database or self.database}",
        ]
        if self.user:
            parts.append(f"UID={self.user}")
            parts.append(f"PWD={self.password or ''}")
        else:
            parts.append("Trusted_Connection=yes")
        if self.extra:
            parts.append(self.extra.strip(";"))
        return ";".join(parts) + ";"

    def sqlalchemy_url(self, database: str | None = None) -> str:
        if self.url_override:
            return self.url_override
        return "mssql+pyodbc:///?odbc_connect=" + quote_plus(
            self.odbc_connection_string(database)
        )

    def describe(self) -> str:
        if self.url_override:
            return "KW_DB_URL (wlasny URL)"
        return f"{self.server} / {self.database}"
