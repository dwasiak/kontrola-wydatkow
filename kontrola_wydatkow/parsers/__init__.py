"""Rejestr parserow wyciagow. Nowy bank = nowa klasa dodana do PARSERS."""

from __future__ import annotations

from .base import ParsedStatement, ParsedTransaction, StatementParseError, StatementParser
from .sparkasse_camt52_csv import SparkasseCamt52CsvParser

PARSERS: list[StatementParser] = [
    SparkasseCamt52CsvParser(),
]


def get_parser(code: str) -> StatementParser:
    for parser in PARSERS:
        if parser.code == code:
            return parser
    raise KeyError(f"Nieznany parser: {code}")


def detect_parser(content: bytes, file_name: str) -> StatementParser | None:
    for parser in PARSERS:
        if parser.can_parse(content, file_name):
            return parser
    return None


__all__ = [
    "PARSERS",
    "ParsedStatement",
    "ParsedTransaction",
    "StatementParseError",
    "StatementParser",
    "detect_parser",
    "get_parser",
]
