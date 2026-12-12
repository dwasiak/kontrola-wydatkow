"""Kategorie i reguly startowe, wpisywane do pustej bazy przy pierwszym uruchomieniu.

To tylko punkt wyjscia przygotowany na podstawie pierwszego wyciagu. Wszystko
mozna potem zmienic lub usunac w aplikacji (zakladka "Reguly i kategorie").
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.engine import Connection

# (nazwa, grupa, rodzaj, kolejnosc)
DEFAULT_CATEGORIES: list[tuple[str, str, str, int]] = [
    ("Zakupy spozywcze", "Zywnosc", "wydatek", 10),
    ("Piekarnia, mieso, napoje", "Zywnosc", "wydatek", 11),
    ("Restauracje i jedzenie na miescie", "Zywnosc", "wydatek", 12),
    ("Czynsz i wspolnota", "Dom", "wydatek", 20),
    ("Energia i media", "Dom", "wydatek", 21),
    ("Telefon i internet", "Dom", "wydatek", 22),
    ("Abonament RTV", "Dom", "wydatek", 23),
    ("Dom i ogrod", "Dom", "wydatek", 24),
    ("Paliwo", "Transport", "wydatek", 30),
    ("Transport publiczny", "Transport", "wydatek", 31),
    ("Ubezpieczenia", "Ubezpieczenia", "wydatek", 40),
    ("Apteka", "Zdrowie", "wydatek", 50),
    ("Lekarze i optyk", "Zdrowie", "wydatek", 51),
    ("Drogeria", "Zakupy", "wydatek", 60),
    ("Odziez i obuwie", "Zakupy", "wydatek", 61),
    ("Zakupy online", "Zakupy", "wydatek", 62),
    ("Szkola i zajecia dzieci", "Dzieci", "wydatek", 70),
    ("Darowizny", "Inne wydatki", "wydatek", 80),
    ("Podatki i oplaty urzedowe", "Podatki", "wydatek", 85),
    ("Kredyty i raty", "Finanse", "wydatek", 90),
    ("Oplaty bankowe", "Finanse", "wydatek", 91),
    ("Wyplaty gotowki", "Gotowka", "wydatek", 95),
    ("Inne wydatki", "Inne wydatki", "wydatek", 99),
    ("Wynagrodzenie", "Przychody", "przychod", 110),
    ("Kindergeld", "Przychody", "przychod", 111),
    ("Inne przychody", "Przychody", "przychod", 119),
    ("Przelewy wlasne", "Transfery", "transfer", 200),
    ("Inwestycje (Interactive Brokers)", "Transfery", "transfer", 201),
    ("Splata karty kredytowej", "Transfery", "transfer", 202),
]

# (priorytet, nazwa, kategoria, warunki)
DEFAULT_RULES: list[tuple[int, str, str, dict]] = [
    # transfery najpierw, zeby nie wpadly do wydatkow
    (10, "Konta wlasne (IBAN)", "Przelewy wlasne", {
        "counterparty_ibans": "DE89700510030043181880; PL09191010482271000635690002; "
                              "DE85500105175433693158; PL40160014621023177540000005",
    }),
    (11, "Interactive Brokers", "Inwestycje (Interactive Brokers)", {"counterparty_keywords": "Interactive Brokers"}),
    (12, "Rozliczenie karty kredytowej", "Splata karty kredytowej", {"booking_text_keywords": "KREDITKARTENABRECHNUNG"}),
    # przychody
    (20, "Wynagrodzenie", "Wynagrodzenie", {"booking_text_keywords": "LOHN; GEHALT", "amount_sign": "+"}),
    (21, "Kindergeld - Familienkasse", "Kindergeld", {"counterparty_keywords": "Familienkasse", "amount_sign": "+"}),
    # gotowka i bank
    (30, "Wyplaty z bankomatu", "Wyplaty gotowki", {"booking_text_keywords": "BARGELDAUSZAHLUNG"}),
    (31, "Oplaty za prowadzenie konta", "Oplaty bankowe", {"booking_text_keywords": "ENTGELTABSCHLUSS; ABSCHLUSS"}),
    # dom
    (40, "Wspolnota mieszkaniowa (WEG)", "Czynsz i wspolnota", {"counterparty_keywords": "WEG Dahlienweg"}),
    (41, "Energia OVE", "Energia i media", {"counterparty_keywords": "OVE Objekt-Versorgung; OVE GMBH"}),
    (42, "Telefon i internet", "Telefon i internet", {"counterparty_keywords": "1+1 Telecom; 1.1 Telecom; Telekom; Vodafone; Telefonica"}),
    (43, "Abonament RTV", "Abonament RTV", {"counterparty_keywords": "Rundfunk; Beitragsservice"}),
    (44, "Markety budowlane i meble", "Dom i ogrod", {"counterparty_keywords": "HAGEBAU; BAUHAUS; HORNBACH; JYSK; IKEA; TOOM"}),
    # zywnosc
    (50, "Supermarkety", "Zakupy spozywcze", {
        "counterparty_keywords": "REWE; PENNY; Kaufland; LIDL; ALDI; NORMA; EDEKA; NETTO; Burg Feinkost; "
                                 "Interspar; KONZUM; PLODINE; PLODIINE; INTERMARCHE; CARREFOUR; Biedronka; Zabka; Delikatesy",
    }),
    (51, "Piekarnie, rzeznicy, napoje", "Piekarnia, mieso, napoje", {
        "counterparty_keywords": "Baeckerei; Backerei; Metzgerei; Getraenke; Teeladen",
    }),
    (52, "Restauracje i bary", "Restauracje i jedzenie na miescie", {
        "counterparty_keywords": "MCDONALD; Burger King; PIZZERIA; Restaurant; Gasthof; Gastro; "
                                 "Corner Hou; Asia Rose; Dunkin; LUKULLUS; LUCANO; PhiloXenia; Pommes; Kebab; Cafe",
    }),
    # transport
    (60, "Stacje paliw", "Paliwo", {
        "counterparty_keywords": "ARAL; ORLEN; Tankstelle; SHELL; ESSO; OMV; Oktan; LUKOIL; PETROL ; Stacja paliw",
    }),
    (61, "Transport publiczny", "Transport publiczny", {"counterparty_keywords": "Verkehrsge; DB Vertrieb; MVV"}),
    # ubezpieczenia
    (70, "Ubezpieczenia", "Ubezpieczenia", {
        "counterparty_keywords": "Versicherung; Lebensvers; Haftpflichtkasse; DEURAG; Aioi Nissay; "
                                 "DELTA DIREKT; Alte Leipziger; Krankenkasse; WGV",
    }),
    # zdrowie
    (80, "Apteki", "Apteka", {"counterparty_keywords": "APOTHEKE"}),
    (81, "Lekarze i optyk", "Lekarze i optyk", {"counterparty_keywords": "Kieferorthop; PVS Reiss; Arzt; Zahnarzt; OPTIK"}),
    # zakupy
    (90, "Drogerie", "Drogeria", {"counterparty_keywords": "DM Drogerie; ROSSMANN; MUELLER; Douglas"}),
    (91, "Odziez i obuwie", "Odziez i obuwie", {
        "counterparty_keywords": "FUSSL; DEICHMANN; H+M; NKD; SUTOR; GALERIA; tkmaxx; TK Maxx; ONLY/; C+A; Zalando",
    }),
    (92, "Platnosci online", "Zakupy online", {"counterparty_keywords": "klarna; PayPal; Amazon"}),
    # dzieci
    (100, "Szkola i zajecia dzieci", "Szkola i zajecia dzieci", {
        "counterparty_keywords": "Musikinstitut; Realschule; Grundschule; Gymnasium; Tennisclub; Kindergarten",
    }),
    # inne
    (110, "Darowizny", "Darowizny", {"counterparty_keywords": "CITIZENGO; Pro Femina; Samariter"}),
    (120, "Urzad skarbowy i gmina", "Podatki i oplaty urzedowe", {
        "counterparty_keywords": "Finanzamt; FK Freising; Stadt Moosburg",
    }),
    (121, "Podatek koscielny", "Podatki i oplaty urzedowe", {"any_text_keywords": "Kirchensteuer"}),
    (130, "Raty kredytow (polecenia zaplaty banku)", "Kredyty i raty", {
        "counterparty_keywords": "Commerzbank AG; Deutsche Bank AG", "booking_text_keywords": "LASTSCHRIFT",
    }),
]


def seed_defaults_if_empty(conn: Connection) -> bool:
    """Wpisuje kategorie i reguly startowe, jesli tabela kategorii jest pusta."""
    if conn.execute(sa.text("SELECT COUNT(*) FROM dbo.category")).scalar():
        return False
    ids: dict[str, int] = {}
    for name, group, kind, order in DEFAULT_CATEGORIES:
        ids[name] = conn.execute(
            sa.text(
                "INSERT INTO dbo.category (name, category_group, kind, sort_order) "
                "OUTPUT INSERTED.category_id VALUES (:n, :g, :k, :s)"
            ),
            {"n": name, "g": group, "k": kind, "s": order},
        ).scalar_one()
    for priority, name, category, conditions in DEFAULT_RULES:
        cols = ["name", "category_id", "priority", "notes", *conditions.keys()]
        params = {
            "name": name,
            "category_id": ids[category],
            "priority": priority,
            "notes": "Regula startowa - do weryfikacji",
            **conditions,
        }
        conn.execute(
            sa.text(
                f"INSERT INTO dbo.category_rule ({', '.join(cols)}) "
                f"VALUES ({', '.join(':' + c for c in cols)})"
            ),
            params,
        )
    return True
