from decimal import Decimal

from kontrola_wydatkow.categorization import Rule, TransactionText, categorize, normalize_text, sort_rules


def tx(name="", purpose="", booking="KARTENZAHLUNG", iban="", amount="-10"):
    return TransactionText.from_row(
        {"counterparty_name": name, "purpose": purpose, "booking_text": booking,
         "counterparty_iban": iban, "amount": Decimal(amount)}
    )


def rule(rule_id=1, category_id=1, priority=100, **fields):
    return Rule.from_row({"rule_id": rule_id, "category_id": category_id, "priority": priority, **fields})


def test_normalize_handles_umlauts_and_case():
    assert normalize_text("  MÜNCHEN  Straße ") == "muenchen strasse"


def test_keyword_matches_umlaut_variants():
    r = rule(counterparty_keywords="München")
    assert categorize(tx(name="Erzd.Munchen-Freising"), [r]) is r
    assert categorize(tx(name="Erzd.Muenchen-Freising"), [r]) is r


def test_keyword_list_is_or_and_fields_are_and():
    r = rule(counterparty_keywords="REWE; PENNY", booking_text_keywords="KARTENZAHLUNG")
    assert categorize(tx(name="PENNY SAGT DANKE"), [r]) is r
    assert categorize(tx(name="PENNY SAGT DANKE", booking="LASTSCHRIFT"), [r]) is None


def test_iban_rule_and_sign():
    r = rule(counterparty_ibans="DE00 1000 0000 0000 0000 02", amount_sign="+")
    assert categorize(tx(iban="DE00100000000000000002", amount="5"), [r]) is r
    assert categorize(tx(iban="DE00100000000000000002", amount="-5"), [r]) is None


def test_any_text_checks_name_or_purpose():
    r = rule(any_text_keywords="Kirchensteuer")
    assert categorize(tx(purpose="Kirchensteuer Einzug"), [r]) is r
    assert categorize(tx(name="Kirchensteuer Amt"), [r]) is r


def test_amount_range():
    r = rule(counterparty_keywords="ARAL", amount_min="20", amount_max="100")
    assert categorize(tx(name="ARAL", amount="-50"), [r]) is r
    assert categorize(tx(name="ARAL", amount="-150"), [r]) is None


def test_priority_order_first_match_wins():
    general = rule(rule_id=1, category_id=1, priority=50, counterparty_keywords="REWE")
    specific = rule(rule_id=2, category_id=2, priority=10, counterparty_keywords="REWE", amount_min="100")
    rules = sort_rules([general, specific])
    assert categorize(tx(name="REWE", amount="-150"), rules).category_id == 2
    assert categorize(tx(name="REWE", amount="-15"), rules).category_id == 1


def test_rule_without_conditions_never_matches():
    assert categorize(tx(name="anything"), [rule(amount_sign="-")]) is None
