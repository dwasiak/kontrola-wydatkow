@echo off
rem Uruchamia aplikacje Kontrola wydatkow (Streamlit) na http://localhost:8501
cd /d "%~dp0"

rem Ustawienia polaczenia z SQL Serverem (logowanie Windows)
set KW_DB_SERVER=localhost\SQLEXPRESS
set KW_DB_NAME=KontrolaWydatkow
set KW_DB_DRIVER=ODBC Driver 17 for SQL Server

if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -m streamlit run app.py
) else (
    python -m streamlit run app.py
)
pause
