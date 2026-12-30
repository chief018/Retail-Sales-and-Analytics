"""Local retail sales dashboard. Run with: python app.py"""

from __future__ import annotations

import math
import html
import random
import sqlite3
import threading
import webbrowser
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse


ROOT = Path(__file__).resolve().parent
DATABASE_PATH = ROOT / "retail_forecast.sqlite3"
HOST = "127.0.0.1"
PORT = 8000
DATASET_VERSION = "synthetic-inr-2013-2025-v1"
DEPARTMENT_NAMES = {
    1: "Clothing", 2: "Sports & Outdoors", 3: "Home & Kitchen",
    4: "Electronics", 5: "Grocery", 6: "Health & Beauty",
    7: "Toys & Games", 8: "Seasonal & Garden",
}
STORE_NAMES = {
    1: "Mumbai Central", 2: "Delhi Connaught Place", 3: "Bengaluru Indiranagar",
    4: "Chennai T. Nagar", 5: "Hyderabad Banjara Hills", 6: "Kolkata Salt Lake",
    7: "Pune Camp", 8: "Ahmedabad CG Road", 9: "Jaipur MI Road",
    10: "Kochi Marine Drive", 11: "Lucknow Hazratganj", 12: "Chandigarh Sector 17",
}

ALLOWED_FIELDS = {
    "day", "month", "year", "store", "dept", "type", "weekly_sales", "size",
    "is_holiday", "temperature", "fuel_price", "markdown1", "markdown2",
    "markdown3", "markdown4", "markdown5", "cpi", "unemployment",
}


def connect_db() -> sqlite3.Connection:
    connection = sqlite3.connect(DATABASE_PATH, timeout=30)
    connection.row_factory = sqlite3.Row
    return connection


def generate_synthetic_sales(connection: sqlite3.Connection) -> int:
    """Seed a compact, repeatable synthetic INR dataset for 2013–2025."""
    generator = random.Random(20251123)
    insert_sql = "insert into sales values (" + ",".join("?" for _ in range(18)) + ")"
    rows = []
    for year in range(2013, 2026):
        current = date(year, 1, 1)
        while current.weekday() != 4:
            current += timedelta(days=1)
        week_number = 0
        while current.year == year:
            week_number += 1
            holiday = int((current.month == 11 and current.day >= 20) or
                          (current.month == 12 and current.day >= 20))
            seasonal_factor = 1 + 0.14 * math.sin(2 * math.pi * (week_number - 10) / 52)
            for store in range(1, 13):
                store_type = (store - 1) % 3 + 1
                size = 28000 + store * 2700
                store_factor = 0.84 + store * 0.027
                for department in range(1, 9):
                    department_factor = 0.76 + department * 0.075
                    holiday_factor = 1.13 if holiday else 1.0
                    year_factor = 1 + (year - 2013) * 0.008
                    weekly_sales = round(
                        (4200 + department * 850) * store_factor * department_factor
                        * seasonal_factor * holiday_factor * year_factor
                        * generator.uniform(0.91, 1.09), 2
                    )
                    temperature = round(42 + 24 * math.sin(2 * math.pi * (week_number - 12) / 52)
                                        + store * 0.35 + generator.uniform(-3, 3), 2)
                    fuel_price = round(1.7 + (year - 2013) * 0.035 + generator.uniform(-0.08, 0.08), 2)
                    cpi = round(135 + (year - 2013) * 2.1 + generator.uniform(-1.5, 1.5), 3)
                    unemployment = round(max(3.2, 7.1 - (year - 2013) * 0.17
                                              + generator.uniform(-0.25, 0.25)), 3)
                    rows.append((current.day, current.month, year, store, department,
                                 store_type, weekly_sales, size, holiday, temperature, fuel_price,
                                 None, None, None, None, None, cpi, unemployment))
            current += timedelta(days=7)
    connection.executemany(insert_sql, rows)
    return len(rows)


def ensure_database() -> int:
    connection = connect_db()
    connection.execute("""create table if not exists sales(
        day integer, month integer, year integer, store integer, dept integer,
        type integer, weekly_sales real, size integer, is_holiday integer,
        temperature real, fuel_price real, markdown1 real, markdown2 real,
        markdown3 real, markdown4 real, markdown5 real, cpi real,
        unemployment real
    )""")
    connection.execute("create table if not exists app_metadata (key text primary key, value text)")
    version = connection.execute("select value from app_metadata where key = 'dataset_version'").fetchone()
    try:
        if not version or version[0] != DATASET_VERSION:
            connection.execute("delete from sales")
            generate_synthetic_sales(connection)
            connection.execute(
                "insert or replace into app_metadata(key,value) values('dataset_version',?)",
                (DATASET_VERSION,),
            )
        connection.execute(
            "create index if not exists idx_sales_date_store_dept "
            "on sales(year, month, day, store, dept)"
        )
        connection.commit()
    except Exception:
        connection.rollback()
        connection.close()
        raise
    count = connection.execute("select count(*) from sales").fetchone()[0]
    connection.close()
    return count


def query_all(sql: str, values=()) -> list[sqlite3.Row]:
    connection = connect_db()
    try:
        return connection.execute(sql, values).fetchall()
    finally:
        connection.close()


def query_one(sql: str, values=()):
    connection = connect_db()
    try:
        return connection.execute(sql, values).fetchone()
    finally:
        connection.close()


def options_for(field: str, where: str = "", values=()) -> list[int]:
    if field not in ALLOWED_FIELDS:
        raise ValueError("Unknown filter field")
    sql = f"select distinct {field} from sales"
    if where:
        sql += f" where {where}"
    sql += f" order by {field}"
    return [row[0] for row in query_all(sql, values) if row[0] is not None]


def selected_int(params: dict, name: str, options: list[int], fallback=None):
    raw = params.get(name, [""])[0]
    try:
        value = int(raw)
    except (TypeError, ValueError):
        value = fallback
    if value not in options:
        value = options[0] if options else None
    return value


def esc(value) -> str:
    return html.escape(str(value), quote=True)


def department_name(value) -> str:
    try:
        department = int(value)
    except (TypeError, ValueError):
        return str(value)
    return DEPARTMENT_NAMES.get(department, f"Department {department}")


def store_name(value) -> str:
    try:
        store = int(value)
    except (TypeError, ValueError):
        return str(value)
    name = STORE_NAMES.get(store)
    return f"{name} · Store {store}" if name else f"Store {store}"


def money(value) -> str:
    amount = int(round(float(value or 0)))
    sign = "-" if amount < 0 else ""
    digits = str(abs(amount))
    if len(digits) > 3:
        prefix, last_three = digits[:-3], digits[-3:]
        groups = []
        while prefix:
            groups.insert(0, prefix[-2:])
            prefix = prefix[:-2]
        digits = ",".join(groups + [last_three])
    return f"₹{sign}{digits}"


def select_control(label: str, name: str, choices: list, selected=None) -> str:
    safe_label = esc(label)
    pieces = [f'<label class="filter"><span>{safe_label}</span>',
              f'<select name="{esc(name)}" onchange="this.form.requestSubmit()">']
    for value in choices:
        is_selected = " selected" if value == selected else ""
        if name == "store" and isinstance(value, int):
            display_value = store_name(value)
        elif name == "dept" and isinstance(value, int):
            display_value = department_name(value)
        else:
            display_value = value
        pieces.append(f'<option value="{esc(value)}"{is_selected}>{esc(display_value)}</option>')
    pieces.extend(["</select>", "</label>"])
    return "".join(pieces)


def filter_bar(page: str, params: dict, include_store=True, include_department=True) -> str:
    year, month, day = date_filter(params)
    years = options_for("year")
    months = options_for("month", "year = ?", (year,))
    days = options_for("day", "year = ? and month = ?", (year, month))
    stores = options_for("store", "year = ? and month = ? and day = ?", (year, month, day))
    departments = options_for("dept", "year = ? and month = ? and day = ?", (year, month, day))
    store_raw = params.get("store", ["All stores"])[0]
    dept_raw = params.get("dept", ["All departments"])[0]
    store_selected = int(store_raw) if store_raw.isdigit() and int(store_raw) in stores else "All stores"
    dept_selected = int(dept_raw) if dept_raw.isdigit() and int(dept_raw) in departments else "All departments"
    parts = [f'<form class="filters" method="get"><input type="hidden" name="page" value="{esc(page)}">',
             '<fieldset><legend>Period</legend>' + select_control("Year", "year", years, year),
             select_control("Month", "month", months, month),
             select_control("Week", "day", days, day) + '</fieldset>']
    if include_store or include_department:
        parts.append('<fieldset><legend>Scope</legend>')
    if include_store:
        parts.append(select_control("Store", "store", ["All stores", *stores], store_selected))
    if include_department:
        parts.append(select_control("Department", "dept", ["All departments", *departments], dept_selected))
    if include_store or include_department:
        parts.append('</fieldset>')
    parts.append('<div class="actions"><button class="button" type="submit">Apply filters</button>')
    parts.append(f'<a class="button button-quiet" href="/?page={esc(page)}">Clear filters</a></div></form>')
    return "".join(parts)


def latest(params: dict, name: str, options: list[int]):
    return selected_int(params, name, options[::-1])


def date_filter(params: dict) -> tuple[int | None, int | None, int | None]:
    year = latest(params, "year", options_for("year"))
    month = latest(params, "month", options_for("month", "year = ?", (year,)))
    day = latest(params, "day", options_for("day", "year = ? and month = ?", (year, month)))
    return year, month, day


def trend(store, dept, year, month, day):
    where, values = "year*10000 + month*100 + day <= ?", [year * 10000 + month * 100 + day]
    for field, value in (("store", store), ("dept", dept)):
        if value is not None:
            where += f" and {field} = ?"
            values.append(value)
    rows = query_all("select year, month, day, sum(weekly_sales) total from sales "
                     f"where {where} group by year, month, day "
                     "order by year desc, month desc, day desc limit 26", values)[::-1]
    return [(date(r["year"], r["month"], r["day"]), r["total"]) for r in rows]


def trend_chart(points) -> str:
    if len(points) < 2:
        return ""
    low = min(v for _, v in points)
    span = (max(v for _, v in points) - low) or 1
    xy = [(i * 1000 / (len(points) - 1), 170 - (v - low) / span * 150) for i, (_, v) in enumerate(points)]
    line = " ".join(f"{x:.1f},{y:.1f}" for x, y in xy)
    hits = "".join(f'<rect x="{x - 18:.1f}" y="0" width="36" height="190" fill="transparent">'
                   f'<title>{d:%d %b %Y}: {money(v)}</title></rect>' for (x, _), (d, v) in zip(xy, points))
    return ('<article class="panel wide"><div class="panel-heading"><h2>Sales trend</h2>'
            f'<span>Last {len(points)} weeks. Low {money(low)}, high {money(low + span if span != 1 else low)}</span></div>'
            '<svg viewBox="0 0 1000 190" preserveAspectRatio="none" role="img" aria-label="Weekly sales trend">'
            f'<polygon class="area" points="0,190 {line} 1000,190"/><polyline class="line" points="{line}"/>{hits}</svg>'
            f'<div class="axis"><span>{points[0][0]:%d %b %Y}</span><span>{points[-1][0]:%d %b %Y}</span></div></article>')


def ranking(rows: list[sqlite3.Row], name: str, value_name="weekly_sales") -> str:
    if not rows:
        return '<p class="empty">No sales were found for those filters.</p>'
    maximum = max(abs(float(row[value_name] or 0)) for row in rows) or 1
    output = ['<div class="rank-list">']
    for row in rows:
        label = row[name]
        if name == "store":
            label = store_name(label)
        elif name == "dept":
            label = department_name(label)
        amount = float(row[value_name] or 0)
        width = max(2, min(100, abs(amount) / maximum * 100))
        output.append(
            '<div class="rank-row">'
            f'<div class="rank-label">{esc(label)}</div>'
            f'<div class="track"><div class="fill" style="width:{width:.1f}%"></div></div>'
            f'<strong>{money(amount)}</strong></div>'
        )
    output.append("</div>")
    return "".join(output)


def overview(params: dict) -> str:
    year, month, day = date_filter(params)
    if year is None:
        return '<p class="empty">The sales dataset has no available records.</p>'
    store_selection = params.get("store", ["All stores"])[0]
    dept_selection = params.get("dept", ["All departments"])[0]
    store = int(store_selection) if store_selection.isdigit() else None
    dept = int(dept_selection) if dept_selection.isdigit() else None

    where = "year = ? and month = ? and day = ?"
    values = [year, month, day]
    if dept is not None:
        where += " and dept = ?"
        values.append(dept)
    if store is not None:
        where += " and store = ?"
        values.append(store)
    top_stores = query_all(
        f"select store, sum(weekly_sales) weekly_sales from sales where {where} "
        "group by store order by weekly_sales desc limit 10", values)
    where = "year = ? and month = ? and day = ?"
    values = [year, month, day]
    if store is not None:
        where += " and store = ?"
        values.append(store)
    if dept is not None:
        where += " and dept = ?"
        values.append(dept)
    top_departments = query_all(
        f"select dept, sum(weekly_sales) weekly_sales from sales where {where} "
        "group by dept order by weekly_sales desc limit 10", values)
    where = "year = ? and month = ? and day = ?"
    values = [year, month, day]
    if store is not None:
        where += " and store = ?"
        values.append(store)
    if dept is not None:
        where += " and dept = ?"
        values.append(dept)
    total = query_one(
        f"select sum(weekly_sales) total, count(distinct store) stores "
        f"from sales where {where}", values)

    points = trend(store, dept, year, month, day)
    change = "No earlier week"
    if len(points) > 1:
        change = f"{(points[-1][1] / points[-2][1] - 1) * 100:+.1f}%"
    return (
        filter_bar("overview", params)
        + '<section class="metric-grid">'
        + f'<div class="metric"><span>Total weekly sales</span><strong>{money(total["total"])}</strong></div>'
        + f'<div class="metric"><span>Stores reporting</span><strong>{total["stores"] or 0}</strong></div>'
        + f'<div class="metric"><span>Change from previous week</span><strong>{change}</strong></div>'
        + f'<div class="metric"><span>Week of</span><strong>{date(year, month, day):%d %b %Y}</strong></div>'
        + '</section>' + trend_chart(points) + '<section class="panel-grid">'
        + '<article class="panel"><div class="panel-heading"><h2>Top stores</h2>'
        + '<span>By weekly sales</span></div>' + ranking(top_stores, "store") + '</article>'
        + '<article class="panel"><div class="panel-heading"><h2>Top departments</h2>'
        + '<span>By weekly sales</span></div>' + ranking(top_departments, "dept") + '</article>'
        + '</section>'
    )


def comparison(params: dict) -> str:
    year, month, day = date_filter(params)
    if year is None:
        return '<p class="empty">The sales dataset has no available records.</p>'
    rows = query_all(
        "select store, sum(weekly_sales) weekly_sales from sales "
        "where year = ? and month = ? and day = ? group by store order by weekly_sales desc",
        (year, month, day))
    best = rows[:10]
    lowest = list(reversed(rows[-10:]))
    return (
        filter_bar("comparison", params, include_store=False, include_department=False)
        + '<section class="panel-grid">'
        + '<article class="panel"><div class="panel-heading"><h2>Highest sales</h2>'
        + '<span>Top stores for the selected week</span></div>' + ranking(best, "store") + '</article>'
        + '<article class="panel"><div class="panel-heading"><h2>Lowest sales</h2>'
        + '<span>Stores with the lowest weekly totals</span></div>' + ranking(lowest, "store") + '</article>'
        + '</section>'
    )


def features(params: dict) -> str:
    year, month, day = date_filter(params)
    if year is None:
        return '<p class="empty">The sales dataset has no available records.</p>'
    type_rows = query_all(
        "select 'Type ' || type as type, avg(weekly_sales) weekly_sales from sales "
        "where year = ? and month = ? and day = ? group by type order by type",
        (year, month, day))
    holiday_rows = query_all(
        "select case when is_holiday = 1 then 'Holiday week' else 'Regular week' end label, "
        "avg(weekly_sales) weekly_sales from sales where year = ? and month = ? and day = ? "
        "group by is_holiday order by is_holiday", (year, month, day))
    size_rows = query_all(
        "select case when size < 40000 then 'Small' when size < 50000 then 'Medium' "
        "else 'Large' end label, avg(weekly_sales) weekly_sales from sales "
        "where year = ? and month = ? and day = ? group by label "
        "order by avg(weekly_sales) desc", (year, month, day))

    def simple_table(rows, first_column, heading):
        body = "".join(f'<tr><td>{esc(row[first_column])}</td><td>{money(row["weekly_sales"])}</td></tr>'
                       for row in rows)
        return (f'<article class="panel"><h2>{heading}</h2><table><thead><tr>'
                f'<th>{heading.rsplit(" ", 1)[-1]}</th><th>Average sales</th></tr></thead>'
                f'<tbody>{body}</tbody></table></article>')

    return (
        filter_bar("features", params, include_store=False, include_department=False)
        + '<section class="panel-grid">'
        + simple_table(type_rows, "type", "Average sales by store type")
        + simple_table(holiday_rows, "label", "Average sales by holiday")
        + simple_table(size_rows, "label", "Average sales by store size")
        + '</section>'
    )


def data_overview() -> str:
    stats = query_one("select count(*) records, min(year) first_year, max(year) last_year, "
                      "count(distinct store) stores, count(distinct dept) departments from sales")
    return (
        '<section class="metric-grid">'
        f'<div class="metric"><span>Sales records</span><strong>{stats["records"]:,}</strong></div>'
        f'<div class="metric"><span>Years covered</span><strong>{stats["first_year"]}–{stats["last_year"]}</strong></div>'
        f'<div class="metric"><span>Stores</span><strong>{stats["stores"]}</strong></div>'
        f'<div class="metric"><span>Departments</span><strong>{stats["departments"]}</strong></div>'
        '</section><article class="panel source-panel"><h2>Local data source</h2>'
        '<p>Sales data is generated locally as synthetic weekly records from 2013 through 2025. '
        'All sales amounts are originally generated in Indian rupees.</p>'
        f'<p class="path">Database file: <code>{esc(DATABASE_PATH.name)}</code></p></article>'
    )


def forecast_page(params: dict) -> str:
    stores = options_for("store")
    if not stores:
        return '<p class="empty">The sales dataset has no available records.</p>'
    raw_store = params.get("store", [""])[0]
    store = selected_int(params, "store", stores, stores[0])
    departments = options_for("dept", "store = ?", (store,))
    if not departments:
        return '<p class="empty">No departments are available for this store.</p>'
    department = selected_int(params, "dept", departments, departments[0])
    controls = (
        '<form class="filters" method="get"><input type="hidden" name="page" value="forecast">'
        + '<fieldset><legend>Forecast for</legend>' + select_control("Store", "store", stores, store)
        + select_control("Department", "dept", departments, department)
        + '</fieldset><div class="actions"><button class="button" type="submit">Update estimate</button>'
        + '<a class="button button-quiet" href="/?page=forecast">Clear filters</a></div></form>'
    )
    history = query_all(
        "select year, month, day, weekly_sales from sales "
        "where store = ? and dept = ? order by year desc, month desc, day desc limit 4",
        (store, department),
    )
    if not history:
        return controls + '<p class="empty">No recent sales are available for this selection.</p>'

    average_sales = sum(float(row["weekly_sales"] or 0) for row in history) / len(history)
    history_rows = "".join(
        f'<tr><td>{int(row["year"]):04d}-{int(row["month"]):02d}-{int(row["day"]):02d}</td>'
        f'<td>{money(row["weekly_sales"])}</td></tr>'
        for row in history
    )
    return (
        controls
        + '<section class="forecast-result"><div class="forecast-kicker">Four-week baseline</div>'
        + f'<div class="forecast-value">{money(average_sales)}</div>'
        + f'<p>Estimated weekly sales for {esc(store_name(store))}, '
        + f'{esc(department_name(department))}, '
        + f'based on {len(history)} most recent available weeks.</p>'
        + '<p class="forecast-method">This is a historical average, not a trained machine-learning forecast.</p></section>'
        + '<article class="panel history-panel"><div class="panel-heading"><h2>Recent sales history</h2>'
        + '<span>Used for the baseline estimate</span></div><table><thead><tr><th>Week</th>'
        + '<th>Weekly sales</th></tr></thead><tbody>' + history_rows + '</tbody></table></article>'
    )


def about_page() -> str:
    stats = query_one(
        "select count(*) records, min(year) first_year, max(year) last_year, "
        "count(distinct store) stores, count(distinct dept) departments from sales"
    )
    return (
        '<section class="metric-grid">'
        + f'<div class="metric"><span>Sales records</span><strong>{stats["records"]:,}</strong></div>'
        + f'<div class="metric"><span>Years covered</span><strong>{stats["first_year"]}–{stats["last_year"]}</strong></div>'
        + f'<div class="metric"><span>Stores</span><strong>{stats["stores"]}</strong></div>'
        + '</section><section class="panel-grid">'
        + '<article class="panel"><h2>What this dashboard does</h2>'
        + '<p>Explore weekly sales rankings, compare store performance, and review how store type, '
        + 'holiday weeks, and store size relate to sales.</p></article>'
        + '<article class="panel"><h2>Data and storage</h2>'
        + '<p>The dashboard creates repeatable synthetic weekly data from 2013 through 2025 and '
        + 'stores it locally in SQLite. Branch names are illustrative labels for the sample stores.</p></article>'
        + '<article class="panel"><h2>Currency and forecast</h2>'
        + '<p>Sales values are generated directly in Indian rupees; no currency conversion is '
        + 'applied. Forecasts use a simple average of the selected store and '
        + 'department’s four most recent available weeks.</p></article>'
        + '</section>'
    )


PAGES = {
    "overview": ("Sales overview", "Rank stores and departments for a selected week.", overview),
    "comparison": ("Store comparison", "Compare the strongest and weakest weekly store totals.", comparison),
    "features": ("Feature analysis", "Explore weekly sales across store and holiday attributes.", features),
    "data": ("Data overview", "A summary of the local sales data behind the dashboard.", data_overview),
    "forecast": ("Sales forecast", "Estimate weekly sales from a store’s recent history.", forecast_page),
    "about": ("About", "Learn about the dataset, currency display, and forecast method.", about_page),
}


STYLE = """
:root{color-scheme:light;--bg:#fbfcfb;--ink:#14231d;--line:#d6e0da;--primary:#0f4c3a;--second:#e8f0eb;--accent:#c99a2e;--bar:#0f4c3a;--side:#0b382b}
@media(prefers-color-scheme:dark){:root{color-scheme:dark;--bg:#0d1512;--ink:#edf5f0;--line:#2a3b33;--primary:#146049;--second:#17251f;--accent:#e0b64f;--bar:#4fbf98;--side:#081f18}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:14px/20px system-ui,"Segoe UI",sans-serif;display:grid;grid-template-columns:240px minmax(0,1fr);min-height:100vh}
body.closed{grid-template-columns:68px minmax(0,1fr)}
aside{background:var(--side);color:#fff;padding:14px 12px}
.side-head{display:flex;align-items:center;gap:8px;margin-bottom:12px}
.toggle{width:44px;height:44px;flex:none;border:0;border-radius:8px;background:none;color:#fff;font-size:20px;cursor:pointer}
.brand{color:#fff;font-size:16px;font-weight:700;text-decoration:none;white-space:nowrap}
.group{margin:16px 0 6px;padding:0 12px;font-size:12px;font-weight:600;color:#e0b64f;height:20px}
.nav-link{display:flex;align-items:center;gap:12px;height:44px;padding:0 12px;margin-bottom:2px;border-radius:8px;color:#fff;text-decoration:none;white-space:nowrap}
.nav-link svg{width:20px;height:20px;flex:none;fill:none;stroke:currentColor;stroke-width:1.8}
.nav-link:hover,.toggle:hover{background:#ffffff1a}
.nav-link.active{background:#fff;color:#0b382b;font-weight:600}
.closed .brand,.closed .nav-link span{display:none}
.closed .group{font-size:0;height:1px;margin:12px 8px;background:#ffffff33;padding:0}
main{width:100%;max-width:1240px;margin:0 auto;padding:16px clamp(16px,3vw,40px) 48px}
h1{margin:0;font-size:26px;line-height:44px}
.lead{margin:0 0 20px}
h2{margin:0;font-size:16px;line-height:24px}
.filters{display:flex;flex-wrap:wrap;align-items:end;gap:16px 24px;padding:16px 20px;margin-bottom:16px;background:var(--second);border-radius:10px}
fieldset{display:flex;flex-wrap:wrap;gap:8px 10px;border:0;margin:0;padding:0}
legend{font-weight:700;padding:0;margin:0;float:left;width:100%;line-height:20px}
select[name=store]{width:220px}select[name=dept]{width:170px}
.filter{display:grid;gap:4px;font-size:12px}
select,.button{font:inherit;height:40px;padding:0 12px;border-radius:6px;border:1px solid var(--line);background:var(--bg);color:var(--ink);text-decoration:none;cursor:pointer;display:inline-flex;align-items:center;justify-content:center}
.actions{display:flex;gap:8px;margin-left:auto}
button.button{background:var(--primary);border-color:var(--primary);color:#fff;font-weight:600}
:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.metric-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));background:var(--primary);color:#fff;border-radius:10px;border-bottom:4px solid var(--accent);margin-bottom:32px}
.metric{padding:16px 20px}
.metric strong{display:block;margin-top:4px;font-size:26px;line-height:32px;font-variant-numeric:tabular-nums}
.panel-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,440px),1fr));gap:32px 40px;align-items:start}
.panel-grid:has(table){grid-template-columns:repeat(auto-fit,minmax(min(100%,260px),1fr))}
.panel{min-width:0}
.wide,.history-panel{margin-bottom:32px}
.panel-heading,.panel>h2{display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:4px 12px;padding-bottom:8px;margin-bottom:12px;border-bottom:2px solid var(--primary)}
.rank-list{display:grid}
.rank-row{display:grid;grid-template-columns:minmax(0,210px) minmax(40px,1fr) 88px;gap:12px;align-items:center;min-height:36px;border-bottom:1px solid var(--line)}
.rank-row strong{text-align:right;font-variant-numeric:tabular-nums}
.track{height:8px;border-radius:4px;background:var(--second)}
.fill{height:100%;border-radius:4px;background:var(--bar)}
.rank-row:first-child .fill{background:var(--accent)}
.panel>svg{width:100%;height:190px;display:block}
.area{fill:var(--second)}
.line{fill:none;stroke:var(--bar);stroke-width:2.5;vector-effect:non-scaling-stroke}
.axis{display:flex;justify-content:space-between;margin-top:8px}
table{width:100%;border-collapse:collapse}
th,td{height:40px;padding:0 8px;border-bottom:1px solid var(--line);text-align:left}
td:last-child,th:last-child{text-align:right;font-variant-numeric:tabular-nums}
.forecast-result{padding:20px;margin-bottom:32px;background:var(--second);border-left:4px solid var(--accent);border-radius:10px}
.forecast-value{font-size:44px;line-height:56px;font-weight:700}
@media(max-width:760px){body,body.closed{display:block}.closed nav{display:none}.closed .brand{display:inline}.actions{margin-left:0}.rank-row{grid-template-columns:110px minmax(24px,1fr) 76px;gap:8px}}
"""

SCRIPT = """
const button=document.querySelector('.toggle');
function setClosed(closed){document.body.classList.toggle('closed',closed);button.setAttribute('aria-expanded',!closed)}
let saved=null;try{saved=localStorage.getItem('sidebar')}catch(e){}
setClosed(saved?saved==='closed':innerWidth<=760);
button.onclick=()=>{const closed=!document.body.classList.contains('closed');setClosed(closed);try{localStorage.setItem('sidebar',closed?'closed':'open')}catch(e){}};
"""


def render_page(page_key: str, params: dict) -> bytes:
    if page_key not in PAGES:
        page_key = "overview"
    title, description, renderer = PAGES[page_key]
    groups = [
        ("Sales", [("overview", "Sales overview", "M4 20V10M10 20V4M16 20v-7M2 20h20"),
                   ("comparison", "Store comparison", "M4 8h14l-4-4M20 16H6l4 4"),
                   ("features", "Feature analysis", "M4 6h16M7 12h10M10 18h4")]),
        ("Planning", [("forecast", "Sales forecast", "M3 17l6-6 4 4 8-8M15 7h6v6")]),
        ("Reference", [("data", "Data overview", "M4 5h16v14H4zM4 10h16M10 10v9"),
                       ("about", "About", "M12 3a9 9 0 100 18 9 9 0 000-18zM12 11v6M12 7v1")]),
    ]
    nav = "".join(
        f'<div class="group">{group}</div>' + "".join(
            f'<a class="nav-link{" active" if key == page_key else ""}" href="/?page={key}" title="{label}">'
            f'<svg viewBox="0 0 24 24" aria-hidden="true"><path d="{icon}"/></svg><span>{label}</span></a>'
            for key, label, icon in items)
        for group, items in groups
    )
    body = renderer(params) if page_key in {"overview", "comparison", "features", "forecast"} else renderer()
    document = f'''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(title)} · Retail Sales Analytics</title><style>{STYLE}</style></head>
<body><aside><div class="side-head"><button class="toggle" type="button" aria-label="Toggle sidebar">&#9776;</button><a class="brand" href="/?page=overview">Retail Analytics</a></div><nav aria-label="Main navigation">{nav}</nav></aside>
<main><h1>{esc(title)}</h1><p class="lead">{esc(description)}</p>{body}</main><script>{SCRIPT}</script></body></html>'''
    return document.encode("utf-8")


class DashboardHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        parsed = urlparse(self.path)
        params = parse_qs(parsed.query)
        page_key = params.get("page", ["overview"])[0]
        try:
            body = render_page(page_key, params)
            status = 200
        except Exception as error:
            print(f"Dashboard request failed: {error}")
            body = render_page("about", {})
            status = 500
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format_string, *args):
        print(f"{self.address_string()} - {format_string % args}")


def main():
    record_count = ensure_database()
    server = ThreadingHTTPServer((HOST, PORT), DashboardHandler)
    address = f"http://{HOST}:{PORT}"
    print(f"Retail Sales Analytics is ready: {address}")
    print(f"Loaded {record_count:,} sales records. Press Ctrl+C to stop.")
    threading.Timer(0.8, lambda: webbrowser.open(address)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nDashboard stopped.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
