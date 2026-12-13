-- Ustawienia aplikacji zapamietywane miedzy uruchomieniami (np. stan checkboxow).

CREATE TABLE dbo.app_setting (
    setting_key    nvarchar(100) NOT NULL CONSTRAINT pk_app_setting PRIMARY KEY,
    setting_value  nvarchar(max) NULL,
    updated_at     datetime2(0)  NOT NULL CONSTRAINT df_app_setting_updated DEFAULT SYSDATETIME()
);
GO
