import pandas as pd

from kontrola_wydatkow.formatting import format_amount
from kontrola_wydatkow.grouping import group_transactions, simplify_text


def test_format_amount():
    assert format_amount(-1234.5) == "-1.234,50 €"
    assert format_amount(1234567.891, "PLN") == "1.234.567,89 zł"
    assert format_amount(0.5, None) == "0,50"
    assert format_amount(float("nan")) == ""


def test_simplify_text():
    assert simplify_text("REWE SAGT DANKE. 46400410/Neue Indus/Moosburg /DE", cut_at_slash=True) == "REWE SAGT DANKE."
    assert simplify_text("2026-12-04T19:11 Debitk.2 2029-12", cut_at_slash=False) == ""
    assert simplify_text("Miete Ismaning Adrianna 1/3", cut_at_slash=False) == "Miete Ismaning Adrianna"


def frame():
    return pd.DataFrame(
        {
            "transaction_id": [1, 2, 3, 4],
            "counterparty_name": ["REWE SAGT DANKE. 1/x", "REWE SAGT DANKE. 2//y", "ARAL 5/z", None],
            "counterparty_iban": ["DE1", "DE1", "DE2", None],
            "purpose": ["a 1", "b 2", "c", None],
            "amount": [-10.0, -20.0, -30.0, -5.0],
            "booking_date": pd.to_datetime(["2026-01-01", "2026-02-01", "2026-03-01", "2026-03-02"]),
            "category": ["Zakupy", "Inne", "Paliwo", "Nieskategoryzowane"],
            "category_group": ["Zywnosc", "Inne", "Transport", "Nieskategoryzowane"],
            "rule_id": [1, None, 3, None],
            "manual_category_id": [None, 7, None, None],
            "currency": ["EUR"] * 4,
        }
    )


def test_group_by_counterparty_simplified():
    g = group_transactions(frame(), ["counterparty"]).set_index("Kontrahent")
    rewe = g.loc["REWE SAGT DANKE."]
    assert rewe.Liczba == 2 and rewe.Suma == -30
    assert rewe.Kategorie == 2 and rewe.Kategoria == "(rozne)"
    assert rewe.Reguly == 1  # recznie skategoryzowana transakcja nie liczy sie jako regula
    assert rewe.Pierwsza == pd.Timestamp("2026-01-01") and rewe.Ostatnia == pd.Timestamp("2026-02-01")
    assert sorted(rewe.transaction_ids) == [1, 2]
    assert g.loc["(brak)"]["Bez kategorii"] == 1
    assert g.loc["ARAL"].Kategoria == "Paliwo" and g.loc["ARAL"]["Grupa kategorii"] == "Transport"


def test_group_by_several_fields_and_full_text():
    g = group_transactions(frame(), ["iban", "counterparty"], full_text=True)
    assert len(g) == 4
    assert set(g.columns) >= {"Konto kontrahenta", "Kontrahent", "Suma", "Liczba"}


def test_parse_amount():
    from kontrola_wydatkow.formatting import parse_amount

    assert parse_amount("1.234,56") == 1234.56
    assert parse_amount("1234,5") == 1234.5
    assert parse_amount("95.00") == 95.0
    assert parse_amount("1.234.567") == 1234567
    assert parse_amount(" ") is None


def test_resolve_active_selection():
    from kontrola_wydatkow.grouping import resolve_active_selection as r

    # klikniecie w Kindergeld
    state, active = r({}, {"kg", "kr"}, {"kg": (1,)}, None)
    assert active == "kg"
    # okno zamkniete, potem klikniecie w Kredyty: stare zaznaczenie Kindergeld zostaje w tabeli
    state, active = r(state, {"kg", "kr"}, {"kg": (1,), "kr": (2,)}, active)
    assert active == "kr"
    # zwiniecie galezi Kindergeld i ponowne rozwiniecie nie aktywuje jej
    state, active = r(state, {"kr"}, {"kr": (2,)}, active)
    state, active = r(state, {"kg", "kr"}, {"kg": (1,), "kr": (2,)}, active)
    assert active == "kr"
    # odznaczenie aktywnego wiersza
    state, active = r(state, {"kg", "kr"}, {"kg": (1,)}, active)
    assert active is None


def test_groups_sorted_by_largest_amount():
    df = frame()
    df.loc[3, "amount"] = 50.0  # wplyw wiekszy od kazdego wydatku
    g = group_transactions(df, ["counterparty"])
    assert g.Suma.iloc[0] == 50.0
    assert list(g.Suma.abs()) == sorted(g.Suma.abs(), reverse=True)
