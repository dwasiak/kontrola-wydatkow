"""Kontrola wydatkow - aplikacja Streamlit.

Uruchomienie:  streamlit run app.py   (albo Uruchom_Kontrola_wydatkow.bat)
"""

from __future__ import annotations

import zlib
from datetime import date, timedelta

import altair as alt
import pandas as pd
import streamlit as st

from kontrola_wydatkow import repository as repo
from kontrola_wydatkow.db import initialize
from kontrola_wydatkow.categorization import normalize_text
from kontrola_wydatkow.formatting import format_amount, format_number, parse_amount
from kontrola_wydatkow.grouping import GROUP_FIELDS, group_transactions, resolve_active_selection
from kontrola_wydatkow.importer import import_statement
from kontrola_wydatkow.parsers import PARSERS, StatementParseError, detect_parser, get_parser
from kontrola_wydatkow.settings import DatabaseSettings

st.set_page_config(page_title="Kontrola wydatkow", page_icon="💶", layout="wide")

# Paleta kategoryczna (kolejnosc stala): niebieski, pomaranczowy, morski
BLUE, ORANGE, GRAY = "#257de0", "#f47230", "#9c9c9c"
UNCATEGORIZED = "Nieskategoryzowane"
# etykiety osi wykresow: 12.345 (kropka jako separator tysiecy)
AXIS_LABEL = "replace(format(datum.value, ',.0f'), ',', '.')"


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


def money(value, currency: str | None = "EUR") -> str:
    return format_amount(value, currency)


def read_amount(text):
    """Kwota z pola tekstowego; przy blednym formacie pokazuje komunikat i zwraca None."""
    try:
        return parse_amount(text)
    except ValueError:
        st.error(f"Niepoprawna kwota: {text}. Uzyj formatu 1.234,56")
        return None


def styled(df: pd.DataFrame, money_columns: list[str], currency: str | None = "EUR"):
    """Tabela z kwotami w formacie 1.234,56 € (sortowanie nadal po wartosciach liczbowych)."""
    return df.style.format({c: (lambda v, cur=currency: format_amount(v, cur)) for c in money_columns if c in df})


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
    k4.metric("Nieskategoryzowane", f"{len(uncategorized)}", help=f"Suma: {money(uncategorized.amount.sum())}")
    if len(uncategorized):
        st.caption(
            f"{len(uncategorized)} transakcji nie ma kategorii. Dodaj reguly w zakladce **Transakcje zgrupowane**."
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
    monthly["Kwota_txt"] = monthly.Kwota.map(money)
    st.subheader("Wydatki i wplywy miesiecznie")
    chart = (
        alt.Chart(monthly)
        .mark_bar(cornerRadiusTopLeft=3, cornerRadiusTopRight=3)
        .encode(
            x=alt.X("yearmonth(month):O", title=None, axis=alt.Axis(format="%m.%Y", labelAngle=0)),
            xOffset="Rodzaj:N",
            y=alt.Y("Kwota:Q", title="EUR", axis=alt.Axis(grid=True, gridOpacity=0.3, labelExpr=AXIS_LABEL)),
            color=alt.Color(
                "Rodzaj:N",
                scale=alt.Scale(domain=["Wydatki", "Wplywy"], range=[BLUE, ORANGE]),
                legend=alt.Legend(orient="top", title=None),
            ),
            tooltip=[
                alt.Tooltip("yearmonth(month):T", title="Miesiac", format="%m.%Y"),
                alt.Tooltip("Rodzaj:N"),
                alt.Tooltip("Kwota_txt:N", title="Kwota"),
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
    by_cat["Kwota_txt"] = by_cat.Kwota.map(money)
    by_cat["Etykieta"] = by_cat.Kwota.map(lambda v: format_number(v, 0))
    bars = (
        alt.Chart(by_cat)
        .mark_bar(cornerRadiusTopRight=3, cornerRadiusBottomRight=3)
        .encode(
            y=alt.Y("Nazwa:N", sort="-x", title=None),
            x=alt.X("Kwota:Q", title="EUR", axis=alt.Axis(grid=True, gridOpacity=0.3, labelExpr=AXIS_LABEL)),
            color=alt.condition(alt.datum.Nazwa == UNCATEGORIZED, alt.value(GRAY), alt.value(BLUE)),
            tooltip=[
                alt.Tooltip("Nazwa:N"),
                alt.Tooltip("Kwota_txt:N", title="Kwota"),
                alt.Tooltip("Udzial:Q", format=".1%"),
                alt.Tooltip("Liczba:Q", title="Transakcje"),
            ],
        )
        .properties(height=max(200, 26 * len(by_cat)))
    )
    labels = bars.mark_text(align="left", dx=4, color="#666666").encode(
        text=alt.Text("Etykieta:N"), color=alt.value("#666666")
    )
    st.altair_chart(bars + labels, use_container_width=True)

    with st.expander("Tabela: wydatki miesiecznie wedlug " + level.lower()):
        pivot = (
            spend.assign(Miesiac=spend.booking_date.dt.strftime("%Y-%m"), Kwota=-spend.amount)
            .pivot_table(index=column, columns="Miesiac", values="Kwota", aggfunc="sum", fill_value=0)
            .sort_index(axis=1)
        )
        pivot["Razem"] = pivot.sum(axis=1)
        st.dataframe(pivot.sort_values("Razem", ascending=False).style.format(format_number), use_container_width=True)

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
    st.dataframe(styled(top, ["Kwota"]), hide_index=True, use_container_width=True)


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
    show_flash()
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
            "Kontrahent": data.counterparty_name.fillna(""),
            "Opis": data.purpose.fillna(""),
            "Typ": data.booking_text.fillna(""),
            "Kategoria": data.category,
            "Regula": data.rule_name.where(data.manual_category_id.isna()),
            "Kategoria reczna": data.manual_category_id.map(by_id),
            "Notatka": data.note,
            "IBAN kontrahenta": data.counterparty_iban,
            "Regula ›": False,
        }
    ).set_index("transaction_id")
    st.caption(
        "Zaznacz pole **Regula ›** przy transakcji, aby utworzyc dla niej regule albo edytowac regule, "
        "ktora ja skategoryzowala. Kategorie reczna i notatke zapisujesz przyciskiem pod tabela."
    )
    editor_key = table_key("tx_editor")
    edited = st.data_editor(
        styled(view, ["Kwota"], _mode(data.currency) or "EUR"),
        use_container_width=True,
        height=600,
        disabled=[c for c in view.columns if c not in ("Kategoria reczna", "Notatka", "Regula ›")],
        column_config={
            "Regula ›": st.column_config.CheckboxColumn(
                "Regula ›", help="Otwiera okno reguly dla tej transakcji", default=False
            ),
            "Kategoria reczna": st.column_config.SelectboxColumn(
                options=active_names, help="Ma pierwszenstwo przed regulami. Wyczysc, aby wrocic do reguly."
            ),
            "Data": st.column_config.DateColumn(format="DD.MM.YYYY"),
        },
        key=editor_key,
    )
    rule_rows = edited.index[edited["Regula ›"].fillna(False).astype(bool)].tolist()
    prev = st.session_state.get("tx_rule_prev", set())
    st.session_state["tx_rule_prev"] = set(rule_rows)
    if rule_rows:
        newly = [r for r in rule_rows if r not in prev]
        tid = int(newly[-1] if newly else rule_rows[-1])
        row = data.set_index("transaction_id").loc[tid]
        title = f"{row.booking_date:%d.%m.%Y} · {row.counterparty_name or row.booking_text or ''}"
        show_transactions_panel(engine, [tid], title, "tx")
    else:
        st.session_state.pop("dialog_opened_for", None)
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


def resolve_group(query: str | None, groups: list[str]) -> str | None:
    """Wpisana grupa -> istniejaca grupa (bez wzgledu na wielkosc liter/umlauty), nowa nazwa albo None."""
    query = (query or "").strip()
    if not query:
        return None
    needle = normalize_text(query)
    return next((g for g in groups if normalize_text(g) == needle), query)


def _set_group(state_key: str, group: str) -> None:
    st.session_state[state_key] = group


def group_select(groups: list[str], key: str) -> str | None:
    """Pole grupy kategorii z wyszukiwaniem: wpisz fragment, kliknij pasujaca grupe albo zostaw nowa nazwe.

    Dziala w kazdej wersji Streamlit (bez accept_new_options). Wartosc pola jest w
    st.session_state[f"{key}_q"]; zwraca nazwe grupy albo None (= taka jak nazwa kategorii).
    """
    query_key = f"{key}_q"
    query = st.text_input(
        "Grupa", key=query_key, placeholder="Wpisz, aby wyszukac grupe albo podac nowa",
        help="Puste pole = grupa o takiej samej nazwie jak kategoria.",
    )
    chosen = resolve_group(query, groups)
    if chosen is None:
        st.caption("Grupa: taka jak nazwa kategorii. Wybierz grupe ponizej albo wpisz jej fragment.")
        matches = groups
    elif chosen in groups:
        st.caption(f"Grupa: **{chosen}** (istniejaca)")
        matches = []
    else:
        needle = normalize_text(query)
        matches = [g for g in groups if needle in normalize_text(g)]
        st.caption(f"Grupa: **{chosen}** (nowa)" + (" - albo wybierz pasujaca:" if matches else ""))
    for g in matches[:12]:
        st.button(g, key=f"{key}_opt_{g}", use_container_width=True, on_click=_set_group, args=(query_key, g))
    if len(matches) > 12:
        st.caption(f"... i {len(matches) - 12} wiecej - wpisz dokladniej.")
    return chosen


def _add_category_from_form(engine, key: str, groups: list[str]) -> None:
    """Callback formularza "Dodaj kategorie" (czysci pola po dodaniu)."""
    name = (st.session_state.get(f"{key}_name") or "").strip()
    group = resolve_group(st.session_state.get(f"{key}_grp_q"), groups)
    try:
        repo.add_category(engine, name, group or name, st.session_state.get(f"{key}_kind"),
                          int(st.session_state.get(f"{key}_order") or 100))
    except ValueError as exc:
        st.session_state[f"{key}_msg"] = ("error", str(exc))
        return
    st.session_state[f"{key}_msg"] = ("ok", f"Dodano kategorie '{name}' w grupie '{group or name}'.")
    st.session_state[f"{key}_name"] = ""
    st.session_state[f"{key}_grp_q"] = ""


def render_add_category_form(engine, key: str, expanded: bool = False) -> None:
    """Formularz dodawania kategorii (uzywany na kilku stronach)."""
    cats = repo.list_categories(engine)
    groups_list = sorted(cats.category_group.unique())
    k = f"addcat_{key}"
    with st.expander("Dodaj kategorie", expanded=expanded):
        c1, c2 = st.columns([3, 2])
        with c1:
            st.text_input("Nazwa kategorii", key=f"{k}_name")
            st.selectbox("Rodzaj", list(repo.CATEGORY_KINDS), key=f"{k}_kind")
            st.number_input("Kolejnosc", value=100, step=10, key=f"{k}_order")
            st.button("Dodaj kategorie", type="primary", key=f"{k}_add", on_click=_add_category_from_form,
                      args=(engine, k, groups_list))
            msg = st.session_state.pop(f"{k}_msg", None)
            if msg:
                (st.error if msg[0] == "error" else st.success)(msg[1])
        with c2:
            group_select(groups_list, key=f"{k}_grp")


def show_flash() -> None:
    if msg := st.session_state.pop("flash", None):
        st.success(msg)


def finish_dialog(message: str) -> None:
    """Zamyka okno po zapisie: komunikat, wyczyszczenie zaznaczen w tabelach, pelny rerun."""
    st.session_state["flash"] = message
    st.session_state["table_ver"] = st.session_state.get("table_ver", 0) + 1
    for key in ("dialog_opened_for", "rule_inline"):
        st.session_state.pop(key, None)
    st.rerun()


def table_key(name: str) -> str:
    return f"{name}_{st.session_state.get('table_ver', 0)}"


def open_dialog_once(marker, open_fn, *args) -> None:
    """Otwiera okno raz dla danego zaznaczenia (kolejne reruny strony go nie otwieraja)."""
    if st.session_state.get("dialog_opened_for") != marker:
        st.session_state["dialog_opened_for"] = marker
        open_fn(*args)


def _mode(series: pd.Series) -> str:
    values = series.dropna().astype(str)
    values = values[values.str.strip() != ""]
    return values.mode().iloc[0] if not values.empty else ""


def rule_source(tx: pd.DataFrame) -> dict:
    """Dane do wypelnienia nowej reguly z jednej lub wielu transakcji (najczestsze wartosci)."""
    return {
        "counterparty_name": _mode(tx.counterparty_name),
        "counterparty_iban": _mode(tx.counterparty_iban),
        "booking_text": _mode(tx.booking_text),
        "purpose": _mode(tx.purpose),
        "total": float(tx.amount.sum()),
        "amount_min": float(tx.amount.abs().min()),
        "amount_max": float(tx.amount.abs().max()),
        "count": len(tx),
        "currency": _mode(tx.currency) or "EUR",
    }


TX_COLUMNS = {
    "booking_date": "Data",
    "amount": "Kwota",
    "counterparty_name": "Kontrahent",
    "purpose": "Opis",
    "booking_text": "Typ",
    "category": "Kategoria",
    "category_source": "Zrodlo kategorii",
    "rule_label": "Regula",
}


def tx_view(tx: pd.DataFrame) -> pd.DataFrame:
    view = tx.assign(
        category_source=tx.manual_category_id.notna().map({True: "reczna", False: "regula"}).where(
            tx.category != UNCATEGORIZED, "brak"
        ),
        rule_label=tx.rule_name.where(tx.manual_category_id.isna(), ""),
    )
    return view[list(TX_COLUMNS)].rename(columns=TX_COLUMNS)


def tx_table(tx: pd.DataFrame, key: str | None = None, height: int | None = None, selectable: bool = False):
    """Tabela transakcji z kategoria, zrodlem kategorii i regula (kwoty w formacie 1.234,56 €)."""
    view = tx_view(tx).fillna({"Kontrahent": "", "Opis": "", "Typ": "", "Regula": ""})
    kwargs = dict(
        hide_index=True,
        use_container_width=True,
        height=height or min(360, 38 + 35 * max(len(tx), 1)),
        column_config={"Data": st.column_config.DateColumn(format="DD.MM.YYYY")},
    )
    if selectable:
        kwargs.update(on_select="rerun", selection_mode="single-row", key=key)
    return st.dataframe(styled(view, ["Kwota"], _mode(tx.currency) or "EUR"), **kwargs)


DIALOG_UNCAT_KEY = "dialog.only_uncategorized"


def _transactions_dialog_body(engine, transaction_ids: list[int], title: str, key: str) -> None:
    """Okno grupy (lub jednej transakcji) z zakladkami Transakcje i Reguly."""
    df = repo.transactions_frame(engine)
    tx = df[df.transaction_id.isin(transaction_ids)]
    if tx.empty:
        st.warning("Te transakcje juz nie istnieja.")
        return
    currency = _mode(tx.currency) or "EUR"
    st.caption(f"{title} · {len(tx)} transakcji · suma {money(tx.amount.sum(), currency)}")
    tab_tx, tab_rules = st.tabs(["Transakcje", "Reguly"])

    with tab_tx:
        if "dlg_only_uncat" not in st.session_state:
            st.session_state["dlg_only_uncat"] = bool(repo.get_setting(engine, DIALOG_UNCAT_KEY, False))
        only_uncat = st.toggle(
            "Pokaz tylko bez kategorii",
            key="dlg_only_uncat",
            on_change=lambda: repo.set_setting(engine, DIALOG_UNCAT_KEY, bool(st.session_state["dlg_only_uncat"])),
            help="Ustawienie jest zapamietywane.",
        )
        shown = tx[tx.category == UNCATEGORIZED] if only_uncat else tx
        if shown.empty:
            st.success("Wszystkie transakcje tej grupy maja kategorie.")
            rows = []
        else:
            if len(shown) > 1:
                st.caption(
                    "Zaznacz transakcje, jesli nowa regula (zakladka Reguly) ma byc utworzona na jej podstawie, "
                    "a nie na podstawie "
                    + ("wszystkich pokazanych transakcji." if only_uncat else "calej grupy.")
                )
            picked = tx_table(shown, key=f"{key}_tx_{int(only_uncat)}", selectable=len(shown) > 1)
            rows = picked.selection.rows if (picked is not None and len(shown) > 1) else []
        source = shown.iloc[[rows[0]]] if rows else (shown if not shown.empty else tx)

    with tab_rules:
        used = tx.loc[tx.manual_category_id.isna() & tx.rule_id.notna()]
        rules_all = repo.list_rules(engine)
        _, by_id, _, _ = category_maps(engine)
        totals = repo.rule_transaction_counts(engine)
        in_group = used.rule_id.astype(int).value_counts()
        rules = rules_all[rules_all.rule_id.isin(in_group.index)].assign(
            Kategoria=lambda r: r.category_id.map(by_id),
            **{
                "W tej grupie": lambda r: r.rule_id.map(in_group).fillna(0).astype(int),
                "Wszystkie": lambda r: r.rule_id.map(totals).fillna(0).astype(int),
            },
        )
        manual = int(tx.manual_category_id.notna().sum())
        uncategorized = int((tx.category == UNCATEGORIZED).sum())
        st.caption(
            f"Reguly, ktore skategoryzowaly transakcje tej grupy. Recznie: {manual}, bez kategorii: {uncategorized}. "
            "Zaznacz regule, aby zobaczyc wszystkie jej transakcje oraz ja edytowac lub usunac."
        )
        ver = st.session_state.get(f"{key}_rv", 0)
        if st.button("+ Nowa regula", type="primary", key=f"{key}_new"):
            st.session_state[f"{key}_mode"] = "new"
            st.session_state[f"{key}_rv"] = ver + 1
            ver += 1
        picked_rule = None
        if not rules.empty:
            sel = st.dataframe(
                rules[["rule_id", "priority", "name", "Kategoria", "W tej grupie", "Wszystkie"]].rename(
                    columns={"rule_id": "ID", "priority": "Priorytet", "name": "Nazwa"}
                ),
                hide_index=True,
                use_container_width=True,
                height=min(250, 38 + 35 * len(rules)),
                on_select="rerun",
                selection_mode="single-row",
                key=f"{key}_rules_{ver}",
            )
            rule_rows = sel.selection.rows if sel else []
            if rule_rows:
                picked_rule = int(rules.iloc[rule_rows[0]].rule_id)
                st.session_state[f"{key}_mode"] = picked_rule
        else:
            st.info("Zadna regula nie kategoryzuje transakcji tej grupy.")

        mode = st.session_state.get(f"{key}_mode")
        if mode == "new":
            st.divider()
            if len(source) == 1 and len(tx) > 1:
                row = source.iloc[0]
                st.markdown(
                    f"**Nowa regula** na podstawie transakcji z {row.booking_date:%d.%m.%Y} "
                    f"({money(row.amount, row.currency)})"
                )
            else:
                basis = "transakcji" if len(source) == 1 else (
                    "transakcji bez kategorii" if len(source) < len(tx) else "calej grupy"
                )
                st.markdown(f"**Nowa regula** na podstawie {basis}")
            render_rule_builder(engine, rule_source(source), f"{key}_n{int(source.iloc[0].transaction_id) if len(source) == 1 else 'g'}")
        elif mode is not None and mode == picked_rule:
            st.divider()
            render_rule_detail(engine, df, mode, rules.set_index("rule_id").loc[mode, "name"])


def render_rule_detail(engine, df: pd.DataFrame, rule_id: int, name: str) -> None:
    """Wszystkie transakcje skategoryzowane regula oraz formularz jej edycji i usuwania."""
    rule_tx = df[(df.rule_id == rule_id) & df.manual_category_id.isna()]
    currency = _mode(rule_tx.currency) or "EUR"
    st.markdown(
        f"**Wszystkie transakcje reguly '{name}'** ({len(rule_tx)}, suma {money(rule_tx.amount.sum(), currency)})"
    )
    tx_table(rule_tx, height=260)
    st.markdown("**Edycja reguly**")
    _rule_edit_body(engine, rule_id, preview_expanded=False)


DIALOG = getattr(st, "dialog", None) or getattr(st, "experimental_dialog", None)
transactions_dialog = (
    DIALOG("Transakcje i regula", width="large")(_transactions_dialog_body) if DIALOG else None
)


def show_transactions_panel(engine, transaction_ids: list[int], title: str, key: str) -> None:
    """Otwiera okno (albo, w starszym Streamlit, pokazuje panel pod tabela)."""
    if DIALOG is None:
        st.subheader(title)
        _transactions_dialog_body(engine, transaction_ids, title, key)
        return
    ids = tuple(sorted(int(t) for t in transaction_ids))
    marker = (key, ids)
    reopen = st.button("Otworz okno zaznaczonego wiersza", key=f"{key}_reopen")
    if reopen or st.session_state.get("dialog_opened_for") != marker:
        st.session_state["dialog_opened_for"] = marker
        # osobne klucze widzetow dla kazdej grupy: zaznaczenia z poprzedniego okna nie przechodza dalej
        dialog_key = f"{key}{zlib.crc32(repr(ids).encode())}"
        st.session_state.pop(f"{dialog_key}_mode", None)  # nowe okno zaczyna bez wybranej reguly
        transactions_dialog(engine, list(ids), title, dialog_key)


GROUPED_SETTINGS_KEY = "grouped.settings"


def _save_grouped_settings(engine) -> None:
    repo.set_setting(
        engine,
        GROUPED_SETTINGS_KEY,
        {
            "fields": st.session_state.get("grp_fields", ["counterparty"]),
            "full_text": bool(st.session_state.get("grp_full")),
            "only_uncategorized": bool(st.session_state.get("grp_uncat")),
            "category_tree": bool(st.session_state.get("grp_tree")),
            "sort_by": st.session_state.get("grp_sort", SORT_INITIAL[0]),
            "sort_desc": bool(st.session_state.get("grp_sort_desc", SORT_INITIAL[1])),
            "sort_v": SORT_SETTINGS_VERSION,
        },
    )


SORT_DEFAULT = "Kwota (najwieksze)"
SORT_BASE_OPTIONS = [SORT_DEFAULT, "Suma", "Liczba", "Pierwsza", "Ostatnia", "Reguly", "Kategorie",
                     "Bez kategorii", "Kategoria", "Grupa kategorii"]
# Domyslnie: Suma rosnaco = najwieksze wydatki na gorze. Wersja ustawien wymusza nowy domyslny
# wybor takze u kogos, kto ma zapisany stary domyslny ("Kwota (najwieksze)").
SORT_INITIAL = ("Suma", False)
SORT_SETTINGS_VERSION = 2
# Pierwsze klikniecie naglowka: kolumny, ktore od razu sortujemy malejaco.
SORT_DESC_FIRST = {"Liczba", "Pierwsza", "Ostatnia", "Reguly", "Kategorie", "Bez kategorii"}


def header_sort(selection, table_id: str) -> None:
    """Sortowanie kliknieciem naglowka, zapamietywane przez aplikacje.

    Tabele maja wlaczone zaznaczanie kolumny: klikniecie naglowka zaznacza kolumne, a aplikacja
    sortuje wedlug niej i zapisuje wybor (ponowne klikniecie tej samej kolumny odwraca kierunek).
    Zwykle sortowanie Streamlit znika po kazdej zmianie danych, np. po przypisaniu transakcji.
    """
    cols = list(selection.selection.get("columns", [])) if selection else []
    col = cols[0] if cols else None
    seen = st.session_state.setdefault("header_sort_seen", {})
    if seen.get(table_id) == col:
        return
    seen[table_id] = col
    if col is None:
        return
    if col == st.session_state.get("grp_sort"):
        desc = not st.session_state.get("grp_sort_desc", False)
    else:
        desc = col in SORT_DESC_FIRST
    st.session_state["grp_sort_pending"] = (col, desc)
    st.rerun()


def sort_groups(groups: pd.DataFrame, by: str, desc: bool) -> pd.DataFrame:
    """Sortowanie grup po stronie aplikacji, wiec przetrwa odswiezenie po zapisaniu reguly."""
    if groups.empty or (by != SORT_DEFAULT and by not in groups.columns):
        return groups
    if by == SORT_DEFAULT:
        key = groups.Suma.abs()
    elif groups[by].dtype == object:
        key = groups[by].fillna("").astype(str).str.casefold()
    else:
        key = groups[by]
    order = key.sort_values(ascending=not desc, kind="stable", na_position="last").index
    return groups.loc[order].reset_index(drop=True)


TREE_OPEN_KEY = "grouped.tree_open"


def _tree_open(engine) -> set[str]:
    if "tree_open" not in st.session_state:
        st.session_state["tree_open"] = set(repo.get_setting(engine, TREE_OPEN_KEY, []) or [])
    return st.session_state["tree_open"]


def _toggle_tree_node(engine, node: str) -> None:
    opened = _tree_open(engine)
    opened.symmetric_difference_update({node})
    repo.set_setting(engine, TREE_OPEN_KEY, sorted(opened))


def tree_header(engine, node: str, label: str, level: int) -> bool:
    """Naglowek galezi drzewa: strzalka + opis z liczbami. Stan rozwiniecia jest trzymany przez
    aplikacje (session_state + baza), wiec nie gubi sie, gdy zmienia sie liczby w naglowku."""
    opened = node in _tree_open(engine)
    cols = st.columns([1] * (level + 1) + [30 - level])
    cols[level].button("▾" if opened else "▸", key=f"tree_btn_{node}", on_click=_toggle_tree_node,
                       args=(engine, node), help="Zwin" if opened else "Rozwin")
    cols[-1].markdown(label)
    return opened


TREE_VIEW_COLUMNS = ["Suma", "Liczba", "Pierwsza", "Ostatnia", "Reguly", "Bez kategorii"]
GROUP_COLUMN_CONFIG = {
    "Pierwsza": st.column_config.DateColumn(format="DD.MM.YYYY"),
    "Ostatnia": st.column_config.DateColumn(format="DD.MM.YYYY"),
    "Reguly": st.column_config.NumberColumn("Reguly", help="Ile roznych regul skategoryzowalo transakcje grupy"),
    "Kategorie": st.column_config.NumberColumn("Kategorie", help="Ile roznych kategorii maja transakcje grupy"),
    "Kategoria": st.column_config.TextColumn("Kategoria", help="Wypelniona, gdy cala grupa ma jedna kategorie"),
}


def build_category_tree(data: pd.DataFrame, fields: list[str], full_text: bool, only_uncat: bool):
    """Grupa kategorii -> kategoria -> grupy transakcji (te same grupowania co w widoku plaskim)."""
    tree: dict[str, list[tuple[str, pd.DataFrame, pd.DataFrame]]] = {}
    for (cat_group, category), part in data.groupby(["category_group", "category"], sort=False):
        groups = group_transactions(part, fields, full_text=full_text)
        if only_uncat:
            groups = groups[groups["Bez kategorii"] > 0]
        if not groups.empty:
            tree.setdefault(cat_group, []).append((category, part, groups))

    def weight(items):
        return -abs(sum(part.amount.sum() for _, part, _ in items))

    ordered = sorted(tree.items(), key=lambda kv: (kv[0] != UNCATEGORIZED, weight(kv[1])))
    return [(cg, sorted(items, key=lambda it: -abs(it[1].amount.sum()))) for cg, items in ordered]


def render_category_tree(engine, data: pd.DataFrame, fields: list[str], currency: str) -> None:
    key_cols = [GROUP_FIELDS[f][2] for f in fields]
    tree = build_category_tree(data, fields, st.session_state["grp_full"], st.session_state["grp_uncat"])
    if not tree:
        st.info("Brak grup do pokazania.")
        return
    st.caption(
        "Rozwin grupe kategorii strzalka ▸, a potem kategorie, aby zobaczyc jej grupy transakcji i reguly. "
        "Kliknij pole na poczatku wiersza, aby otworzyc okno grupy albo reguly."
    )
    candidates = []
    rendered: set[str] = set()
    sort_by = st.session_state.get("grp_sort", SORT_INITIAL[0])
    sort_desc = bool(st.session_state.get("grp_sort_desc", SORT_INITIAL[1]))
    for cat_group, items in tree:
        tx_count = sum(len(part) for _, part, _ in items)
        total = sum(part.amount.sum() for _, part, _ in items)
        group_open = tree_header(
            engine, f"g::{cat_group}",
            f"**{cat_group}** · {len(items)} kat. · {tx_count} transakcji · **{money(total, currency)}**", 0,
        )
        if not group_open:
            continue
        for category, part, groups in items:
            groups = sort_groups(groups, sort_by, sort_desc)
            branch_key = f"tree_open_{cat_group}_{category}"
            if not tree_header(
                engine, f"c::{cat_group}::{category}",
                f"{category} · {len(groups)} grup · {len(part)} transakcji · **{money(part.amount.sum(), currency)}**", 1,
            ):
                continue
            rendered.update({f"{branch_key}#g", f"{branch_key}#r"})
            if category == UNCATEGORIZED:
                # Transakcje bez kategorii nie maja regul, wiec nie ma tu zakladki "Reguly".
                tab_groups, tab_rules = st.container(), None
            else:
                tab_groups, tab_rules = st.tabs(["Grupy transakcji", "Reguly"])
            with tab_groups:
                selection = st.dataframe(
                    styled(groups[key_cols + TREE_VIEW_COLUMNS], ["Suma"], currency),
                    hide_index=True,
                    use_container_width=True,
                    height=min(400, 38 + 35 * len(groups)),
                    on_select="rerun",
                    selection_mode=["single-row", "single-column"],
                    key=table_key(f"tree_tbl_{cat_group}_{category}"),
                    column_config=GROUP_COLUMN_CONFIG,
                )
                header_sort(selection, f"tree_tbl_{cat_group}_{category}")
                rows = selection.selection.rows if selection else []
                if rows:
                    group = groups.iloc[rows[0]]
                    ids = tuple(sorted(int(t) for t in group.transaction_ids))
                    candidates.append((f"{branch_key}#g", ids, "group", (category, group)))
            if tab_rules is None:
                continue
            with tab_rules:
                rules = category_rules(engine, part, category)
                if rules.empty:
                    st.caption("Zadna regula nie kategoryzuje transakcji tej kategorii i zadna jej nie przypisuje.")
                    continue
                st.caption(
                    "Reguly, ktore skategoryzowaly transakcje tej kategorii, oraz reguly przypisujace te "
                    "kategorie. Kliknij pole na poczatku wiersza, aby edytowac lub usunac regule."
                )
                rule_sel = st.dataframe(
                    rules,
                    hide_index=True,
                    use_container_width=True,
                    height=min(400, 38 + 35 * len(rules)),
                    on_select="rerun",
                    selection_mode="single-row",
                    key=table_key(f"tree_rules_{cat_group}_{category}"),
                    column_config={
                        "Aktywna": st.column_config.CheckboxColumn("Aktywna"),
                        "W tej kategorii": st.column_config.NumberColumn(
                            "W tej kategorii", help="Transakcje tej kategorii skategoryzowane ta regula (w wybranym okresie)"
                        ),
                        "Wszystkie": st.column_config.NumberColumn(
                            "Wszystkie", help="Wszystkie transakcje skategoryzowane ta regula"
                        ),
                    },
                )
                rule_rows = rule_sel.selection.rows if rule_sel else []
                if rule_rows:
                    rid = int(rules.iloc[rule_rows[0]].ID)
                    candidates.append((f"{branch_key}#r", ("rule", rid), "rule", rid))
    # Kazda tabela pamieta swoje zaznaczenie, wiec moze byc kilka zaznaczonych wierszy naraz.
    # Aktywne jest to zaznaczenie, ktore zmienilo sie od poprzedniego przebiegu strony.
    # Zaznaczenia tabel zwinietych galezi sa zachowywane, zeby po ich ponownym rozwinieciu
    # stare zaznaczenie nie zostalo potraktowane jak nowe klikniecie.
    state, active = resolve_active_selection(
        st.session_state.get("tree_selections", {}),
        rendered,
        {c[0]: c[1] for c in candidates},
        st.session_state.get("tree_active"),
    )
    st.session_state["tree_selections"] = state
    st.session_state["tree_active"] = active
    chosen = next((c for c in candidates if c[0] == active), None)
    if chosen is None:
        st.session_state.pop("dialog_opened_for", None)
        st.session_state.pop("tree_active", None)
        return
    _, _, kind, payload = chosen
    if kind == "rule":
        open_rule_panel(engine, payload)
        return
    category, group = payload
    title = f"{category} › " + " · ".join(str(group[c]) for c in key_cols)
    show_transactions_panel(engine, [int(t) for t in group.transaction_ids], title, "grp")


def category_rules(engine, part: pd.DataFrame, category: str) -> pd.DataFrame:
    """Reguly uzyte w transakcjach kategorii oraz reguly, ktore te kategorie przypisuja."""
    _, by_id, by_name, _ = category_maps(engine)
    used = part.loc[part.manual_category_id.isna() & part.rule_id.notna(), "rule_id"].astype(int).value_counts()
    rules = repo.list_rules(engine)
    target = by_name.get(category)
    rules = rules[rules.rule_id.isin(used.index) | (rules.category_id == target)]
    if rules.empty:
        return pd.DataFrame()
    totals = repo.rule_transaction_counts(engine)
    conditions = rules.apply(
        lambda r: "; ".join(
            f"{label}: {r[col]}"
            for col, label in (
                ("counterparty_keywords", "kontrahent"),
                ("counterparty_ibans", "IBAN"),
                ("purpose_keywords", "opis"),
                ("any_text_keywords", "kontrahent/opis"),
                ("booking_text_keywords", "typ"),
            )
            if isinstance(r[col], str) and r[col].strip()
        ),
        axis=1,
    )
    return pd.DataFrame(
        {
            "ID": rules.rule_id.astype(int),
            "Priorytet": rules.priority,
            "Nazwa": rules.name,
            "Aktywna": rules.is_active.astype(bool),
            "Kategoria reguly": rules.category_id.map(by_id),
            "W tej kategorii": rules.rule_id.map(used).fillna(0).astype(int),
            "Wszystkie": rules.rule_id.map(totals).fillna(0).astype(int),
            "Warunki": conditions,
        }
    ).sort_values(["Priorytet", "ID"])


def open_rule_panel(engine, rule_id: int) -> None:
    """Okno edycji reguly (albo panel pod drzewem w starszym Streamlit)."""
    if DIALOG is None:
        st.subheader("Edycja reguly")
        _rule_edit_body(engine, rule_id)
        return
    marker = ("rule", rule_id)
    if st.button("Otworz okno zaznaczonej reguly", key="tree_rule_reopen"):
        st.session_state["dialog_opened_for"] = marker
        rule_edit_dialog(engine, rule_id)
        return
    open_dialog_once(marker, rule_edit_dialog, engine, rule_id)


def page_grouped():
    engine = engine_or_stop()
    st.title("Transakcje zgrupowane")
    show_flash()
    df = repo.transactions_frame(engine)
    if df.empty:
        st.info("Brak transakcji. Zaimportuj wyciag w zakladce **Import wyciagow**.")
        return
    render_add_category_form(engine, "grouped")

    saved = repo.get_setting(engine, GROUPED_SETTINGS_KEY, {}) or {}
    st.session_state.setdefault("grp_fields", [f for f in saved.get("fields", ["counterparty"]) if f in GROUP_FIELDS])
    st.session_state.setdefault("grp_full", bool(saved.get("full_text", False)))
    st.session_state.setdefault("grp_uncat", bool(saved.get("only_uncategorized", True)))
    st.session_state.setdefault("grp_tree", bool(saved.get("category_tree", False)))
    current_sort = saved.get("sort_v") == SORT_SETTINGS_VERSION
    st.session_state.setdefault("grp_sort", saved.get("sort_by") if current_sort else SORT_INITIAL[0])
    st.session_state.setdefault("grp_sort_desc", bool(saved.get("sort_desc")) if current_sort else SORT_INITIAL[1])
    if pending := st.session_state.pop("grp_sort_pending", None):
        st.session_state["grp_sort"], st.session_state["grp_sort_desc"] = pending
        _save_grouped_settings(engine)

    c1, c2, c3 = st.columns([3, 2, 2])
    fields = c1.multiselect(
        "Grupuj po",
        list(GROUP_FIELDS),
        format_func=lambda f: GROUP_FIELDS[f][0],
        key="grp_fields",
        on_change=_save_grouped_settings,
        args=(engine,),
        help="Mozesz wybrac kilka pol naraz. Wybor jest zapamietywany.",
    )
    with c2:
        period = date_filter("grp_period", df, default_days=None)
    with c3:
        search = st.text_input("Szukaj", placeholder="kontrahent, opis, IBAN")
    t1, t2, t3 = st.columns(3)
    t3.toggle(
        "Drzewo kategorii", key="grp_tree",
        on_change=_save_grouped_settings, args=(engine,),
        help="Dodatkowo grupuje po grupie kategorii i kategorii, z rozwijanymi galeziami. "
        "Grupowanie wybrane powyzej dziala dalej wewnatrz kazdej kategorii.",
    )
    t1.toggle(
        "Tylko grupy z nieskategoryzowanymi transakcjami", key="grp_uncat",
        on_change=_save_grouped_settings, args=(engine,),
    )
    t2.toggle(
        "Pelny tekst (bez usuwania numerow i dat)", key="grp_full",
        on_change=_save_grouped_settings, args=(engine,),
        help="Domyslnie z nazwy kontrahenta i opisu usuwane sa slowa z cyframi (numery terminali, daty), "
        "a z nazwy kontrahenta takze czesc po '/'. Dzieki temu np. wszystkie zakupy w REWE tworza jedna grupe.",
    )
    if not fields:
        st.warning("Wybierz co najmniej jedno pole grupowania.")
        return
    sort_options = SORT_BASE_OPTIONS + [GROUP_FIELDS[f][2] for f in fields]
    if st.session_state["grp_sort"] not in sort_options:
        st.session_state["grp_sort"] = SORT_INITIAL[0]
    s1, s2, _ = st.columns([2, 1, 3])
    s1.selectbox(
        "Sortuj grupy wg", sort_options, key="grp_sort", on_change=_save_grouped_settings, args=(engine,),
        help="Sortowanie jest zapamietywane i zostaje po odswiezeniu (np. po zapisaniu reguly). "
        "'Kwota (najwieksze)' = wedlug wartosci bezwzglednej sumy.",
    )
    s2.write("")
    s2.toggle("Malejaco", key="grp_sort_desc", on_change=_save_grouped_settings, args=(engine,))
    st.caption(
        "Kliknij naglowek kolumny w tabeli grup, aby posortowac (ponowne klikniecie odwraca kierunek). "
        "Sortowanie jest zapamietywane. Suma bez 'Malejaco' = najwieksze wydatki na gorze."
    )

    data = apply_period(df, period)
    if search:
        hay = (
            data.counterparty_name.fillna("") + " " + data.purpose.fillna("") + " " + data.counterparty_iban.fillna("")
        ).str.lower()
        data = data[hay.str.contains(search.lower(), regex=False)]
    currency = _mode(data.currency) or "EUR"
    if st.session_state["grp_tree"]:
        render_category_tree(engine, data, fields, currency)
        return
    groups = group_transactions(data, fields, full_text=st.session_state["grp_full"])
    groups = sort_groups(groups, st.session_state["grp_sort"], st.session_state["grp_sort_desc"])
    if st.session_state["grp_uncat"]:
        groups = groups[groups["Bez kategorii"] > 0]
    uncategorized_total = int((data.category == UNCATEGORIZED).sum())
    st.caption(
        f"{len(groups)} grup · {int(groups.Liczba.sum())} transakcji · "
        f"bez kategorii w calym okresie: {uncategorized_total}. "
        "Kliknij pole na poczatku wiersza, aby zobaczyc transakcje grupy i utworzyc lub edytowac regule."
    )
    key_cols = [GROUP_FIELDS[f][2] for f in fields]
    view_cols = key_cols + [
        "Suma", "Liczba", "Pierwsza", "Ostatnia", "Reguly", "Kategorie", "Bez kategorii", "Kategoria", "Grupa kategorii",
    ]
    selection = st.dataframe(
        styled(groups[view_cols], ["Suma"], currency),
        hide_index=True,
        use_container_width=True,
        height=520,
        on_select="rerun",
        selection_mode=["single-row", "single-column"],
        key=table_key("grp_table"),
        column_config=GROUP_COLUMN_CONFIG,
    )
    header_sort(selection, "grp_table")
    rows = selection.selection.rows if selection else []
    if not rows:
        st.session_state.pop("dialog_opened_for", None)
        return
    group = groups.iloc[rows[0]]
    title = " · ".join(str(group[c]) for c in key_cols)
    show_transactions_panel(engine, [int(t) for t in group.transaction_ids], title, "grp")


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


def _popover(label: str, key: str):
    """Wyskakujacy panel (st.popover); w starszym Streamlit zwykly rozwijany panel."""
    if hasattr(st, "popover"):
        try:
            return st.popover(label, use_container_width=True, key=key)
        except TypeError:  # wersja bez parametru key
            return st.popover(label, use_container_width=True)
    return st.expander(label)


def _pick_category(state_key: str, name: str) -> None:
    st.session_state[state_key] = name


def _add_category(engine, key: str, state_key: str) -> None:
    """Callback: dodaje kategorie przed przebiegiem strony, wiec okno dialogowe sie nie zamyka."""
    name = (st.session_state.get(f"{key}_ncn") or "").strip()
    cats = repo.list_categories(engine)
    group = resolve_group(st.session_state.get(f"{key}_ncg_q"), sorted(cats.category_group.unique()))
    kind = st.session_state.get(f"{key}_nck")
    try:
        repo.add_category(engine, name=name, category_group=(group or "").strip() or name, kind=kind)
    except ValueError as exc:
        st.session_state[f"{key}_ncmsg"] = ("error", str(exc))
        return
    st.session_state[state_key] = name
    st.session_state[f"{key}_ncmsg"] = ("ok", f"Dodano i wybrano kategorie '{name}' (grupa: {group or name}).")
    st.session_state[f"{key}_ncn"] = ""
    st.session_state[f"{key}_ncg_q"] = ""


def category_picker(engine, key: str, current: str | None = None, default_kind: str = "wydatek") -> str | None:
    """Wybor kategorii w osobnym okienku z wyszukiwaniem i dodawaniem nowej kategorii.

    Streamlit nie pozwala otworzyc okna dialogowego z innego okna, dlatego lista kategorii
    otwiera sie jako wyskakujacy panel (popover) nad formularzem.
    Zwraca nazwe wybranej kategorii (albo None, gdy zadna nie jest wybrana).
    """
    cats, _, _, active_names = category_maps(engine)
    state_key = f"{key}_picked"
    if state_key not in st.session_state:
        st.session_state[state_key] = current or (active_names[0] if active_names else None)
    chosen = st.session_state[state_key]
    if chosen is not None and chosen not in set(cats.name):
        chosen = st.session_state[state_key] = active_names[0] if active_names else None

    info = cats.set_index("name")
    if chosen is not None:
        st.markdown(
            f"Kategoria: **{chosen}** "
            f"<span style='opacity:0.6'>({info.at[chosen, 'category_group']}, {info.at[chosen, 'kind']})</span>",
            unsafe_allow_html=True,
        )
    else:
        st.markdown("Kategoria: **nie wybrano**")

    with _popover("Zmien kategorie...", key=f"{key}_pop"):
        search = st.text_input(
            "Szukaj kategorii", key=f"{key}_search", placeholder="np. zakupy, czynsz, dzieci",
            help="Szuka w nazwie kategorii i w nazwie grupy",
        )
        listed = cats[cats.is_active.astype(bool) | (cats.name == chosen)]
        if search.strip():
            needle = normalize_text(search)
            hay = (listed.name + " " + listed.category_group).map(normalize_text)
            listed = listed[hay.str.contains(needle, regex=False)]
        if listed.empty:
            st.caption("Brak pasujacych kategorii. Mozesz dodac nowa ponizej.")
        for group, items in listed.sort_values(["category_group", "name"]).groupby("category_group", sort=False):
            st.caption(group)
            for name in items.name:
                st.button(
                    ("✓ " if name == chosen else "") + name,
                    key=f"{key}_opt_{name}",
                    use_container_width=True,
                    type="primary" if name == chosen else "secondary",
                    on_click=_pick_category,
                    args=(state_key, name),
                )

        st.divider()
        st.markdown("**Dodaj kategorie**")
        groups_list = sorted(cats.category_group.unique())
        st.text_input("Nazwa nowej kategorii", key=f"{key}_ncn")
        kinds = list(repo.CATEGORY_KINDS)
        st.selectbox("Rodzaj", kinds, index=kinds.index(default_kind) if default_kind in kinds else 0,
                     key=f"{key}_nck")
        group_select(groups_list, key=f"{key}_ncg")
        st.button("Dodaj i wybierz", key=f"{key}_ncadd", on_click=_add_category,
                  args=(engine, key, state_key))
        msg = st.session_state.pop(f"{key}_ncmsg", None)
        if msg:
            (st.error if msg[0] == "error" else st.success)(msg[1])
    return st.session_state[state_key]


def render_rule_builder(engine, src: dict, key: str) -> None:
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

    is_expense = src["total"] < 0
    sources = {
        "counterparty": suggested_keyword(src["counterparty_name"]),
        "iban": src["counterparty_iban"],
        "booking_text": src["booking_text"] or "",
        "purpose": suggested_keyword(src["purpose"], max_words=4),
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
            if (src["booking_text"] or "").startswith("KARTENZAHLUNG"):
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
            rule["amount_min"] = read_amount(
                a1.text_input("Kwota od (bez znaku)", value=format_number(src["amount_min"]), key=f"amin_{key}")
            )
            rule["amount_max"] = read_amount(
                a2.text_input("Kwota do (bez znaku)", value=format_number(src["amount_max"]), key=f"amax_{key}")
            )
        if not any(rule.get(f) for f in ("counterparty_keywords", "counterparty_ibans", "booking_text_keywords", "purpose_keywords")):
            st.warning("Zaznacz i wypelnij co najmniej jedno z pol: kontrahent, IBAN, typ operacji albo opis.")

        st.markdown("**Kategoria i regula**")
        category = category_picker(engine, f"cat_{key}", default_kind="wydatek" if is_expense else "przychod")
        r1, r2 = st.columns([3, 1])
        rule["name"] = r1.text_input(
            "Nazwa reguly",
            value=sources["counterparty"] or sources["purpose"] or sources["booking_text"],
            key=f"name_{key}",
        )
        rule["priority"] = int(r2.number_input("Priorytet", value=100, step=10, key=f"prio_{key}",
                                               help="Nizszy = wazniejszy"))

    rule["category_id"] = category_maps(engine)[2].get(category, 0)
    matches = repo.preview_rule_matches(engine, rule)
    already = matches[matches.category != UNCATEGORIZED]
    st.write(
        f"Regula pasuje do **{len(matches)}** transakcji"
        + (f", w tym {len(already)} majacych juz inna kategorie (wygrywa regula o nizszym priorytecie)." if len(already) else ".")
    )
    st.dataframe(
        styled(matches[["booking_date", "amount", "counterparty_name", "purpose", "category", "rule_name"]].head(500),
               ["amount"], src.get("currency", "EUR")),
        hide_index=True,
        use_container_width=True,
        height=260,
        column_config={
            "booking_date": st.column_config.DateColumn("Data", format="DD.MM.YYYY"),
            "amount": st.column_config.NumberColumn("Kwota"),
            "counterparty_name": "Kontrahent",
            "purpose": "Opis",
            "category": "Obecna kategoria",
            "rule_name": "Obecna regula",
        },
    )
    if st.button("Zapisz regule i przelicz kategorie", type="primary", disabled=matches.empty, key=f"save_{key}"):
        try:
            repo.add_rule(engine, **rule)
        except ValueError as exc:
            st.error(str(exc))
            return
        stats = repo.recategorize(engine)
        finish_dialog(
            f"Zapisano regule '{rule['name']}'"
            + f". Bez kategorii zostalo {stats.uncategorized} transakcji."
        )


RULE_VIEW_COLUMNS = [
    "rule_id", "priority", "is_active", "name", "category", "transactions", "counterparty_ibans",
    "counterparty_keywords", "purpose_keywords", "any_text_keywords", "booking_text_keywords", "amount_sign",
    "amount_min", "amount_max", "notes",
]
RULE_COLUMN_CONFIG = {
    "rule_id": st.column_config.NumberColumn("ID"),
    "priority": st.column_config.NumberColumn("Priorytet"),
    "is_active": st.column_config.CheckboxColumn("Aktywna"),
    "name": st.column_config.TextColumn("Nazwa"),
    "category": st.column_config.TextColumn("Kategoria"),
    "transactions": st.column_config.NumberColumn("Transakcje", help="Ile transakcji kategoryzuje teraz ta regula"),
    "counterparty_ibans": st.column_config.TextColumn("IBAN kontrahenta"),
    "counterparty_keywords": st.column_config.TextColumn("Slowa: kontrahent"),
    "purpose_keywords": st.column_config.TextColumn("Slowa: opis"),
    "any_text_keywords": st.column_config.TextColumn("Slowa: kontrahent lub opis"),
    "booking_text_keywords": st.column_config.TextColumn("Typ operacji"),
    "amount_sign": st.column_config.TextColumn("Znak"),
    "amount_min": st.column_config.NumberColumn("Kwota od"),
    "amount_max": st.column_config.NumberColumn("Kwota do"),
    "notes": st.column_config.TextColumn("Notatki"),
}


def _text(value) -> str:
    if value is None or (isinstance(value, float) and value != value):
        return ""
    return str(value)


def _close_rules_dialog(message: str) -> None:
    finish_dialog(message)


def _rule_edit_body(engine, rule_id: int | None, preview_expanded: bool = True) -> None:
    """Formularz edycji (rule_id) albo dodania (None) reguly."""
    cats, by_id, by_name, active_names = category_maps(engine)
    rules = repo.list_rules(engine).set_index("rule_id")
    current = rules.loc[rule_id].to_dict() if rule_id is not None and rule_id in rules.index else {}
    if rule_id is not None and not current:
        st.error("Ta regula juz nie istnieje.")
        return
    k = f"re_{rule_id or 'new'}"

    n1, n2, n3 = st.columns([3, 1, 1])
    name = n1.text_input("Nazwa reguly", value=_text(current.get("name")), key=f"{k}_name")
    priority = n2.number_input("Priorytet", value=int(current.get("priority") or 100), step=10, key=f"{k}_prio",
                               help="Nizszy = wazniejszy")
    n3.write("")
    is_active = n3.checkbox("Aktywna", value=bool(current.get("is_active", True)), key=f"{k}_active")

    category = category_picker(engine, f"{k}_cat", current=by_id.get(current.get("category_id")))

    st.markdown("**Warunki** (kilka wartosci oddziel srednikiem; puste pole = brak warunku)")
    w1, w2 = st.columns(2)
    fields = {
        "counterparty_keywords": w1.text_input("Slowa w nazwie kontrahenta", _text(current.get("counterparty_keywords")), key=f"{k}_ck"),
        "counterparty_ibans": w2.text_input("IBAN kontrahenta", _text(current.get("counterparty_ibans")), key=f"{k}_ib"),
        "purpose_keywords": w1.text_input("Slowa w opisie", _text(current.get("purpose_keywords")), key=f"{k}_pk"),
        "any_text_keywords": w2.text_input("Slowa w nazwie lub opisie", _text(current.get("any_text_keywords")), key=f"{k}_ak"),
        "booking_text_keywords": w1.text_input("Typ operacji", _text(current.get("booking_text_keywords")), key=f"{k}_bt"),
    }
    sign_options = ["dowolny", "-", "+"]
    sign = w2.selectbox("Znak kwoty", sign_options, index=sign_options.index(_text(current.get("amount_sign")) or "dowolny"),
                        key=f"{k}_sign")
    a1, a2 = st.columns(2)
    amin = a1.text_input("Kwota od (bez znaku)", format_number(current.get("amount_min")), key=f"{k}_amin")
    amax = a2.text_input("Kwota do (bez znaku)", format_number(current.get("amount_max")), key=f"{k}_amax")
    notes = st.text_input("Notatki", _text(current.get("notes")), key=f"{k}_notes")

    rule = {
        "rule_id": rule_id,
        "name": name,
        "category_id": category_maps(engine)[2].get(category, 0),
        "priority": int(priority),
        "is_active": is_active,
        **fields,
        "amount_sign": None if sign == "dowolny" else sign,
        "amount_min": read_amount(amin),
        "amount_max": read_amount(amax),
        "notes": notes,
    }

    matches = repo.preview_rule_matches(engine, rule)
    other = matches[matches.rule_id.fillna(-1).astype(int) != (rule_id or -2)]
    st.write(
        f"Regula pasuje do **{len(matches)}** transakcji"
        + (f"; {len(other)} z nich ma teraz kategorie z innej reguly albo brak kategorii." if len(other) else ".")
    )
    if not matches.empty:
        preview = st.container() if preview_expanded else st.expander("Podglad: transakcje pasujace do warunkow")
        preview.dataframe(
            styled(matches[["booking_date", "amount", "counterparty_name", "purpose", "category", "rule_name"]].head(500),
                   ["amount"], _mode(matches.currency) or "EUR"),
            hide_index=True,
            use_container_width=True,
            height=300,
            column_config={
                "booking_date": st.column_config.DateColumn("Data", format="DD.MM.YYYY"),
                "amount": st.column_config.NumberColumn("Kwota"),
                "counterparty_name": "Kontrahent",
                "purpose": "Opis",
                "category": "Obecna kategoria",
                "rule_name": "Obecna regula",
            },
        )

    b1, b2, b3 = st.columns([2, 2, 1])
    if b1.button("Zapisz i przelicz kategorie", type="primary", key=f"{k}_save"):
        try:
            repo.save_rules(engine, pd.DataFrame([rule]))
        except ValueError as exc:
            st.error(str(exc))
            return
        stats = repo.recategorize(engine)
        _close_rules_dialog(
            f"Zapisano regule '{name}'"
            + f". Zmieniono kategorie {stats.changed} transakcji; bez kategorii: {stats.uncategorized}."
        )
    if rule_id is not None:
        confirm = b3.checkbox("Potwierdzam usuniecie", key=f"{k}_confirm")
        if b2.button("Usun regule", key=f"{k}_delete", disabled=not confirm,
                     help="Zaznacz 'Potwierdzam usuniecie', aby odblokowac"):
            repo.delete_rules(engine, [rule_id])
            stats = repo.recategorize(engine)
            _close_rules_dialog(f"Usunieto regule '{name}'. Bez kategorii: {stats.uncategorized} transakcji.")


rule_edit_dialog = DIALOG("Regula", width="large")(_rule_edit_body) if DIALOG else None


def page_rules():
    engine = engine_or_stop()
    st.title("Reguly i kategorie")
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
        show_flash()
        rules = repo.list_rules(engine)
        rules["category"] = rules.category_id.map(by_id)
        counts = repo.rule_transaction_counts(engine)
        rules["transactions"] = rules.rule_id.map(counts).fillna(0).astype(int)

        c1, c2 = st.columns([1, 3])
        new_clicked = c1.button("+ Nowa regula", type="primary")
        search = c2.text_input("Szukaj reguly", placeholder="nazwa, kategoria, slowo kluczowe, IBAN",
                               label_visibility="collapsed")
        shown = rules
        if search:
            hay = shown.drop(columns=["rule_id", "category_id"]).astype(str).agg(" ".join, axis=1).str.lower()
            shown = shown[hay.str.contains(search.lower(), regex=False)]
        st.caption("Kliknij pole na poczatku wiersza, aby edytowac albo usunac regule w okienku.")

        selection = st.dataframe(
            styled(shown[RULE_VIEW_COLUMNS].fillna({c: "" for c in repo.RULE_TEXT_COLUMNS}),
                   ["amount_min", "amount_max"], None),
            hide_index=True,
            use_container_width=True,
            height=560,
            on_select="rerun",
            selection_mode="single-row",
            key=table_key("rules_table"),
            column_config=RULE_COLUMN_CONFIG,
        )
        rows = selection.selection.rows if selection else []

        if DIALOG is None:  # starsza wersja Streamlit bez okien dialogowych
            if new_clicked:
                st.session_state["rule_inline"] = None
            elif rows:
                st.session_state["rule_inline"] = int(shown.iloc[rows[0]].rule_id)
            if "rule_inline" in st.session_state:
                rule_id = st.session_state["rule_inline"]
                st.subheader("Nowa regula" if rule_id is None else "Edycja reguly")
                _rule_edit_body(engine, rule_id)
        elif new_clicked:
            st.session_state["dialog_opened_for"] = ("rule", "new")
            rule_edit_dialog(engine, None)
        elif rows:
            rule_id = int(shown.iloc[rows[0]].rule_id)
            if st.button("Otworz okno edycji zaznaczonej reguly"):
                st.session_state["dialog_opened_for"] = ("rule", rule_id)
                rule_edit_dialog(engine, rule_id)
            else:
                open_dialog_once(("rule", rule_id), rule_edit_dialog, engine, rule_id)
        else:
            st.session_state.pop("dialog_opened_for", None)

    with tab_cats:
        st.write(
            "Rodzaj **transfer** oznacza przeplywy, ktore nie sa wydatkiem ani dochodem (np. przelewy "
            "miedzy wlasnymi kontami). Domyslnie nie sa liczone w analizie. Kategorii uzywanych "
            "w transakcjach nie usuwa sie - wystarczy je wylaczyc."
        )
        cat_search = st.text_input(
            "Szukaj kategorii", key="cats_search", placeholder="Szukaj we wszystkich kolumnach: nazwa, grupa, rodzaj, ID...",
            label_visibility="collapsed",
        )
        shown_cats = cats
        if cat_search.strip():
            needle = normalize_text(cat_search)
            haystack = cats.astype(str).agg(" ".join, axis=1).map(normalize_text)
            shown_cats = cats[haystack.str.contains(needle, regex=False)]
            st.caption(f"Pasuje {len(shown_cats)} z {len(cats)} kategorii.")
        st.caption("Kliknij naglowek kolumny, aby posortowac. Nowa kategorie dodasz formularzem "
                   "\"Dodaj kategorie\" powyzej.")
        edited_cats = st.data_editor(
            shown_cats,
            num_rows="fixed",  # przy "dynamic" Streamlit wylacza sortowanie kolumn
            hide_index=True,
            use_container_width=True,
            key=f"cats_editor_{zlib.crc32(cat_search.strip().encode())}",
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
    st.Page(page_grouped, title="Transakcje zgrupowane", icon="🗂️"),
    st.Page(page_rules, title="Reguly i kategorie", icon="🏷️"),
    st.Page(page_settings, title="Ustawienia", icon="⚙️"),
]
st.navigation(pages).run()
