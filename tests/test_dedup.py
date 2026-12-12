from kontrola_wydatkow.importer import assign_keys, fingerprint
from kontrola_wydatkow.parsers import get_parser


def test_identical_rows_get_increasing_occurrence(sample_bytes):
    txs = get_parser("sparkasse_camt52_csv").parse(sample_bytes, "x.csv").transactions
    keyed = assign_keys(txs)
    assert keyed[2].fingerprint == keyed[3].fingerprint
    assert [k.occurrence for k in keyed] == [1, 1, 1, 2, 1]


def test_fingerprint_is_stable_and_sensitive(sample_bytes):
    txs = get_parser("sparkasse_camt52_csv").parse(sample_bytes, "x.csv").transactions
    again = get_parser("sparkasse_camt52_csv").parse(sample_bytes, "x.csv").transactions
    assert fingerprint(txs[0]) == fingerprint(again[0])
    assert fingerprint(txs[0]) != fingerprint(txs[1])
