"""Kontrola wydatkow - aplikacja Streamlit.

Uruchomienie:  streamlit run app.py   (albo Uruchom_Kontrola_wydatkow.bat)
"""

from __future__ import annotations

from datetime import date, timedelta

import altair as alt
import pandas as pd
import streamlit as st

from kontrola_wydatkow import repository as repo
from kontrola_wydatkow.db import initialize
from kontrola_wydatkow.importer import import_statement
from kontrola_wydatkow.parsers import PARSERS, StatementParseError, detect_parser, get_parser
from kontrola_wydatkow.settings import DatabaseSettings

st.set_page_config(page_title="Kontrola wydatkow", page_icon="💶", layout="wide")

# Paleta kategoryczna (kolejnosc stala): niebieski, pomaranczowy, morski
BLUE, ORANGE, GRAY = "#257de0", "#f47230", "#9c9c9c"
UNCATEGORIZED = "Nieskategoryzowane"


# --- polaczenie ---------------------------------------------------------------


@st.cache_resource(show_spinner="Laczenie z SQL Serverem...")
def get_engine():
    return initialize(DatabaseSettings.from_env())


def engine_or_stop():
    try:
        return get_engine()
    except Exception as exc:  # pokazujemy czytelny blad zamiast stack trace
        settings = DatabaseSettings.from_env()
        st.error(
            f"Nie udalo sie polaczyc z SQL Serverem ({settings.describe()}).\n\n"
            "Sprawdz, czy usluga SQL Server dziala i czy ustawienia w pliku "
            "`Uruchom_Kontrola_wydatkow.bat` (KW_DB_SERVER, KW_DB_DRIVER) sa poprawne."
        )
        st.exception(exc)
        st.stop()


def money(value: float) -> str:
    return f"{value:,.2f} €".replace(",", " ").replace(".", ",")


def category_maps(engine):
    cats = repo.list_categories(engine)
    by_id = dict(zip(cats.category_id, cats.name))
    by_name = dict(zip(cats.name, cats.category_id))
    active_names = cats.loc[cats.is_active.astype(bool), "name"].tolist()
    return cats, by_id, by_name, active_names


def date_filter(key: str, df: pd.DataFrame, default_days: int | None = 365):
    if df.empty:
        return None, None
    min_d, max_d = df.booking_date.min().date(), df.booking_date.max().date()
    start = max(min_d, max_d - timedelta(days=default_days)) if default_days else min_d
    value = st.date_input(
        "Okres", value=(start, max_d), min_value=min_d, max_value=max_d, key=key, format="DD.MM.YYYY"
    )
    if isinstance(value, (list, tuple)) and len(value) == 2:
        return value
    return start, max_d


def apply_period(df: pd.DataFrame, period) -> pd.DataFrame:
    start, end = period
    if start is None:
        return df
    return df[(df.booking_date.dt.date >= start) & (df.booking_date.dt.date <= end)]


# --- strony -------------------------------------------------------------------


def page_analysis():
    engine = engine_or_stop()
    st.title("Analiza wydatkow")
    df = repo.transactions_frame(engine)
    if df.empty:
        st.info("Brak danych. Zaimportuj pierwszy wyciag w zakladce **Import wyciagow**.")
        return

    c1, c2, c3, c4 = st.columns([2, 2, 1, 1])
    with c1:
        period = date_filter("analysis_period", df)
    with c2:
        accounts = sorted(df.account_name.unique())
        chosen = st.multiselect("Konta", accounts, default=accounts)
    with c3:
        show_transfers = st.toggle("Pokaz transfery", value=False, help="Przelewy wlasne, inwestycje, splata karty")
    with c4:
        show_pending = st.toggle("Oczekujace", value=False, help="Transakcje jeszcze niezaksiegowane")

    data = apply_period(df, period)
    data = data[data.account_name.isin(chosen)]
    if not show_pending:
        data = data[~data.is_pending.astype(bool)]
    analysed = data if show_transfers else data[data.kind != "transfer"]

    expenses = -analysed.loc[analysed.amount < 0, "amount"].sum()
    income = analysed.loc[analysed.amount > 0, "amount"].sum()
    uncategorized = data[data.category == UNCATEGORIZED]

    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Wydatki", money(expenses))
    k2.metric("Wplywy", money(income))
    k3.metric("Bilans", money(income - expenses))
    k4.metric("Nieskategoryzowane", f"{len(uncategorized)}", help=money(uncategorized.amount.sum()), delta_color="off")
    if len(uncategorized):
        st.caption(
            f"{len(uncategorized)} transakcji nie ma kategorii. Dodaj reguly w zakladce **Nieskategoryzowane**."
        )

    monthly = analysed.assign(month=analysed.booking_date.dt.to_period("M").dt.to_timestamp())
    monthly = (
        monthly.assign(
            Wydatki=monthly.amount.where(monthly.amount < 0, 0) * -1,
            Wplywy=monthly.amount.where(monthly.amount > 0, 0),
        )
        .groupby("month")[["Wydatki", "Wplywy"]]
        .sum()
        .reset_index()
        .melt("month", var_name="Rodzaj", value_name="Kwota")
    )
    st.subheader("Wydatki i wplywy miesiecznie")
    chart = (
        alt.Chart(monthly)
        .mark_bar(cornerRadiusTopLeft=3, cornerRadiusTopRight=3)
        .encode(
            x=alt.X("yearmonth(month):O", title=None, axis=alt.Axis(format="%m.%Y", labelAngle=0)),
            xOffset="Rodzaj:N",
            y=alt.Y("Kwota:Q", title="EUR", axis=alt.Axis(grid=True, gridOpacity=0.3)),
            color=alt.Color(
                "Rodzaj:N",
                scale=alt.Scale(domain=["Wydatki", "Wplywy"], range=[BLUE, ORANGE]),
                legend=alt.Legend(orient="top", title=None),
            ),
            tooltip=[
                alt.Tooltip("yearmonth(month):T", title="Miesiac", format="%m.%Y"),
                alt.Tooltip("Rodzaj:N"),
                alt.Tooltip("Kwota:Q", format=",.2f"),
            ],
        )
        .properties(height=320)
    )
    st.altair_chart(chart, use_container_width=True)

    st.subheader("Struktura wydatkow")
    level = st.radio("Poziom", ["Grupa kategorii", "Kategoria"], horizontal=True, label_visibility="collapsed")
    column = "category_group" if level == "Grupa kategorii" else "category"
    spend = analysed[analysed.amount < 0]
    by_cat = (
        spend.groupby(column)
        .agg(Kwota=("amount", lambda s: -s.sum()), Liczba=("amount", "size"))
        .reset_index()
        .rename(columns={column: "Nazwa"})
        .sort_values("Kwota", ascending=False)
    )
    by_cat["Udzial"] = by_cat.Kwota / by_cat.Kwota.sum() if len(by_cat) else 0
    bars = (
        alt.Chart(by_cat)
        .mark_bar(cornerRadiusTopRight=3, cornerRadiusBottomRight=3)
        .encode(
            y=alt.Y("Nazwa:N", sort="-x", title=None),
            x=alt.X("Kwota:Q", title="EUR", axis=alt.Axis(grid=True, gridOpacity=0.3)),
            color=alt.condition(alt.datum.Nazwa == UNCATEGORIZED, alt.value(GRAY), alt.value(BLUE)),
            tooltip=[
                alt.Tooltip("Nazwa:N"),
                alt.Tooltip("Kwota:Q", format=",.2f"),
                alt.Tooltip("Udzial:Q", format=".1%"),
                alt.Tooltip("Liczba:Q", title="Transakcje"),
            ],
        )
        .properties(height=max(200, 26 * len(by_cat)))
    )
    labels = bars.mark_text(align="left", dx=4, color="#666666").encode(
        text=alt.Text("Kwota:Q", format=",.0f"), color=alt.value("#666666")
    )
    st.altair_chart(bars + labels, use_container_width=True)

    with st.expander("Tabela: wydatki miesiecznie wedlug " + level.lower()):
        pivot = (
            spend.assign(Miesiac=spend.booking_date.dt.strftime("%Y-%m"), Kwota=-spend.amount)
            .pivot_table(index=column, columns="Miesiac", values="Kwota", aggfunc="sum", fill_value=0)
            .sort_index(axis=1)
        )
        pivot["Razem"] = pivot.sum(axis=1)
        st.dataframe(pivot.sort_values("Razem", ascending=False).style.format("{:,.2f}"), use_container_width=True)

    st.subheader("Najwieksi kontrahenci (wydatki)")
    top = (
        spend.assign(Kontrahent=spend.counterparty_name.fillna(spend.booking_text))
        .groupby(["Kontrahent", "category"])
        .agg(Kwota=("amount", lambda s: -s.sum()), Liczba=("amount", "size"))
        .reset_index()
        .rename(columns={"category": "Kategoria"})
        .sort_values("Kwota", ascending=False)
        .head(20)
    )
    st.dataframe(top, hide_index=True, use_container_width=True, column_config={"Kwota": st.column_config.NumberColumn(format="%.2f €")})


def page_import():
    engine = engine_or_stop()
    st.title("Import wyciagow")
    st.write(
        "Wgraj jeden lub kilka plikow. Transakcje, ktore sa juz w bazie, zostana pominiete, "
        "a po imporcie wszystkie transakcje sa ponownie kategoryzowane wedlug regul."
    )
    files = st.file_uploader("Pliki wyciagow", type=["csv", "CSV"], accept_multiple_files=True)
    parser_labels = {p.code: p.label for p in PARSERS}
    for uploaded in files or []:
        data = uploaded.getvalue()
        with st.container(border=True):
            st.markdown(f"**{uploaded.name}**")
            detected = detect_parser(data, uploaded.name)
            codes = list(parser_labels)
            code = st.selectbox(
                "Format",
                codes,
                index=codes.index(detected.code) if detected else 0,
                format_func=parser_labels.get,
                key=f"fmt_{uploaded.file_id}",
            )
            try:
                statement = get_parser(code).parse(data, uploaded.name)
            except StatementParseError as exc:
                st.error(str(exc))
                continue
            start, end = statement.period
            pending = sum(t.is_pending for t in statement.transactions)
            st.write(
                f"Konto: {', '.join(statement.account_ibans)} · okres {start:%d.%m.%Y} - {end:%d.%m.%Y} · "
                f"{len(statement.transactions)} transakcji"
                + (f" (w tym {pending} oczekujacych)" if pending else "")
            )
            done_key = f"done_{uploaded.file_id}"
            if st.session_state.get(done_key):
                st.success(st.session_state[done_key])
                continue
            if st.button("Importuj", key=f"imp_{uploaded.file_id}", type="primary"):
                results = import_statement(engine, statement, uploaded.name, data)
                lines = []
                for r in results:
                    new_booked = r.rows_inserted - min(r.rows_inserted, r.rows_pending)
                    lines.append(
                        f"{r.account_iban}: nowe {new_booked}, juz w bazie {r.rows_duplicate}"
                        + (f", oczekujace {r.rows_pending}" if r.rows_pending else "")
                    )
                lines.append(
                    f"Kategoryzacja calej bazy: {results[0].categorized} z kategoria, "
                    f"{results[0].uncategorized} bez kategorii."
                )
                st.session_state[done_key] = "  \n".join(lines)
                st.rerun()

    st.subheader("Historia importow")
    history = repo.list_imports(engine)
    st.dataframe(
        history.rename(
            columns={
                "import_id": "ID", "imported_at": "Data importu", "iban": "Konto", "file_name": "Plik",
                "parser_code": "Format", "period_from": "Od", "period_to": "Do", "rows_in_file": "W pliku",
                "rows_inserted": "Dodane", "rows_duplicate": "Duplikaty", "rows_pending": "Oczekujace",
                "pending_replaced": "Zastapione oczekujace",
            }
        ),
        hide_index=True,
        use_container_width=True,
    )


def page_transactions():
    engine = engine_or_stop()
    st.title("Transakcje")
    df = repo.transactions_frame(engine)
    if df.empty:
        st.info("Brak transakcji.")
        return
    cats, by_id, by_name, active_names = category_maps(engine)

    c1, c2, c3, c4 = st.columns([2, 2, 2, 1])
    with c1:
        period = date_filter("tx_period", df, default_days=90)
    with c2:
        chosen_cats = st.multiselect("Kategorie", [UNCATEGORIZED] + cats.name.tolist())
    with c3:
        text = st.text_input("Szukaj (kontrahent, opis, IBAN)")
    with c4:
        only_manual = st.toggle("Tylko reczne")

    data = apply_period(df, period)
    if chosen_cats:
        data = data[data.category.isin(chosen_cats)]
    if text:
        needle = text.lower()
        hay = (
            data.counterparty_name.fillna("") + " " + data.purpose.fillna("") + " " + data.counterparty_iban.fillna("")
        ).str.lower()
        data = data[hay.str.contains(needle, regex=False)]
    if only_manual:
        data = data[data.manual_category_id.notna()]

    st.caption(f"{len(data)} transakcji · suma {money(data.amount.sum())}")
    limit = 3000
    if len(data) > limit:
        st.warning(f"Pokazuje pierwsze {limit} transakcji. Zawez filtry, aby zobaczyc reszte.")
        data = data.head(limit)

    view = pd.DataFrame(
        {
            "transaction_id": data.transaction_id,
            "Data": data.booking_date.dt.date,
            "Kwota": data.amount,
            "Kontrahent": data.counterparty_name,
            "Opis": data.purpose,
            "Typ": data.booking_text,
            "Kategoria": data.category,
            "Regula": data.rule_name.where(data.manual_category_id.isna()),
            "Kategoria reczna": data.manual_category_id.map(by_id),
            "Notatka": data.note,
            "IBAN kontrahenta": data.counterparty_iban,
        }
    ).set_index("transaction_id")
    edited = st.data_editor(
        view,
        use_container_width=True,
        height=600,
        disabled=[c for c in view.columns if c not in ("Kategoria reczna", "Notatka")],
        column_config={
            "Kwota": st.column_config.NumberColumn(format="%.2f"),
            "Kategoria reczna": st.column_config.SelectboxColumn(
                options=active_names, help="Ma pierwszenstwo przed regulami. Wyczysc, aby wrocic do reguly."
            ),
            "Data": st.column_config.DateColumn(format="DD.MM.YYYY"),
        },
        key="tx_editor",
    )
    changed = edited[
        (edited["Kategoria reczna"].fillna("") != view["Kategoria reczna"].fillna(""))
        | (edited["Notatka"].fillna("") != view["Notatka"].fillna(""))
    ]
    if st.button(f"Zapisz zmiany ({len(changed)})", disabled=changed.empty, type="primary"):
        repo.update_transactions(
            engine,
            [
                {
                    "transaction_id": tid,
                    "manual_category_id": by_name.get(row["Kategoria reczna"]) if row["Kategoria reczna"] else None,
                    "note": row["Notatka"],
                }
                for tid, row in changed.iterrows()
            ],
        )
        st.success(f"Zapisano {len(changed)} zmian.")
        st.rerun()


def suggested_keyword(name, max_words: int = 3) -> str:
    """Pierwsza czesc tekstu (przed '/'), bez slow z cyframi (numery terminali, daty)."""
    if not isinstance(name, str) or not name:
        return ""
    head = name.split("/")[0].strip()
    words = [w for w in head.split() if not any(ch.isdigit() for ch in w)]
    return " ".join(words[:max_words])


def render_add_category_form(engine, key: str, expanded: bool = False) -> None:
    """Formularz dodawania kategorii (uzywany na kilku stronach)."""
    cats = repo.list_categories(engine)
    groups_list = sorted(cats.category_group.unique())
    with st.expander("Dodaj kategorie", expanded=expanded):
        with st.form(f"add_category_{key}", clear_on_submit=True):
            c1, c2, c3, c4 = st.columns([3, 2, 2, 1])
            name = c1.text_input("Nazwa kategorii")
            group = c2.selectbox("Grupa", ["(nowa grupa = nazwa)"] + groups_list)
            kind = c3.selectbox("Rodzaj", list(repo.CATEGORY_KINDS))
            order = c4.number_input("Kolejnosc", value=100, step=10)
            new_group = st.text_input("Albo wpisz nazwe nowej grupy (opcjonalnie)")
            submitted = st.form_submit_button("Dodaj kategorie", type="primary")
        if submitted:
            chosen_group = new_group.strip() or ("" if group.startswith("(") else group)
            try:
                repo.add_category(engine, name, chosen_group, kind, int(order))
            except ValueError as exc:
                st.error(str(exc))
            else:
                st.session_state["category_added_msg"] = f"Dodano kategorie '{name.strip()}'."
                st.rerun()
    if msg := st.session_state.pop("category_added_msg", None):
        st.success(msg)


def page_uncategorized():
    engine = engine_or_stop()
    st.title("Nieskategoryzowane")
    df = repo.transactions_frame(engine)
    data = df[df.category == UNCATEGORIZED] if not df.empty else df
    if data.empty:
        st.success("Wszystkie transakcje maja kategorie.")
        return
    if msg := st.session_state.pop("rule_saved_msg", None):
        st.success(msg)
    render_add_category_form(engine, "uncategorized")

    groups = (
        data.assign(
            counterparty_name=data.counterparty_name.fillna(""),
            counterparty_iban=data.counterparty_iban.fillna(""),
        )
        .groupby(["counterparty_name", "counterparty_iban", "booking_text"], dropna=False)
        .agg(
            Liczba=("amount", "size"),
            Suma=("amount", "sum"),
            Ostatnia=("booking_date", "max"),
            Opis=("purpose", "first"),
            Min=("amount", lambda a: a.abs().min()),
            Max=("amount", lambda a: a.abs().max()),
        )
        .reset_index()
        .sort_values(["Liczba", "Suma"], ascending=[False, True])
    )
    st.caption(
        f"{len(data)} transakcji bez kategorii w {len(groups)} grupach. "
        "Kliknij pole na poczatku wiersza, aby otworzyc okno nowej reguly (mozna w nim tez dodac kategorie)."
    )
    table_key = f"unc_table_{st.session_state.get('unc_table_ver', 0)}"
    selection = st.dataframe(
        groups.drop(columns=["Min", "Max"]).rename(
            columns={"counterparty_name": "Kontrahent", "counterparty_iban": "IBAN", "booking_text": "Typ"}
        ),
        hide_index=True,
        use_container_width=True,
        height=420,
        on_select="rerun",
        selection_mode="single-row",
        key=table_key,
        column_config={
            "Suma": st.column_config.NumberColumn(format="%.2f"),
            "Ostatnia": st.column_config.DateColumn(format="DD.MM.YYYY"),
        },
    )
    rows = selection.selection.rows if selection else []
    if not rows:
        st.session_state.pop("unc_dialog_opened_for", None)
        return
    group = groups.iloc[rows[0]]
    group_key = f"g{rows[0]}_{group.counterparty_name}_{group.counterparty_iban}_{group.booking_text}"

    if DIALOG is None:  # starsza wersja Streamlit bez okien dialogowych
        st.subheader("Nowa regula dla zaznaczonej grupy")
        render_rule_builder(engine, group, f"g{rows[0]}")
        return

    reopen = st.button("Otworz okno reguly dla zaznaczonego wiersza")
    if reopen or st.session_state.get("unc_dialog_opened_for") != group_key:
        st.session_state["unc_dialog_opened_for"] = group_key
        rule_dialog(engine, group, f"g{rows[0]}")


DIALOG = getattr(st, "dialog", None) or getattr(st, "experimental_dialog", None)


def _rule_dialog_body(engine, group: pd.Series, key: str) -> None:
    title = group.counterparty_name or group.booking_text or "(bez nazwy)"
    st.caption(f"{title} · {int(group.Liczba)} transakcji · {money(group.Suma)}")
    render_rule_builder(engine, group, key)


rule_dialog = DIALOG("Nowa regula", width="large")(_rule_dialog_body) if DIALOG else None


NEW_CATEGORY = "+ Nowa kategoria..."
COPY_SETTINGS_KEY = "uncategorized.copy_fields"
# pole -> (etykieta checkboxa, domyslnie zaznaczone)
COPY_FIELDS = {
    "counterparty": ("Kontrahent", True),
    "iban": ("IBAN kontrahenta", False),
    "booking_text": ("Typ operacji", False),
    "purpose": ("Opis", False),
    "sign": ("Znak kwoty", False),
    "amount": ("Zakres kwoty", False),
}


def _save_copy_fields(engine) -> None:
    repo.set_setting(
        engine,
        COPY_SETTINGS_KEY,
        {field: bool(st.session_state.get(f"copy_{field}")) for field in COPY_FIELDS},
    )


def render_rule_builder(engine, group: pd.Series, key: str) -> None:
    """Formularz reguly z checkboxami wyboru kopiowanych pol (stan zapamietywany w bazie)."""
    cats, _, by_name, active_names = category_maps(engine)

    saved = repo.get_setting(engine, COPY_SETTINGS_KEY, {}) or {}
    for field, (_, default) in COPY_FIELDS.items():
        st.session_state.setdefault(f"copy_{field}", bool(saved.get(field, default)))

    left, right = st.columns([1, 2])
    with left:
        st.markdown("**Kopiuj do reguly**")
        st.caption("Wybor jest zapamietywany.")
        for field, (label, _) in COPY_FIELDS.items():
            st.checkbox(label, key=f"copy_{field}", on_change=_save_copy_fields, args=(engine,))

    is_expense = group.Suma < 0
    sources = {
        "counterparty": suggested_keyword(group.counterparty_name),
        "iban": group.counterparty_iban,
        "booking_text": group.booking_text or "",
        "purpose": suggested_keyword(group.Opis, max_words=4),
    }
    rule: dict = {"is_active": True}
    with right:
        st.markdown("**Warunki** (mozesz je poprawic; kilka wartosci oddziel srednikiem)")
        if st.session_state["copy_counterparty"]:
            rule["counterparty_keywords"] = st.text_input(
                "Slowa w nazwie kontrahenta", value=sources["counterparty"], key=f"cp_{key}"
            )
        if st.session_state["copy_iban"]:
            if not sources["iban"]:
                st.caption("Ta grupa nie ma IBAN kontrahenta.")
            rule["counterparty_ibans"] = st.text_input("IBAN kontrahenta", value=sources["iban"], key=f"iban_{key}")
            if (group.booking_text or "").startswith("KARTENZAHLUNG"):
                st.caption("Uwaga: przy platnosci karta IBAN nalezy do operatora platnosci, wspolnego dla wielu sklepow.")
        if st.session_state["copy_booking_text"]:
            rule["booking_text_keywords"] = st.text_input(
                "Typ operacji", value=sources["booking_text"], key=f"bt_{key}"
            )
        if st.session_state["copy_purpose"]:
            rule["purpose_keywords"] = st.text_input("Slowa w opisie", value=sources["purpose"], key=f"pur_{key}")
        if st.session_state["copy_sign"]:
            rule["amount_sign"] = "-" if is_expense else "+"
            st.caption(f"Znak kwoty: {'obciazenia (-)' if is_expense else 'uznania (+)'}")
        if st.session_state["copy_amount"]:
            a1, a2 = st.columns(2)
            rule["amount_min"] = a1.number_input(
                "Kwota od", value=float(group.Min), min_value=0.0, step=1.0, format="%.2f", key=f"amin_{key}"
            )
            rule["amount_max"] = a2.number_input(
                "Kwota do", value=float(group.Max), min_value=0.0, step=1.0, format="%.2f", key=f"amax_{key}"
            )
        if not any(rule.get(f) for f in ("counterparty_keywords", "counterparty_ibans", "booking_text_keywords", "purpose_keywords")):
            st.warning("Zaznacz i wypelnij co najmniej jedno z pol: kontrahent, IBAN, typ operacji albo opis.")

        st.markdown("**Kategoria i regula**")
        options = [NEW_CATEGORY] + active_names
        category = st.selectbox("Kategoria", options, index=1 if active_names else 0, key=f"cat_{key}")
        new_category = None
        if category == NEW_CATEGORY:
            n1, n2, n3 = st.columns(3)
            groups_list = sorted(cats.category_group.unique())
            new_category = {
                "name": n1.text_input("Nazwa nowej kategorii", key=f"ncn_{key}"),
                "category_group": n2.selectbox(
                    "Grupa", groups_list + ["(taka jak nazwa)"], index=len(groups_list), key=f"ncg_{key}"
                ),
                "kind": n3.selectbox(
                    "Rodzaj", list(repo.CATEGORY_KINDS), index=0 if is_expense else 1, key=f"nck_{key}"
                ),
            }
            if new_category["category_group"] == "(taka jak nazwa)":
                new_category["category_group"] = new_category["name"]
        r1, r2 = st.columns([3, 1])
        rule["name"] = r1.text_input(
            "Nazwa reguly",
            value=sources["counterparty"] or sources["purpose"] or sources["booking_text"],
            key=f"name_{key}",
        )
        rule["priority"] = int(r2.number_input("Priorytet", value=100, step=10, key=f"prio_{key}",
                                               help="Nizszy = wazniejszy"))

    rule["category_id"] = by_name.get(category, 0)
    matches = repo.preview_rule_matches(engine, rule)
    already = matches[matches.category != UNCATEGORIZED]
    st.write(
        f"Regula pasuje do **{len(matches)}** transakcji"
        + (f", w tym {len(already)} majacych juz inna kategorie (wygrywa regula o nizszym priorytecie)." if len(already) else ".")
    )
    st.dataframe(
        matches[["booking_date", "amount", "counterparty_name", "purpose", "category"]].head(50),
        hide_index=True,
        use_container_width=True,
        column_config={"booking_date": st.column_config.DateColumn("Data", format="DD.MM.YYYY")},
    )
    if st.button("Zapisz regule i przelicz kategorie", type="primary", disabled=matches.empty, key=f"save_{key}"):
        try:
            if new_category is not None:
                rule["category_id"] = repo.add_category(engine, **new_category)
            repo.add_rule(engine, **rule)
        except ValueError as exc:
            st.error(str(exc))
            return
        stats = repo.recategorize(engine)
        st.session_state["rule_saved_msg"] = (
            f"Zapisano regule '{rule['name']}'"
            + (f" i kategorie '{new_category['name']}'" if new_category else "")
            + f". Bez kategorii zostalo {stats.uncategorized} transakcji."
        )
        st.session_state["unc_table_ver"] = st.session_state.get("unc_table_ver", 0) + 1
        st.session_state.pop("unc_dialog_opened_for", None)
        st.rerun()


def page_rules():
    engine = engine_or_stop()
    st.title("Reguly i kategorie")
    cats, by_id, by_name, active_names = category_maps(engine)
    render_add_category_form(engine, "rules")
    cats, by_id, by_name, active_names = category_maps(engine)
    tab_rules, tab_cats = st.tabs(["Reguly", "Kategorie"])

    with tab_rules:
        st.write(
            "Regula pasuje, gdy spelnione sa **wszystkie** wypelnione warunki. W polach z lista "
            "(oddzielone `;`) wystarczy **jedna** pasujaca wartosc. Wielkosc liter i umlauty nie maja "
            "znaczenia. Wygrywa pierwsza pasujaca regula wedlug priorytetu (nizszy = wazniejszy). "
            "Kategoria ustawiona recznie przy transakcji ma pierwszenstwo przed regulami."
        )
        rules = repo.list_rules(engine)
        rules["category"] = rules.category_id.map(by_id)
        view = rules[
            ["rule_id", "priority", "is_active", "name", "category", "counterparty_ibans", "counterparty_keywords",
             "purpose_keywords", "any_text_keywords", "booking_text_keywords", "amount_sign", "amount_min",
             "amount_max", "notes"]
        ]
        edited = st.data_editor(
            view,
            num_rows="dynamic",
            hide_index=True,
            use_container_width=True,
            height=560,
            key="rules_editor",
            column_config={
                "rule_id": st.column_config.NumberColumn("ID", disabled=True),
                "priority": st.column_config.NumberColumn("Priorytet", step=1, default=100),
                "is_active": st.column_config.CheckboxColumn("Aktywna", default=True),
                "name": st.column_config.TextColumn("Nazwa", required=True),
                "category": st.column_config.SelectboxColumn("Kategoria", options=active_names, required=True),
                "counterparty_ibans": st.column_config.TextColumn("IBAN kontrahenta"),
                "counterparty_keywords": st.column_config.TextColumn("Slowa: kontrahent"),
                "purpose_keywords": st.column_config.TextColumn("Slowa: opis"),
                "any_text_keywords": st.column_config.TextColumn("Slowa: kontrahent lub opis"),
                "booking_text_keywords": st.column_config.TextColumn("Typ operacji"),
                "amount_sign": st.column_config.SelectboxColumn("Znak", options=["-", "+"]),
                "amount_min": st.column_config.NumberColumn("Kwota od", format="%.2f"),
                "amount_max": st.column_config.NumberColumn("Kwota do", format="%.2f"),
                "notes": st.column_config.TextColumn("Notatki"),
            },
        )
        kept = set(edited.rule_id.dropna().astype(int))
        deleted = [int(r) for r in rules.rule_id if int(r) not in kept]
        if deleted:
            st.warning(
                f"Usunieto z tabeli {len(deleted)} regul(y): "
                + ", ".join(rules.set_index("rule_id").loc[deleted, "name"])
                + ". Kliknij **Zapisz**, aby usunac je z bazy."
            )
        if st.button("Zapisz reguly i przelicz kategorie", type="primary"):
            to_save = edited.assign(category_id=edited.category.map(by_name)).drop(columns=["category"])
            try:
                repo.save_rules(engine, to_save, deleted)
            except ValueError as exc:
                st.error(str(exc))
            else:
                stats = repo.recategorize(engine)
                st.session_state["rules_msg"] = (
                    f"Zapisano{f' (usunieto {len(deleted)} regul)' if deleted else ''}. "
                    f"Zmieniono kategorie {stats.changed} transakcji; bez kategorii: {stats.uncategorized} z {stats.total}."
                )
                st.session_state.pop("rules_editor", None)
                st.rerun()
        if msg := st.session_state.pop("rules_msg", None):
            st.success(msg)

        st.divider()
        st.subheader("Usun reguly")
        labels = {int(r.rule_id): f"{r.rule_id}: {r.name} -> {r.category}" for r in rules.itertuples()}
        to_delete = st.multiselect("Reguly do usuniecia", list(labels), format_func=labels.get, key="rules_to_delete")
        if to_delete:
            affected = repo.count_transactions_by_rules(engine, to_delete)
            st.write(
                f"Te reguly kategoryzuja teraz **{affected}** transakcji. Po usunieciu zostana one "
                "skategoryzowane innymi regulami albo trafia do Nieskategoryzowanych."
            )
            if st.button(f"Usun {len(to_delete)} regul(e) i przelicz kategorie", type="primary", key="delete_rules_btn"):
                repo.delete_rules(engine, to_delete)
                stats = repo.recategorize(engine)
                st.session_state["rules_msg"] = (
                    f"Usunieto {len(to_delete)} regul(e). Bez kategorii: {stats.uncategorized} z {stats.total}."
                )
                st.session_state.pop("rules_to_delete", None)
                st.session_state.pop("rules_editor", None)
                st.rerun()

        st.divider()
        st.subheader("Sprawdz regule")
        if not rules.empty:
            chosen = st.selectbox(
                "Regula", rules.rule_id, format_func=lambda r: f"{r}: {rules.set_index('rule_id').loc[r, 'name']}"
            )
            row = rules.set_index("rule_id").loc[chosen].to_dict()
            matches = repo.preview_rule_matches(engine, row)
            st.caption(f"Pasuje do {len(matches)} transakcji (pokazane do 500).")
            st.dataframe(
                matches[["booking_date", "amount", "counterparty_name", "purpose", "category", "rule_name"]],
                hide_index=True,
                use_container_width=True,
            )

    with tab_cats:
        st.write(
            "Rodzaj **transfer** oznacza przeplywy, ktore nie sa wydatkiem ani dochodem (np. przelewy "
            "miedzy wlasnymi kontami). Domyslnie nie sa liczone w analizie. Kategorii uzywanych "
            "w transakcjach nie usuwa sie - wystarczy je wylaczyc."
        )
        edited_cats = st.data_editor(
            cats,
            num_rows="dynamic",
            hide_index=True,
            use_container_width=True,
            key="cats_editor",
            column_config={
                "category_id": st.column_config.NumberColumn("ID", disabled=True),
                "name": st.column_config.TextColumn("Nazwa", required=True),
                "category_group": st.column_config.TextColumn("Grupa"),
                "kind": st.column_config.SelectboxColumn("Rodzaj", options=list(repo.CATEGORY_KINDS), default="wydatek"),
                "sort_order": st.column_config.NumberColumn("Kolejnosc", default=100),
                "is_active": st.column_config.CheckboxColumn("Aktywna", default=True),
            },
        )
        if st.button("Zapisz kategorie", type="primary"):
            try:
                repo.save_categories(engine, edited_cats)
            except Exception as exc:
                st.error(f"Nie zapisano: {exc}")
            else:
                st.success("Zapisano kategorie.")
                st.rerun()


def page_settings():
    engine = engine_or_stop()
    settings = DatabaseSettings.from_env()
    st.title("Ustawienia")
    st.write(f"Baza danych: **{settings.describe()}**")
    if st.button("Przelicz kategorie wszystkich transakcji"):
        stats = repo.recategorize(engine)
        st.success(f"Zmieniono {stats.changed}; bez kategorii {stats.uncategorized} z {stats.total}.")

    st.subheader("Konta")
    accounts = repo.list_accounts(engine)
    for row in accounts.itertuples():
        c1, c2 = st.columns([3, 1])
        new_name = c1.text_input(f"{row.iban} ({row.bank_name})", value=row.display_name or "", key=f"acc_{row.account_id}")
        if c2.button("Zapisz", key=f"acc_save_{row.account_id}") and new_name != (row.display_name or ""):
            repo.update_account_name(engine, row.account_id, new_name)
            st.rerun()

    st.subheader("Power BI Desktop")
    server = settings.server if not settings.url_override else "(z KW_DB_URL)"
    st.markdown(
        f"""
1. **Pobierz dane → SQL Server**.
2. Serwer: `{server}`, baza danych: `{settings.database}`, tryb **Importuj**.
3. Zaznacz widoki:
   - `dbo.v_transakcje` - kazda transakcja z kategoria, grupa, rodzajem, miesiacem, kolumnami `wydatek` i `wplyw`,
   - `dbo.v_miesieczne_kategorie` - gotowe sumy miesieczne wedlug kategorii,
   - `dbo.v_kategorie` - slownik kategorii.
4. Po kolejnym imporcie w aplikacji kliknij w Power BI **Odswiez**.

Wskazowka: w analizie wydatkow filtruj `rodzaj = "wydatek"` i `oczekujaca = 0`.
"""
    )


pages = [
    st.Page(page_analysis, title="Analiza", icon="📊", default=True),
    st.Page(page_import, title="Import wyciagow", icon="📥"),
    st.Page(page_transactions, title="Transakcje", icon="📄"),
    st.Page(page_uncategorized, title="Nieskategoryzowane", icon="❓"),
    st.Page(page_rules, title="Reguly i kategorie", icon="🏷️"),
    st.Page(page_settings, title="Ustawienia", icon="⚙️"),
]
st.navigation(pages).run()
