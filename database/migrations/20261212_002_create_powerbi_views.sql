-- Widoki do analizy w Power BI Desktop (Pobierz dane -> SQL Server).
-- Kolumny maja polskie nazwy, kwoty sa w walucie konta.

CREATE VIEW dbo.v_transakcje AS
SELECT
    t.transaction_id                                   AS id_transakcji,
    a.iban                                             AS konto_iban,
    COALESCE(a.display_name, a.bank_name)              AS konto,
    a.bank_name                                        AS bank,
    t.booking_date                                     AS data_ksiegowania,
    t.value_date                                       AS data_waluty,
    YEAR(t.booking_date)                               AS rok,
    MONTH(t.booking_date)                              AS miesiac,
    DATEFROMPARTS(YEAR(t.booking_date), MONTH(t.booking_date), 1) AS poczatek_miesiaca,
    t.amount                                           AS kwota,
    CASE WHEN t.amount < 0 THEN -t.amount ELSE 0 END   AS wydatek,
    CASE WHEN t.amount > 0 THEN t.amount ELSE 0 END    AS wplyw,
    t.currency                                         AS waluta,
    t.booking_text                                     AS typ_operacji,
    t.counterparty_name                                AS kontrahent,
    t.counterparty_iban                                AS konto_kontrahenta,
    t.purpose                                          AS opis,
    COALESCE(t.manual_category_id, t.category_id)      AS id_kategorii,
    COALESCE(c.name, N'Nieskategoryzowane')            AS kategoria,
    COALESCE(c.category_group, N'Nieskategoryzowane')  AS grupa_kategorii,
    COALESCE(c.kind, CASE WHEN t.amount < 0 THEN N'wydatek' ELSE N'przychod' END) AS rodzaj,
    CASE
        WHEN t.manual_category_id IS NOT NULL THEN N'reczna'
        WHEN t.category_id IS NOT NULL THEN N'regula'
        ELSE N'brak'
    END                                                AS zrodlo_kategorii,
    r.name                                             AS regula,
    t.is_pending                                       AS oczekujaca,
    t.note                                             AS notatka,
    t.import_id                                        AS id_importu
FROM dbo.bank_transaction AS t
JOIN dbo.bank_account AS a ON a.account_id = t.account_id
LEFT JOIN dbo.category AS c ON c.category_id = COALESCE(t.manual_category_id, t.category_id)
LEFT JOIN dbo.category_rule AS r ON r.rule_id = t.rule_id AND t.manual_category_id IS NULL;
GO

CREATE VIEW dbo.v_miesieczne_kategorie AS
SELECT
    poczatek_miesiaca,
    rok,
    miesiac,
    konto,
    rodzaj,
    grupa_kategorii,
    kategoria,
    COUNT(*)      AS liczba_transakcji,
    SUM(kwota)    AS kwota,
    SUM(wydatek)  AS wydatki,
    SUM(wplyw)    AS wplywy
FROM dbo.v_transakcje
WHERE oczekujaca = 0
GROUP BY poczatek_miesiaca, rok, miesiac, konto, rodzaj, grupa_kategorii, kategoria;
GO

CREATE VIEW dbo.v_kategorie AS
SELECT
    category_id    AS id_kategorii,
    name           AS kategoria,
    category_group AS grupa_kategorii,
    kind           AS rodzaj,
    sort_order     AS kolejnosc,
    is_active      AS aktywna
FROM dbo.category;
GO
