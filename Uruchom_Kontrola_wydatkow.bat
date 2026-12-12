@echo off
cd /d "C:\Users\User\OneDrive\Programing\Claude\Komtrola wydatkow"

rem Polaczenie z lokalnym SQL Serverem (jak w P123)
set KW_DB_SERVER=DESKTOP-FP4OP26\SQLEXPRESS
set KW_DB_NAME=KontrolaWydatkow
set KW_DB_DRIVER=ODBC Driver 17 for SQL Server

"C:\Users\User\OneDrive\Programing\Python\Interacive Brokers API\.venv\Scripts\python.exe" -m streamlit run app.py
pause
