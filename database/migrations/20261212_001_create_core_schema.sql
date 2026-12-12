-- Podstawowy schemat: konta, importy, kategorie, reguly i transakcje.

CREATE TABLE dbo.bank_account (
    account_id    int IDENTITY(1,1) NOT NULL CONSTRAINT pk_bank_account PRIMARY KEY,
    iban          nvarchar(34)  NOT NULL CONSTRAINT uq_bank_account_iban UNIQUE,
    bank_name     nvarchar(100) NOT NULL,
    display_name  nvarchar(200) NULL,
    currency      char(3)       NOT NULL CONSTRAINT df_bank_account_currency DEFAULT 'EUR',
    created_at    datetime2(0)  NOT NULL CONSTRAINT df_bank_account_created DEFAULT SYSDATETIME()
);
GO

CREATE TABLE dbo.import_batch (
    import_id       int IDENTITY(1,1) NOT NULL CONSTRAINT pk_import_batch PRIMARY KEY,
    account_id      int           NOT NULL CONSTRAINT fk_import_batch_account REFERENCES dbo.bank_account(account_id),
    parser_code     nvarchar(50)  NOT NULL,
    file_name       nvarchar(260) NOT NULL,
    file_sha256     char(64)      NOT NULL,
    period_from     date          NULL,
    period_to       date          NULL,
    rows_in_file    int           NOT NULL,
    rows_inserted   int           NOT NULL,
    rows_duplicate  int           NOT NULL,
    rows_pending    int           NOT NULL,
    pending_replaced int          NOT NULL,
    imported_at     datetime2(0)  NOT NULL CONSTRAINT df_import_batch_imported DEFAULT SYSDATETIME()
);
GO

CREATE TABLE dbo.category (
    category_id     int IDENTITY(1,1) NOT NULL CONSTRAINT pk_category PRIMARY KEY,
    name            nvarchar(100) NOT NULL CONSTRAINT uq_category_name UNIQUE,
    category_group  nvarchar(100) NOT NULL,
    kind            nvarchar(20)  NOT NULL CONSTRAINT ck_category_kind CHECK (kind IN (N'wydatek', N'przychod', N'transfer')),
    sort_order      int           NOT NULL CONSTRAINT df_category_sort DEFAULT 100,
    is_active       bit           NOT NULL CONSTRAINT df_category_active DEFAULT 1
);
GO

-- Regula pasuje, gdy WSZYSTKIE wypelnione warunki sa spelnione.
-- W polach z lista wartosci (oddzielonych srednikiem) wystarczy JEDNA pasujaca wartosc.
CREATE TABLE dbo.category_rule (
    rule_id                int IDENTITY(1,1) NOT NULL CONSTRAINT pk_category_rule PRIMARY KEY,
    name                   nvarchar(200)  NOT NULL,
    category_id            int            NOT NULL CONSTRAINT fk_category_rule_category REFERENCES dbo.category(category_id),
    priority               int            NOT NULL CONSTRAINT df_category_rule_priority DEFAULT 100,
    is_active              bit            NOT NULL CONSTRAINT df_category_rule_active DEFAULT 1,
    counterparty_ibans     nvarchar(2000) NULL,
    counterparty_keywords  nvarchar(2000) NULL,
    purpose_keywords       nvarchar(2000) NULL,
    any_text_keywords      nvarchar(2000) NULL,
    booking_text_keywords  nvarchar(2000) NULL,
    amount_sign            nchar(1)       NULL CONSTRAINT ck_category_rule_sign CHECK (amount_sign IN (N'+', N'-')),
    amount_min             decimal(18,2)  NULL,
    amount_max             decimal(18,2)  NULL,
    notes                  nvarchar(1000) NULL,
    created_at             datetime2(0)   NOT NULL CONSTRAINT df_category_rule_created DEFAULT SYSDATETIME(),
    updated_at             datetime2(0)   NOT NULL CONSTRAINT df_category_rule_updated DEFAULT SYSDATETIME()
);
GO

CREATE TABLE dbo.bank_transaction (
    transaction_id        bigint IDENTITY(1,1) NOT NULL CONSTRAINT pk_bank_transaction PRIMARY KEY,
    account_id            int            NOT NULL CONSTRAINT fk_bank_transaction_account REFERENCES dbo.bank_account(account_id),
    import_id             int            NOT NULL CONSTRAINT fk_bank_transaction_import REFERENCES dbo.import_batch(import_id),
    fingerprint           char(64)       NOT NULL,
    occurrence            int            NOT NULL,
    booking_date          date           NOT NULL,
    value_date            date           NULL,
    amount                decimal(18,2)  NOT NULL,
    currency              char(3)        NOT NULL,
    booking_text          nvarchar(200)  NULL,
    purpose               nvarchar(2000) NULL,
    counterparty_name     nvarchar(500)  NULL,
    counterparty_iban     nvarchar(50)   NULL,
    counterparty_bic      nvarchar(20)   NULL,
    creditor_id           nvarchar(100)  NULL,
    mandate_reference     nvarchar(100)  NULL,
    end_to_end_reference  nvarchar(100)  NULL,
    is_pending            bit            NOT NULL CONSTRAINT df_bank_transaction_pending DEFAULT 0,
    raw_data              nvarchar(max)  NULL,
    category_id           int            NULL CONSTRAINT fk_bank_transaction_category REFERENCES dbo.category(category_id),
    rule_id               int            NULL CONSTRAINT fk_bank_transaction_rule REFERENCES dbo.category_rule(rule_id) ON DELETE SET NULL,
    manual_category_id    int            NULL CONSTRAINT fk_bank_transaction_manual_category REFERENCES dbo.category(category_id),
    note                  nvarchar(500)  NULL,
    created_at            datetime2(0)   NOT NULL CONSTRAINT df_bank_transaction_created DEFAULT SYSDATETIME(),
    CONSTRAINT uq_bank_transaction_fingerprint UNIQUE (account_id, fingerprint, occurrence)
);
GO

CREATE INDEX ix_bank_transaction_booking_date ON dbo.bank_transaction (booking_date) INCLUDE (amount, category_id, manual_category_id);
GO
CREATE INDEX ix_bank_transaction_category ON dbo.bank_transaction (category_id);
GO
