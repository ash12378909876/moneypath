import calendar
import csv
from html import escape
import io
import os
import sqlite3
from datetime import date, timedelta
from math import ceil

import pandas as pd
import streamlit as st


st.set_page_config(page_title="Moneypath · Personal finance", page_icon="◈", layout="wide")
DEFAULT_DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "finance.db")
DB_PATH = os.path.abspath(os.path.expanduser(os.environ.get("MONEYPATH_DB_PATH", DEFAULT_DB_PATH)))
os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
if "theme_mode" not in st.session_state:
    st.session_state["theme_mode"] = "light"


def connect_db():
    db = sqlite3.connect(DB_PATH)
    db.row_factory = sqlite3.Row
    return db


def initialize_db():
    with connect_db() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            date TEXT NOT NULL,
            type TEXT NOT NULL CHECK(type IN ('income', 'expense')),
            amount REAL NOT NULL CHECK(amount > 0),
            category TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS budgets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            category TEXT NOT NULL UNIQUE,
            monthly_limit REAL NOT NULL CHECK(monthly_limit > 0)
        );
        CREATE TABLE IF NOT EXISTS goals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            target REAL NOT NULL CHECK(target > 0),
            saved REAL NOT NULL DEFAULT 0 CHECK(saved >= 0),
            monthly_contribution REAL NOT NULL DEFAULT 0 CHECK(monthly_contribution >= 0)
        );
        CREATE TABLE IF NOT EXISTS recurring_rules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            type TEXT NOT NULL CHECK(type IN ('income', 'expense')),
            amount REAL NOT NULL CHECK(amount > 0),
            category TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            frequency TEXT NOT NULL CHECK(frequency IN ('Weekly', 'Monthly', 'Yearly')),
            next_due TEXT NOT NULL,
            schedule_day INTEGER NOT NULL CHECK(schedule_day BETWEEN 1 AND 31),
            active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0, 1))
        );
        CREATE TABLE IF NOT EXISTS expense_groups (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS group_members (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            group_id INTEGER NOT NULL REFERENCES expense_groups(id) ON DELETE CASCADE,
            name TEXT NOT NULL,
            is_self INTEGER NOT NULL DEFAULT 0 CHECK(is_self IN (0, 1)),
            UNIQUE(group_id, name)
        );
        CREATE TABLE IF NOT EXISTS shared_expenses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            group_id INTEGER NOT NULL REFERENCES expense_groups(id) ON DELETE CASCADE,
            description TEXT NOT NULL,
            date TEXT NOT NULL,
            amount REAL NOT NULL CHECK(amount > 0),
            category TEXT NOT NULL DEFAULT 'Shared',
            paid_by_member_id INTEGER NOT NULL REFERENCES group_members(id),
            split_method TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS expense_splits (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            expense_id INTEGER NOT NULL REFERENCES shared_expenses(id) ON DELETE CASCADE,
            member_id INTEGER NOT NULL REFERENCES group_members(id),
            amount REAL NOT NULL CHECK(amount >= 0),
            UNIQUE(expense_id, member_id)
        );
        CREATE TABLE IF NOT EXISTS settlements (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            group_id INTEGER NOT NULL REFERENCES expense_groups(id) ON DELETE CASCADE,
            from_member_id INTEGER NOT NULL REFERENCES group_members(id),
            to_member_id INTEGER NOT NULL REFERENCES group_members(id),
            amount REAL NOT NULL CHECK(amount > 0),
            date TEXT NOT NULL,
            note TEXT NOT NULL DEFAULT '',
            CHECK(from_member_id != to_member_id)
        );
        """)
        transaction_columns = {row["name"] for row in db.execute("PRAGMA table_info(transactions)")}
        if "recurring_rule_id" not in transaction_columns:
            db.execute("ALTER TABLE transactions ADD COLUMN recurring_rule_id INTEGER REFERENCES recurring_rules(id)")
        shared_columns = {row["name"] for row in db.execute("PRAGMA table_info(shared_expenses)")}
        if shared_columns and "category" not in shared_columns:
            db.execute("ALTER TABLE shared_expenses ADD COLUMN category TEXT NOT NULL DEFAULT 'Shared'")
        db.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_recurring_transaction_date ON transactions(recurring_rule_id, date) WHERE recurring_rule_id IS NOT NULL")
        db.execute("CREATE INDEX IF NOT EXISTS idx_shared_expenses_group_date ON shared_expenses(group_id, date)")


initialize_db()


def advance_due(due_text, frequency, schedule_day):
    due = date.fromisoformat(due_text)
    if frequency == "Weekly":
        return (due + timedelta(days=7)).isoformat()
    if frequency == "Monthly":
        year = due.year + (1 if due.month == 12 else 0)
        month = 1 if due.month == 12 else due.month + 1
        day = min(schedule_day, calendar.monthrange(year, month)[1])
        return date(year, month, day).isoformat()
    year = due.year + 1
    day = min(schedule_day, calendar.monthrange(year, due.month)[1])
    return date(year, due.month, day).isoformat()


def recurring_rules(active_only=False):
    query = "SELECT * FROM recurring_rules"
    if active_only:
        query += " WHERE active=1"
    query += " ORDER BY active DESC, next_due, name"
    with connect_db() as db:
        rows = db.execute(query).fetchall()
    return [dict(row) for row in rows]


def list_groups():
    with connect_db() as db:
        rows = db.execute("SELECT * FROM expense_groups ORDER BY name COLLATE NOCASE").fetchall()
    return [dict(row) for row in rows]


def group_members(group_id):
    with connect_db() as db:
        rows = db.execute("SELECT * FROM group_members WHERE group_id=? ORDER BY is_self DESC, name COLLATE NOCASE", (group_id,)).fetchall()
    return [dict(row) for row in rows]


def group_balances(group_id):
    members = group_members(group_id)
    balances = {member["id"]: 0.0 for member in members}
    names = {member["id"]: member["name"] for member in members}
    with connect_db() as db:
        expenses = db.execute("SELECT id,paid_by_member_id,amount FROM shared_expenses WHERE group_id=?", (group_id,)).fetchall()
        splits = db.execute("""SELECT s.member_id,s.amount FROM expense_splits s
            JOIN shared_expenses e ON e.id=s.expense_id WHERE e.group_id=?""", (group_id,)).fetchall()
        settlements = db.execute("SELECT from_member_id,to_member_id,amount FROM settlements WHERE group_id=?", (group_id,)).fetchall()
    for row in expenses:
        balances[row["paid_by_member_id"]] += row["amount"]
    for row in splits:
        balances[row["member_id"]] -= row["amount"]
    for row in settlements:
        balances[row["from_member_id"]] += row["amount"]
        balances[row["to_member_id"]] -= row["amount"]
    balances = {member_id: round(amount, 2) for member_id, amount in balances.items()}
    return members, names, balances


def settlement_suggestions(balances, names):
    debtors = [[member_id, -amount] for member_id, amount in balances.items() if amount < -0.005]
    creditors = [[member_id, amount] for member_id, amount in balances.items() if amount > 0.005]
    suggestions = []
    debtor_index = creditor_index = 0
    while debtor_index < len(debtors) and creditor_index < len(creditors):
        amount = min(debtors[debtor_index][1], creditors[creditor_index][1])
        if amount >= 0.01:
            suggestions.append({"from": debtors[debtor_index][0], "to": creditors[creditor_index][0],
                                "from_name": names[debtors[debtor_index][0]],
                                "to_name": names[creditors[creditor_index][0]], "amount": round(amount, 2)})
        debtors[debtor_index][1] -= amount
        creditors[creditor_index][1] -= amount
        if debtors[debtor_index][1] < 0.005:
            debtor_index += 1
        if creditors[creditor_index][1] < 0.005:
            creditor_index += 1
    return suggestions


def calculate_shares(total, members, method, values):
    total_cents = int(round(total * 100))
    member_ids = [member["id"] for member in members]
    if method == "Equally":
        cents_each, remainder = divmod(total_cents, len(member_ids))
        return {member_id: (cents_each + (1 if index < remainder else 0)) / 100
                for index, member_id in enumerate(member_ids)}
    if any(value < 0 for value in values.values()):
        raise ValueError("Split amounts cannot be negative.")
    if method == "Exact amounts":
        cents = {member_id: int(round(values[member_id] * 100)) for member_id in member_ids}
        if sum(cents.values()) != total_cents:
            raise ValueError("Exact shares must add up to the total expense.")
        return {member_id: cents[member_id] / 100 for member_id in member_ids}
    weights = {member_id: values[member_id] for member_id in member_ids}
    if method == "Percentages":
        if abs(sum(weights.values()) - 100) > 0.01:
            raise ValueError("Percentages must add up to 100%.")
    elif sum(weights.values()) <= 0:
        raise ValueError("Enter at least one positive share.")
    weight_total = 100 if method == "Percentages" else sum(weights.values())
    cents = {member_id: int(round(total_cents * weights[member_id] / weight_total)) for member_id in member_ids}
    difference = total_cents - sum(cents.values())
    cents[member_ids[-1]] += difference
    return {member_id: cents[member_id] / 100 for member_id in member_ids}


def money(value):
    return "₹{:,.2f}".format(value or 0)


def read_transactions():
    with connect_db() as db:
        rows = db.execute("SELECT * FROM transactions ORDER BY date DESC, id DESC").fetchall()
    return [dict(row) for row in rows]


def dashboard_data():
    today = date.today()
    start = today.replace(day=1).isoformat()
    with connect_db() as db:
        sums = db.execute("""WITH all_activity AS (
                SELECT date,type,amount,category FROM transactions
                UNION ALL
                SELECT e.date,'expense',s.amount,e.category FROM shared_expenses e
                JOIN expense_splits s ON s.expense_id=e.id
                JOIN group_members m ON m.id=s.member_id WHERE m.is_self=1
            ) SELECT type, COALESCE(SUM(amount),0) total FROM all_activity
            WHERE date BETWEEN ? AND ? GROUP BY type""", (start, today.isoformat())).fetchall()
        category_rows = db.execute("""WITH all_activity AS (
                SELECT date,type,amount,category FROM transactions
                UNION ALL
                SELECT e.date,'expense',s.amount,e.category FROM shared_expenses e
                JOIN expense_splits s ON s.expense_id=e.id
                JOIN group_members m ON m.id=s.member_id WHERE m.is_self=1
            ) SELECT category, SUM(amount) total FROM all_activity
            WHERE type='expense' AND date BETWEEN ? AND ? GROUP BY category ORDER BY total DESC""", (start, today.isoformat())).fetchall()
        monthly = db.execute("""WITH all_activity AS (
                SELECT date,type,amount FROM transactions
                UNION ALL
                SELECT e.date,'expense',s.amount FROM shared_expenses e
                JOIN expense_splits s ON s.expense_id=e.id
                JOIN group_members m ON m.id=s.member_id WHERE m.is_self=1
            ) SELECT substr(date,1,7) month,
            SUM(CASE WHEN type='income' THEN amount ELSE 0 END) income,
            SUM(CASE WHEN type='expense' THEN amount ELSE 0 END) expenses
            FROM all_activity GROUP BY month ORDER BY month DESC LIMIT 6""").fetchall()
        budgets = db.execute("SELECT * FROM budgets ORDER BY category").fetchall()
        goals = db.execute("SELECT * FROM goals ORDER BY id DESC").fetchall()
        recent = db.execute("SELECT * FROM transactions ORDER BY date DESC,id DESC LIMIT 8").fetchall()
    totals = {row["type"]: row["total"] for row in sums}
    income, expenses = totals.get("income", 0), totals.get("expense", 0)
    cat = pd.DataFrame([dict(r) for r in category_rows])
    trend = pd.DataFrame([dict(r) for r in reversed(monthly)])
    recent_rows = [dict(r) for r in recent]
    if not trend.empty:
        trend["month"] = pd.to_datetime(trend["month"]).dt.strftime("%b %Y")
        trend = trend.set_index("month")
    surplus_months = [r for r in monthly[:3]]
    avg_surplus = max(0, sum(r["income"] - r["expenses"] for r in surplus_months) / len(surplus_months)) if surplus_months else 0
    return income, expenses, cat, trend, [dict(r) for r in budgets], [dict(r) for r in goals], recent_rows, avg_surplus


def add_months(months):
    today = date.today()
    index = today.year * 12 + today.month - 1 + months
    year, month_index = divmod(index, 12)
    month = month_index + 1
    return date(year, month, min(today.day, calendar.monthrange(year, month)[1])).strftime("%b %Y")



st.markdown("""<style>
:root{--ink:#282733;--muted:#65636b;--accent:#6557a7;--accent-pale:#eeebf7;--paper:#f5f3ed;--card:#fffefa;--line:#e4e1d9;--chart-track:#eeece7;--chart-text:#393741;--chart-muted:#706d75;--chart-income:#6759a8;--chart-expense:#7899b7}
.stApp,[data-testid="stAppViewContainer"]{background:var(--paper);color:var(--ink);font-family:-apple-system,BlinkMacSystemFont,'Avenir Next','Segoe UI',sans-serif}
.block-container{padding:1.8rem 2.5rem 2.5rem;max-width:1380px}
[data-testid="stHeader"]{background:transparent}
[data-testid="stSidebar"]{background:#fbfaf6;border-right:1px solid var(--line)}
[data-testid="stSidebar"] *{color:#33323a}
[data-testid="stSidebar"] [data-testid="stCaptionContainer"],[data-testid="stSidebar"] [data-testid="stCaptionContainer"] *{color:#68666e!important}
[data-testid="stSidebar"] hr{border-color:#e7e4dc}
[data-testid="stSidebar"] [data-testid="stRadio"] label{border-radius:7px;padding:7px 9px;color:#383740!important}
[data-testid="stSidebar"] [data-testid="stRadio"] label:hover{background:#f0eee8}
[data-testid="stSidebar"] [data-testid="stRadio"] label:has(input:checked){background:#eeebf7}
[data-testid="stSidebar"] [data-testid="stRadio"] [data-testid="stMarkdownContainer"] p{font-size:14px;font-weight:550}
[data-testid="stSidebar"] [data-testid="stRadio"] input{accent-color:#6557a7}
h1,h2,h3{font-family:-apple-system,BlinkMacSystemFont,'Avenir Next','Segoe UI',sans-serif;color:var(--ink);letter-spacing:-.025em}
h1{font-weight:700;font-size:2rem!important;margin:0 0 .2rem}
h2{font-size:1.18rem!important;font-weight:700}
h3{font-size:1rem!important;font-weight:700}
p,li{color:#45434b}
[data-testid="stMetric"]{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:15px 17px;min-height:104px;box-shadow:none}
[data-testid="stMetricLabel"]{color:#65636b;font-size:.78rem;font-weight:600}
[data-testid="stMetricValue"]{color:#292832;font-weight:700;font-size:1.55rem}
[data-testid="stVerticalBlockBorderWrapper"]{background:var(--card);border-color:var(--line)!important;border-radius:10px;box-shadow:none}
[data-testid="stVerticalBlockBorderWrapper"]>div{border-radius:10px}
[data-testid="stForm"]{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:18px 20px}
[data-testid="stTextInput"] input,[data-testid="stNumberInput"] input,[data-testid="stDateInput"] input{border-radius:7px;background:#fffefa;border-color:#cfccc4;color:#292832}
[data-testid="stTextInput"] input::placeholder,[data-testid="stNumberInput"] input::placeholder{color:#77747c;opacity:1}
[data-testid="stWidgetLabel"] p{color:#383740!important;font-weight:600!important}
[data-testid="stCaptionContainer"] p{color:#65636b!important}
[data-testid="stSelectbox"] div[data-baseweb="select"]>div{border-radius:7px;background:#fffefa;border-color:#cfccc4}
.stButton>button,.stDownloadButton>button{border-radius:7px;font-weight:650;min-height:2.45rem;color:#494278!important;background:#eeebf7!important;border:1px solid #d3cfe3!important}
.stButton>button:hover,.stDownloadButton>button:hover{color:#342c65!important;background:#e7e2f3!important;border-color:#bdb5d8!important}
.stButton>button[kind="primary"],.stFormSubmitButton>button{background:#6557a7!important;border:1px solid #6557a7!important;color:#fff!important}
.stButton>button[kind="primary"]:hover,.stFormSubmitButton>button:hover{background:#55488f!important;border-color:#55488f!important;color:#fff!important}
.stDownloadButton>button{background:var(--card)!important;color:#494278!important;border:1px solid #c8c4d4!important}
[data-testid="stProgressBar"]>div>div{background:#7669b2}
[data-testid="stDataFrame"]{border:1px solid var(--line);border-radius:8px;overflow:hidden}
[data-testid="stAlert"]{border-radius:8px}
.brand-mark{font:750 23px -apple-system,BlinkMacSystemFont,'Avenir Next','Segoe UI',sans-serif;letter-spacing:-1px;color:#3c365e}
.brand-sub{font-size:9px;letter-spacing:1.6px;color:#737078;margin:2px 0 25px}
.hero{padding:0;margin:0 0 18px;background:transparent;min-height:0}
.hero:after{display:none}
.hero-kicker{color:#706b7d;font-size:10px;letter-spacing:1px;font-weight:650}
.hero h1{color:var(--ink);font-size:25px!important;margin:5px 0}
.hero p{color:#65636b;font-size:13px;margin:0}
.hero-date{display:none}
.page-banner{display:block;background:transparent;border:0;padding:0;margin-bottom:18px}
.page-banner h1{font-size:24px!important;margin:0}
.page-banner p{font-size:13px;color:#65636b;margin:3px 0 0}
.person-balance{display:flex;align-items:center;gap:11px;padding:11px;background:#fffefa;border:1px solid var(--line);border-radius:9px;margin:5px 0}
.person-avatar{width:32px;height:32px;flex:none;border-radius:50%;display:grid;place-items:center;background:#e8e4f3;color:#514681;font-size:13px;font-weight:700}
.person-balance strong,.person-balance small{display:block;color:#302e38;font-size:12px}
.person-balance small{margin-top:4px;font-size:10px}
.settlement-row{display:flex;justify-content:space-between;align-items:center;padding:11px 13px;margin:6px 0;border:1px solid #e1deea;border-radius:8px;background:#f7f5fb;color:#383541;font-size:12px}
.settlement-row b{color:#514681;font-size:13px}
.section-label{font:650 10px -apple-system,BlinkMacSystemFont,sans-serif;letter-spacing:1px;text-transform:uppercase;color:#706b7d;margin:2px 0 10px}
.empty-card{background:#fffefa;border:1px dashed #d5d2ca;border-radius:9px;padding:20px;color:#4b4950;font-size:13px;line-height:1.55}
.positive-note{background:#f1eff8;border:1px solid #e2deef;border-radius:8px;padding:10px 12px;color:#494278;font-size:12px}
.data-chart{padding:4px 1px 2px;color:var(--chart-text)}
.data-chart-row{margin:0 0 14px}
.data-chart-row:last-child{margin-bottom:0}
.data-chart-label{display:flex;justify-content:space-between;gap:12px;margin-bottom:6px;font-size:12px;color:var(--chart-text)}
.data-chart-label strong{font-size:12px;color:var(--chart-text)}
.data-chart-track{width:100%;height:8px;background:var(--chart-track);border-radius:20px;overflow:hidden}
.data-chart-fill{height:100%;background:var(--chart-income);border-radius:20px;min-width:2px}
.data-chart-fill.expense{background:var(--chart-expense)}
.trend-month{font-size:12px;font-weight:650;color:var(--chart-text);padding:9px 0 5px;border-top:1px solid var(--line);margin-top:4px}
.trend-line{display:grid;grid-template-columns:60px minmax(60px,1fr) 100px;align-items:center;gap:8px;margin:5px 0}
.trend-line>span{font-size:10px;color:var(--chart-muted)}
.trend-line>b{text-align:right;font-size:10px;color:var(--chart-text);font-weight:600}
@media(max-width:850px){.block-container{padding:1.25rem .85rem 2rem}h1{font-size:1.75rem!important}.hero{padding:0;min-height:0}[data-testid="stHorizontalBlock"]{flex-wrap:wrap;gap:.6rem}[data-testid="stColumn"]{min-width:100%!important;flex:1 1 100%!important}[data-testid="stTabs"] [role="tablist"]{overflow-x:auto;white-space:nowrap}.stButton>button,.stFormSubmitButton>button,.stDownloadButton>button{width:100%}}
</style>""", unsafe_allow_html=True)

dark_theme_active = st.session_state["theme_mode"] == "dark"
light_toggle_active = dark_theme_active

if dark_theme_active:
    st.markdown("""<style>
    :root{--ink:#eeeef4;--muted:#bbb9c7;--paper:#13131a;--card:#1d1d26;--line:#373641;--chart-track:#33323d;--chart-text:#efedf5;--chart-muted:#c1bdca;--chart-income:#b2a4ee;--chart-expense:#89b5d8}
    .stApp,[data-testid="stAppViewContainer"]{background:#13131a!important;color:#eeeef4!important}
    [data-testid="stSidebar"]{background:#191921!important;border-color:#34333e!important}
    [data-testid="stSidebar"] *{color:#ecebf2!important}
    [data-testid="stSidebar"] [data-testid="stCaptionContainer"],[data-testid="stSidebar"] [data-testid="stCaptionContainer"] *{color:#bcbac7!important}
    [data-testid="stSidebar"] hr{border-color:#393842!important}
    [data-testid="stSidebar"] [data-testid="stRadio"] label{color:#ecebf2!important}
    [data-testid="stSidebar"] [data-testid="stRadio"] label:hover{background:#272631!important}
    [data-testid="stSidebar"] [data-testid="stRadio"] label:has(input:checked){background:#302c40!important}
    h1,h2,h3,[data-testid="stMarkdownContainer"],p,li{color:#eeeef4}
    [data-testid="stCaptionContainer"] p{color:#bbb9c7!important}
    [data-testid="stMetric"]{background:#1d1d26!important;border-color:#373641!important}
    [data-testid="stMetricLabel"]{color:#c2bfce!important}
    [data-testid="stMetricValue"]{color:#f3f1f8!important}
    [data-testid="stVerticalBlockBorderWrapper"],[data-testid="stForm"]{background:#1d1d26!important;border-color:#373641!important}
    [data-testid="stTextInput"] input,[data-testid="stNumberInput"] input,[data-testid="stDateInput"] input,[data-testid="stSelectbox"] div[data-baseweb="select"]>div{background:#16161e!important;border-color:#4b4956!important;color:#f0eef6!important}
    [data-testid="stTextInput"] input::placeholder,[data-testid="stNumberInput"] input::placeholder{color:#aaa7b5!important}
    [data-testid="stWidgetLabel"] p{color:#e2e0e9!important}
    .stButton>button,.stDownloadButton>button{background:#302b40!important;border-color:#62597c!important;color:#f1edff!important}
    .stButton>button:hover,.stDownloadButton>button:hover{background:#403a54!important;color:#fff!important}
    .stButton>button[kind="primary"],.stFormSubmitButton>button{background:#7565b2!important;border-color:#7565b2!important;color:#fff!important}
    .stButton>button[kind="primary"]:hover,.stFormSubmitButton>button:hover{background:#63549c!important;border-color:#63549c!important}
    .stDownloadButton>button{background:#1d1d26!important;color:#eeeaff!important;border-color:#62597c!important}
    .page-banner{background:transparent!important}
    .page-banner h1{color:#f0eef6!important}
    .page-banner p{color:#bbb9c7!important}
    .person-balance{background:#22212b!important;border-color:#3c3a47!important}
    .person-balance strong{color:#f0eef6!important}
    .person-balance small{color:#d0ccda}
    .settlement-row{background:#252331!important;border-color:#403d4c!important;color:#f0eef6!important}
    .settlement-row b{color:#c5b9f2!important}
    .empty-card{background:#1d1d26!important;border-color:#4b4956!important;color:#d9d6e0!important}
    .positive-note{background:#29253a!important;border-color:#49415f!important;color:#e0d9f8!important}
    [data-testid="stDataFrame"]{background:#fffefa!important}
    .data-chart{background:#1d1d26;border-radius:8px;padding:12px}
    </style>""", unsafe_allow_html=True)

toggle_label = "☾  DARK THEME" if dark_theme_active else "☀  LIGHT THEME"
toggle_help = "Switch to light theme" if dark_theme_active else "Switch to dark theme"
toggle_bg, toggle_fg, toggle_border = ("#ffffff", "#17151f", "#d7d3e1") if light_toggle_active else ("#262338", "#ffffff", "#262338")
st.markdown(f'<style>div[class*="st-key-theme-toggle"]{{position:fixed!important;right:22px!important;bottom:calc(22px + env(safe-area-inset-bottom))!important;z-index:9999!important;width:auto!important}}div[class*="st-key-theme-toggle"] button[kind="primary"]{{width:auto!important;min-width:142px;height:48px;min-height:48px;padding:0 18px;border-radius:24px!important;font-size:12px!important;font-weight:800!important;letter-spacing:.35px;background:{toggle_bg}!important;color:{toggle_fg}!important;-webkit-text-fill-color:{toggle_fg}!important;border:1px solid {toggle_border}!important;opacity:1!important;box-shadow:0 5px 18px #29263826;transition:transform .15s ease,box-shadow .15s ease}}div[class*="st-key-theme-toggle"] button[kind="primary"] span{{color:{toggle_fg}!important;-webkit-text-fill-color:{toggle_fg}!important}}div[class*="st-key-theme-toggle"] button[kind="primary"]:hover{{filter:brightness(.94);transform:translateY(-2px);box-shadow:0 8px 22px #29263835}}</style>', unsafe_allow_html=True)
if st.button(toggle_label, key="theme-toggle", help=toggle_help, type="primary"):
    st.session_state["theme_mode"] = "dark" if st.session_state["theme_mode"] == "light" else "light"
    st.rerun()

income, expenses, categories, trend, budgets, goals, recent, avg_surplus = dashboard_data()

with st.sidebar:
    st.markdown('<div class="brand-mark">moneypath</div><div class="brand-sub">PERSONAL FINANCE</div>', unsafe_allow_html=True)
    pages = ["Overview", "Transactions", "Groups", "Recurring", "Budgets", "Goals"]
    if st.session_state.get("page") not in pages:
        st.session_state["page"] = "Overview"
    page = st.radio("Pages", pages, label_visibility="collapsed", key="page")
    st.divider()
    st.caption("Your data stays on this device")
    st.caption("Database: `finance.db`")

descriptions = {"Overview": "Income, spending, and recent activity.", "Transactions": "Add and review your income and expenses.", "Groups": "Split shared costs and keep balances up to date.", "Recurring": "Review regular income and bills when they’re due.", "Budgets": "Set monthly limits by category.", "Goals": "Track savings targets and estimated dates."}
st.markdown(f'<div class="page-banner"><div><h1>{page}</h1><p>{descriptions[page]}</p></div></div>', unsafe_allow_html=True)

if page == "Overview":
    month_col, action_col = st.columns([4, 1])
    month_col.caption(date.today().strftime("%B %Y"))
    if action_col.button("Add transaction", key="overview-add-entry"):
        st.session_state["page"] = "Transactions"
        st.rerun()
    c1, c2, c3 = st.columns(3)
    c1.metric("Income this month", money(income))
    c2.metric("Spending this month", money(expenses))
    c3.metric("Left after spending", money(income - expenses), help="Recorded income minus recorded spending this month")
    st.markdown('<div style="height:12px"></div>', unsafe_allow_html=True)
    left, right = st.columns([1.15, .85], gap="large")
    with left:
        with st.container(border=True):
            st.subheader("Spending by category")
            st.caption("A breakdown of where your money went this month")
            if categories.empty:
                st.markdown('<div class="empty-card"><strong>Nothing to chart yet</strong><br>Add your first expense and category insights will show up here.</div>', unsafe_allow_html=True)
            else:
                largest_category = max(float(value) for value in categories["total"])
                category_bars = []
                for _, category_row in categories.iterrows():
                    width = max(2, category_row["total"] / largest_category * 100)
                    category_bars.append(
                        f'<div class="data-chart-row"><div class="data-chart-label"><span>{escape(str(category_row["category"]))}</span><strong>{money(category_row["total"])}</strong></div><div class="data-chart-track"><div class="data-chart-fill" style="width:{width:.1f}%"></div></div></div>')
                st.markdown('<div class="data-chart">' + "".join(category_bars) + '</div>', unsafe_allow_html=True)
                top = categories.iloc[0]
                st.markdown(f'<div class="positive-note">Your highest category is <strong>{escape(str(top["category"]))}</strong> at {money(top["total"])}.</div>', unsafe_allow_html=True)
    with right:
        with st.container(border=True):
            st.subheader("Income & spending")
            st.caption("Monthly totals over time")
            if trend.empty:
                st.markdown('<div class="empty-card"><strong>Your trend starts here</strong><br>Record transactions across the month to build your history.</div>', unsafe_allow_html=True)
            else:
                largest_month = max(float(max(row["income"], row["expenses"])) for _, row in trend.iterrows()) or 1
                trend_bars = []
                for month_name, month_row in trend.iterrows():
                    trend_bars.append(f'<div class="trend-month">{escape(str(month_name))}</div>')
                    for column, label, css_class in (("income", "Income", ""), ("expenses", "Spending", "expense")):
                        width = max(2, month_row[column] / largest_month * 100) if month_row[column] else 0
                        trend_bars.append(
                            f'<div class="trend-line"><span>{label}</span><div class="data-chart-track"><div class="data-chart-fill {css_class}" style="width:{width:.1f}%"></div></div><b>{money(month_row[column])}</b></div>')
                st.markdown('<div class="data-chart">' + "".join(trend_bars) + '</div>', unsafe_allow_html=True)
    st.markdown('<div class="section-label">LATEST ACTIVITY</div>', unsafe_allow_html=True)
    with st.container(border=True):
        st.subheader("Recent transactions")
        st.caption("A quick look at your latest entries")
        if recent:
            display = pd.DataFrame(recent)[["date", "type", "category", "description", "amount"]]
            display["amount"] = display["amount"].map(money)
            display["date"] = pd.to_datetime(display["date"]).dt.strftime("%d %b %Y")
            st.dataframe(display, use_container_width=True, hide_index=True, column_config={"type": st.column_config.TextColumn("Type"), "date": st.column_config.TextColumn("Date"), "amount": st.column_config.TextColumn("Amount")})
        else:
            st.markdown('<div class="empty-card">No transactions recorded yet. Your first entry will appear here.</div>', unsafe_allow_html=True)

elif page == "Transactions":
    st.subheader("Record income or spending")
    with st.form("transaction_form", clear_on_submit=True, border=True):
        col1, col2, col3 = st.columns(3)
        trans_type = col1.selectbox("Type", ["expense", "income"])
        amount = col2.number_input("Amount (₹)", min_value=0.01, step=100.0, format="%.2f")
        trans_date = col3.date_input("Date", value=date.today())
        col4, col5 = st.columns(2)
        category = col4.text_input("Category", placeholder="e.g. Groceries, Salary")
        description = col5.text_input("Description", placeholder="Optional merchant or note")
        submitted = st.form_submit_button("Save transaction", type="primary")
    if submitted:
        if not category.strip():
            st.error("Please enter a category.")
        else:
            with connect_db() as db:
                db.execute("INSERT INTO transactions(date,type,amount,category,description) VALUES(?,?,?,?,?)", (trans_date.isoformat(), trans_type, amount, category.strip(), description.strip()))
            st.success("Transaction recorded.")
            st.rerun()
    st.subheader("All transactions")
    rows = read_transactions()
    if rows:
        csv_buffer = io.StringIO()
        writer = csv.writer(csv_buffer)
        writer.writerow(["date", "type", "amount", "category", "description"])
        writer.writerows([[r["date"], r["type"], r["amount"], r["category"], r["description"]] for r in rows])
        a, b = st.columns([1, 5])
        a.download_button("Download CSV for Excel", "\ufeff" + csv_buffer.getvalue(), "finances.csv", "text/csv")
        st.caption("Select the trash icon beside a transaction to delete it.")
        for transaction in rows:
            with st.container(border=True):
                detail_col, amount_col, delete_col = st.columns([5, 1.5, .6])
                detail_col.markdown(f"**{transaction['description'] or transaction['category']}**")
                detail_col.caption(f"{transaction['date']} · {transaction['type'].title()} · {transaction['category']}")
                prefix = "+" if transaction["type"] == "income" else "−"
                amount_col.markdown(f"<div style='text-align:right;padding-top:6px;font-weight:650'>{prefix}{money(transaction['amount'])}</div>", unsafe_allow_html=True)
                if delete_col.button("🗑", key=f"delete-transaction-{transaction['id']}", help="Delete this transaction"):
                    with connect_db() as db:
                        db.execute("DELETE FROM transactions WHERE id=?", (transaction["id"],))
                    st.rerun()
    else:
        st.info("This database is empty. Your first entry will show up here.")

elif page == "Groups":
    st.caption("1. Create a group.  2. Add each shared expense.  3. Use the balance to settle up.")
    with st.expander("Create a group", expanded=not bool(list_groups())):
        with st.form("create_group_form", clear_on_submit=True, border=True):
            group_name = st.text_input("Group name", placeholder="e.g. Goa trip, Apartment, Weekend dinner")
            member_cols = st.columns(2)
            your_name = member_cols[0].text_input("Your name", placeholder="e.g. Astha")
            friends_text = member_cols[1].text_input("Add people", placeholder="Names separated by commas")
            make_group = st.form_submit_button("Create group", type="primary")
        if make_group:
            participants = [name.strip() for name in friends_text.split(",") if name.strip()]
            names = [your_name.strip()] + participants if your_name.strip() else []
            unique_names = []
            seen_names = set()
            for name in names:
                if name.casefold() not in seen_names:
                    unique_names.append(name)
                    seen_names.add(name.casefold())
            if not group_name.strip() or not your_name.strip():
                st.error("Enter a group name and your name.")
            elif len(unique_names) < 2:
                st.error("Add at least one other person to make a shared group.")
            else:
                with connect_db() as db:
                    cursor = db.execute("INSERT INTO expense_groups(name) VALUES(?)", (group_name.strip(),))
                    group_id = cursor.lastrowid
                    for name in unique_names:
                        db.execute("INSERT INTO group_members(group_id,name,is_self) VALUES(?,?,?)",
                                   (group_id, name, int(name.casefold() == your_name.strip().casefold())))
                st.success("Group created.")
                st.rerun()

    groups = list_groups()
    if not groups:
        st.markdown('<div class="empty-card"><strong>Your shared space starts here</strong><br>Create a group for a trip, household, or regular hangout. Add people, log shared costs, and the app will work out who owes whom.</div>', unsafe_allow_html=True)
    else:
        group_labels = {group["id"]: group["name"] for group in groups}
        selected_group_id = st.selectbox("Choose a group", list(group_labels), format_func=lambda group_id: group_labels[group_id], key="shared_group_select")
        members, names_by_id, balances = group_balances(selected_group_id)
        suggestions = settlement_suggestions(balances, names_by_id)
        with connect_db() as db:
            total_group_spend = db.execute("SELECT COALESCE(SUM(amount),0) FROM shared_expenses WHERE group_id=?", (selected_group_id,)).fetchone()[0]
            expense_count = db.execute("SELECT COUNT(*) FROM shared_expenses WHERE group_id=?", (selected_group_id,)).fetchone()[0]
        stat_a, stat_b, stat_c = st.columns(3)
        stat_a.metric("Group spending", money(total_group_spend))
        stat_b.metric("Shared expenses", expense_count)
        stat_c.metric("People", len(members))
        st.caption("Your share of these expenses is included in your personal dashboard totals. Don’t enter the same shared cost again as a personal expense.")

        overview_tab, add_tab, settle_tab, activity_tab = st.tabs(["Balances", "Add expense", "Settle up", "History & people"])

        with overview_tab:
            st.markdown("#### Who owes what")
            st.caption("‘Owes’ means they need to pay the group. ‘Is owed’ means the group needs to pay them.")
            balance_cols = st.columns(min(3, max(1, len(members))))
            for index, member in enumerate(members):
                amount = balances[member["id"]]
                if amount > 0.005:
                    status = f"Others owe {money(amount)}"
                    color = "#355d99"
                elif amount < -0.005:
                    status = f"Owes group {money(abs(amount))}"
                    color = "#a3445e"
                else:
                    status = "all settled"
                    color = "#67636f"
                badge = " · you" if member["is_self"] else ""
                safe_name = escape(member["name"])
                balance_cols[index % len(balance_cols)].markdown(
                    f'<div class="person-balance"><span class="person-avatar">{escape(member["name"][:1].upper())}</span><div><strong>{safe_name}{badge}</strong><small style="color:{color}">{status}</small></div></div>',
                    unsafe_allow_html=True)
            if suggestions:
                st.markdown("#### Suggested settlements")
                st.caption("A short list of transfers that clears the group balance.")
                for transfer in suggestions:
                    st.markdown(f'<div class="settlement-row"><span><strong>{escape(transfer["from_name"])}</strong> pays <strong>{escape(transfer["to_name"])}</strong></span><b>{money(transfer["amount"])}</b></div>', unsafe_allow_html=True)
            else:
                st.success("Everyone is settled up in this group.")

        with add_tab:
            if len(members) < 2:
                st.info("Add at least two people to this group before splitting expenses.")
            else:
                st.markdown("#### Add a shared expense")
                expense_name = st.text_input("Description", placeholder="e.g. Dinner, hotel, groceries", key=f"expense-name-{selected_group_id}")
                expense_category = st.text_input("Category", placeholder="e.g. Food, Travel, Household", key=f"expense-category-{selected_group_id}")
                field_a, field_b = st.columns(2)
                expense_amount = field_a.number_input("Total bill (₹)", min_value=0.01, step=100.0, format="%.2f", key=f"shared-total-{selected_group_id}")
                payer_id = field_b.selectbox("Who paid the bill?", [member["id"] for member in members],
                                             format_func=lambda member_id: names_by_id[member_id], key=f"shared-payer-{selected_group_id}")
                expense_date = st.date_input("Date", value=date.today(), key=f"shared-date-{selected_group_id}")
                split_method = st.selectbox("How should it be split?", ["Equally", "Exact amounts", "Percentages", "By shares"], key=f"split-method-{selected_group_id}")
                method_help = {
                    "Equally": "Everyone pays the same amount. This is the simplest option.",
                    "Exact amounts": "Enter the rupee amount each person owes. They must add up to the bill.",
                    "Percentages": "Enter each person’s percentage. The percentages must add up to 100%.",
                    "By shares": "Give each person a share count, such as 2 shares and 1 share.",
                }
                st.caption(method_help[split_method])
                values = {}
                if split_method != "Equally":
                    st.markdown("**Each person’s part**")
                    split_cols = st.columns(min(2, len(members)))
                    for index, member in enumerate(members):
                        if split_method == "Percentages":
                            default = round(100 / len(members), 2)
                            values[member["id"]] = split_cols[index % len(split_cols)].number_input(
                                f"{member['name']} (%)", min_value=0.0, max_value=100.0, value=default,
                                step=1.0, key=f"split-value-{selected_group_id}-{split_method}-{member['id']}")
                        elif split_method == "By shares":
                            values[member["id"]] = split_cols[index % len(split_cols)].number_input(
                                f"{member['name']} (shares)", min_value=0.0, value=1.0, step=1.0,
                                key=f"split-value-{selected_group_id}-{split_method}-{member['id']}")
                        else:
                            values[member["id"]] = split_cols[index % len(split_cols)].number_input(
                                f"{member['name']} owes (₹)", min_value=0.0, step=50.0, format="%.2f",
                                key=f"split-value-{selected_group_id}-{split_method}-{member['id']}")
                try:
                    split_amounts = calculate_shares(expense_amount, members, split_method, values)
                except ValueError as error:
                    split_amounts = None
                    st.warning(str(error))
                if split_amounts:
                    preview = pd.DataFrame([{"Person": names_by_id[member_id], "Owes": money(share)} for member_id, share in split_amounts.items()])
                    st.markdown("**Who owes what for this bill**")
                    st.dataframe(preview, hide_index=True, use_container_width=True)
                if st.button("Add expense and update balances", type="primary", key=f"save-shared-expense-{selected_group_id}"):
                    if not expense_name.strip() or not expense_category.strip():
                        st.error("Enter a description and category first.")
                    elif not split_amounts:
                        st.error("Fix the split amounts before saving.")
                    else:
                        with connect_db() as db:
                            cursor = db.execute("""INSERT INTO shared_expenses
                                (group_id,description,date,amount,category,paid_by_member_id,split_method)
                                VALUES(?,?,?,?,?,?,?)""",
                                                (selected_group_id, expense_name.strip(), expense_date.isoformat(),
                                                 expense_amount, expense_category.strip(), payer_id, split_method))
                            expense_id = cursor.lastrowid
                            db.executemany("INSERT INTO expense_splits(expense_id,member_id,amount) VALUES(?,?,?)",
                                           [(expense_id, member_id, amount) for member_id, amount in split_amounts.items()])
                        st.success("Expense added. Group balances are updated.")
                        st.rerun()

        with settle_tab:
            if not suggestions:
                st.success("There’s nothing to settle right now.")
            else:
                suggested = suggestions[0]
                st.info(f"Suggested next payment: {suggested['from_name']} pays {suggested['to_name']} {money(suggested['amount'])}.")
                st.markdown("#### Record a payment after it happens")
                debtors = [member for member in members if balances[member["id"]] < -0.005]
                creditors = [member for member in members if balances[member["id"]] > 0.005]
                with st.form(f"settle-form-{selected_group_id}", border=True):
                    payer = st.selectbox("Person paying back", [member["id"] for member in debtors],
                                         format_func=lambda member_id: names_by_id[member_id], key=f"settle-from-{selected_group_id}")
                    receiver = st.selectbox("Person receiving payment", [member["id"] for member in creditors],
                                            format_func=lambda member_id: names_by_id[member_id], key=f"settle-to-{selected_group_id}")
                    max_payment = round(min(abs(balances[payer]), balances[receiver]), 2)
                    payment_amount = st.number_input("Amount paid (₹)", min_value=0.01, max_value=max(0.01, max_payment),
                                                     value=max(0.01, max_payment), step=50.0, format="%.2f", key=f"settle-amount-{selected_group_id}")
                    payment_date = st.date_input("Payment date", value=date.today(), key=f"settle-date-{selected_group_id}")
                    payment_note = st.text_input("Note", placeholder="Optional")
                    save_payment = st.form_submit_button("Record settlement", type="primary")
                if save_payment:
                    current_cap = round(min(abs(balances[payer]), balances[receiver]), 2)
                    if payer == receiver or payment_amount > current_cap + 0.005:
                        st.error("That payment is larger than the current amount owed between these balances.")
                    else:
                        with connect_db() as db:
                            db.execute("INSERT INTO settlements(group_id,from_member_id,to_member_id,amount,date,note) VALUES(?,?,?,?,?,?)",
                                       (selected_group_id, payer, receiver, payment_amount, payment_date.isoformat(), payment_note.strip()))
                        st.success("Settlement recorded.")
                        st.rerun()

        with activity_tab:
            st.markdown("#### Group members")
            member_labels = [f"{member['name']} · you" if member["is_self"] else member["name"] for member in members]
            st.write("  ·  ".join(member_labels))
            with st.form(f"add-member-form-{selected_group_id}", clear_on_submit=True, border=True):
                new_member = st.text_input("Add someone to this group", placeholder="Their name")
                add_member = st.form_submit_button("Add person")
            if add_member:
                normalized = new_member.strip()
                if not normalized:
                    st.error("Enter a name.")
                elif any(member["name"].casefold() == normalized.casefold() for member in members):
                    st.error("That person is already in this group.")
                else:
                    with connect_db() as db:
                        db.execute("INSERT INTO group_members(group_id,name) VALUES(?,?)", (selected_group_id, normalized))
                    st.rerun()

            st.markdown("#### Shared expense history")
            with connect_db() as db:
                history = db.execute("""SELECT e.id,e.date,e.description,e.category,e.amount,e.split_method,p.name AS paid_by,
                    (SELECT group_concat(m.name || ': ' || printf('%.2f',s.amount), ', ')
                     FROM expense_splits s JOIN group_members m ON m.id=s.member_id WHERE s.expense_id=e.id) AS split_details
                    FROM shared_expenses e JOIN group_members p ON p.id=e.paid_by_member_id
                    WHERE e.group_id=? ORDER BY e.date DESC,e.id DESC""", (selected_group_id,)).fetchall()
                payment_history = db.execute("""SELECT s.id,s.date,a.name AS payer,b.name AS receiver,s.amount,s.note
                    FROM settlements s JOIN group_members a ON a.id=s.from_member_id
                    JOIN group_members b ON b.id=s.to_member_id WHERE s.group_id=? ORDER BY s.date DESC,s.id DESC""", (selected_group_id,)).fetchall()
            if history:
                st.dataframe(pd.DataFrame([dict(row) for row in history]), use_container_width=True, hide_index=True,
                             column_config={"date": st.column_config.TextColumn("Date"), "description": st.column_config.TextColumn("Expense"), "category": st.column_config.TextColumn("Category"), "amount": st.column_config.NumberColumn("Amount", format="₹%.2f"), "split_method": st.column_config.TextColumn("Split"), "paid_by": st.column_config.TextColumn("Paid by"), "split_details": st.column_config.TextColumn("Shares")})
            else:
                st.caption("No shared expenses recorded yet.")
            if history:
                with st.expander("Correct a shared expense"):
                    expense_options = {f"{row['date']} · {row['description']} · {money(row['amount'])} (#{row['id']})": row["id"] for row in history}
                    chosen_expense = st.selectbox("Select expense to remove and re-enter", list(expense_options), key=f"remove-shared-expense-{selected_group_id}")
                    if st.button("Delete shared expense", key=f"confirm-delete-expense-{selected_group_id}"):
                        with connect_db() as db:
                            db.execute("DELETE FROM expense_splits WHERE expense_id=?", (expense_options[chosen_expense],))
                            db.execute("DELETE FROM shared_expenses WHERE id=?", (expense_options[chosen_expense],))
                        st.rerun()
            if payment_history:
                st.markdown("#### Settlements recorded")
                st.dataframe(pd.DataFrame([dict(row) for row in payment_history]), use_container_width=True, hide_index=True,
                             column_config={"date": st.column_config.TextColumn("Date"), "payer": st.column_config.TextColumn("Paid by"), "receiver": st.column_config.TextColumn("Paid to"), "amount": st.column_config.NumberColumn("Amount", format="₹%.2f"), "note": st.column_config.TextColumn("Note")})
                payment_options = {f"{row['date']} · {row['payer']} → {row['receiver']} · {money(row['amount'])} (#{row['id']})": row["id"] for row in payment_history}
                with st.expander("Remove a settlement"):
                    chosen_payment = st.selectbox("Select settlement", list(payment_options), key=f"remove-settlement-{selected_group_id}")
                    if st.button("Delete settlement", key=f"confirm-delete-settlement-{selected_group_id}"):
                        with connect_db() as db:
                            db.execute("DELETE FROM settlements WHERE id=?", (payment_options[chosen_payment],))
                        st.rerun()

elif page == "Recurring":
    st.subheader("Recurring transactions")
    st.caption("Set a schedule for regular income and bills. Nothing is added to your ledger until you confirm it.")
    with st.form("recurring_form", clear_on_submit=True, border=True):
        st.markdown("#### Create a schedule")
        name = st.text_input("Schedule name", placeholder="e.g. Monthly rent, Salary, Internet")
        col1, col2, col3 = st.columns(3)
        trans_type = col1.selectbox("Type", ["expense", "income"], key="recurring_type")
        amount = col2.number_input("Amount (₹)", min_value=0.01, step=100.0, format="%.2f", key="recurring_amount")
        frequency = col3.selectbox("Repeats", ["Monthly", "Weekly", "Yearly"])
        col4, col5 = st.columns(2)
        category_name = col4.text_input("Category", placeholder="e.g. Housing, Salary", key="recurring_category")
        first_due = col5.date_input("Next due date", value=date.today(), key="recurring_first_due")
        description = st.text_input("Transaction note", placeholder="Optional detail to add to the ledger", key="recurring_description")
        create_rule = st.form_submit_button("＋  Save recurring schedule", type="primary")
    if create_rule:
        if not name.strip() or not category_name.strip():
            st.error("Add a schedule name and category.")
        else:
            with connect_db() as db:
                db.execute("""INSERT INTO recurring_rules
                    (name,type,amount,category,description,frequency,next_due,schedule_day)
                    VALUES(?,?,?,?,?,?,?,?)""",
                           (name.strip(), trans_type, amount, category_name.strip(), description.strip(), frequency,
                            first_due.isoformat(), first_due.day))
            st.success("Recurring schedule saved.")
            st.rerun()

    st.markdown('<div class="section-label">YOUR SCHEDULES</div>', unsafe_allow_html=True)
    rules = recurring_rules()
    if not rules:
        st.markdown('<div class="empty-card"><strong>No recurring schedules yet</strong><br>Add regular pay, rent, bills, or subscriptions above. You’ll be able to review each occurrence before it enters your ledger.</div>', unsafe_allow_html=True)
    else:
        for rule in rules:
            due_date = date.fromisoformat(rule["next_due"])
            due_now = bool(rule["active"] and due_date <= date.today())
            overdue_days = (date.today() - due_date).days if due_now else 0
            with st.container(border=True):
                detail, amount_col = st.columns([3, 1])
                with detail:
                    st.markdown(f"### {rule['name']}")
                    kind = "Income" if rule["type"] == "income" else "Expense"
                    st.caption(f"{kind} · {rule['category']} · {rule['frequency'].lower()}")
                with amount_col:
                    st.markdown(f"<div style='text-align:right;font-size:1.15rem;font-weight:700;color:#211d36;padding-top:8px'>{money(rule['amount'])}</div>", unsafe_allow_html=True)
                if not rule["active"]:
                    st.info("Paused")
                elif due_now and overdue_days:
                    st.warning(f"Due {due_date.strftime('%d %b %Y')} · {overdue_days} day{'s' if overdue_days != 1 else ''} overdue")
                elif due_now:
                    st.success(f"Due today · {due_date.strftime('%d %b %Y')}")
                else:
                    st.write(f"Next occurrence: **{due_date.strftime('%d %b %Y')}**")
                if rule["description"]:
                    st.caption(rule["description"])
                action_cols = st.columns([1.5, 1.2, 1, 1])
                if action_cols[0].button("Log this occurrence", key=f"log-recurring-{rule['id']}", type="primary", disabled=not due_now):
                    with connect_db() as db:
                        db.execute("BEGIN IMMEDIATE")
                        current = db.execute("SELECT * FROM recurring_rules WHERE id=? AND active=1", (rule["id"],)).fetchone()
                        if current and current["next_due"] <= date.today().isoformat():
                            db.execute("""INSERT OR IGNORE INTO transactions
                                (date,type,amount,category,description,recurring_rule_id)
                                VALUES(?,?,?,?,?,?)""",
                                       (current["next_due"], current["type"], current["amount"], current["category"],
                                        current["description"] or current["name"], current["id"]))
                            next_due = advance_due(current["next_due"], current["frequency"], current["schedule_day"])
                            db.execute("UPDATE recurring_rules SET next_due=? WHERE id=?", (next_due, current["id"]))
                    st.success("Occurrence added to your transactions.")
                    st.rerun()
                if action_cols[1].button("Skip occurrence", key=f"skip-recurring-{rule['id']}", disabled=not due_now):
                    with connect_db() as db:
                        current = db.execute("SELECT * FROM recurring_rules WHERE id=? AND active=1", (rule["id"],)).fetchone()
                        if current and current["next_due"] <= date.today().isoformat():
                            next_due = advance_due(current["next_due"], current["frequency"], current["schedule_day"])
                            db.execute("UPDATE recurring_rules SET next_due=? WHERE id=?", (next_due, current["id"]))
                    st.rerun()
                if action_cols[2].button("Resume" if not rule["active"] else "Pause", key=f"toggle-recurring-{rule['id']}"):
                    with connect_db() as db:
                        db.execute("UPDATE recurring_rules SET active=? WHERE id=?", (1 if not rule["active"] else 0, rule["id"]))
                    st.rerun()
                if action_cols[3].button("Delete", key=f"delete-recurring-{rule['id']}"):
                    with connect_db() as db:
                        db.execute("DELETE FROM recurring_rules WHERE id=?", (rule["id"],))
                    st.rerun()

elif page == "Budgets":
    st.subheader("Monthly category budgets")
    with st.form("budget_form", clear_on_submit=True, border=True):
        category_name = st.text_input("Category", placeholder="e.g. Dining")
        limit_amount = st.number_input("Monthly limit (₹)", min_value=0.01, step=500.0, format="%.2f")
        save_budget = st.form_submit_button("Save budget", type="primary")
    if save_budget:
        if not category_name.strip():
            st.error("Please enter a category.")
        else:
            with connect_db() as db:
                db.execute("INSERT INTO budgets(category,monthly_limit) VALUES(?,?) ON CONFLICT(category) DO UPDATE SET monthly_limit=excluded.monthly_limit", (category_name.strip(), limit_amount))
            st.success("Budget saved.")
            st.rerun()
    if budgets:
        spent_by_category = dict(zip(categories["category"], categories["total"])) if not categories.empty else {}
        for budget in budgets:
            spent = spent_by_category.get(budget["category"], 0)
            st.write(f"**{budget['category']}** &nbsp; {money(spent)} / {money(budget['monthly_limit'])}")
            st.progress(min(1.0, spent / budget["monthly_limit"]))
            if spent > budget["monthly_limit"]:
                st.warning(f"Over budget by {money(spent-budget['monthly_limit'])}.")
            if st.button(f"Remove {budget['category']} budget", key=f"budget-{budget['id']}"):
                with connect_db() as db:
                    db.execute("DELETE FROM budgets WHERE id=?", (budget["id"],))
                st.rerun()
    else:
        st.caption("Set a limit for a spending category to start tracking your budget.")

elif page == "Goals":
    st.subheader("Set a savings target")
    st.caption("Use a planned contribution, or leave it at zero to estimate from your recent recorded monthly surplus.")
    with st.form("goal_form", clear_on_submit=True, border=True):
        name = st.text_input("Goal name", placeholder="e.g. Emergency fund")
        col1, col2 = st.columns(2)
        target = col1.number_input("Target amount (₹)", min_value=0.01, step=1000.0, format="%.2f")
        saved = col2.number_input("Already saved (₹)", min_value=0.0, step=500.0, format="%.2f")
        contribution = st.number_input("Planned monthly contribution (₹)", min_value=0.0, step=500.0, format="%.2f", help="Leave at zero to use the average recorded income minus expenses across up to the last three months.")
        create_goal = st.form_submit_button("Add savings goal", type="primary")
    if create_goal:
        if not name.strip():
            st.error("Please give your goal a name.")
        else:
            with connect_db() as db:
                db.execute("INSERT INTO goals(name,target,saved,monthly_contribution) VALUES(?,?,?,?)", (name.strip(), target, saved, contribution))
            st.success("Savings goal added.")
            st.rerun()
    if goals:
        st.divider()
        for goal in goals:
            remaining = max(goal["target"] - goal["saved"], 0)
            monthly = goal["monthly_contribution"] or avg_surplus
            months = ceil(remaining / monthly) if remaining and monthly > 0 else 0
            with st.container(border=True):
                st.write(f"### {goal['name']}")
                st.progress(min(1.0, goal["saved"] / goal["target"]))
                st.caption(f"{money(goal['saved'])} saved · {money(remaining)} left of {money(goal['target'])}")
                if not remaining:
                    st.success("Goal reached!")
                elif months:
                    basis = "recent average surplus" if not goal["monthly_contribution"] else "planned contribution"
                    st.info(f"Estimated completion: **{add_months(months)}** (about {months} months at {money(monthly)}/month, based on {basis}).")
                else:
                    st.caption("Add income and expenses or set a planned contribution to estimate completion.")
                if st.button("Delete goal", key=f"goal-{goal['id']}"):
                    with connect_db() as db:
                        db.execute("DELETE FROM goals WHERE id=?", (goal["id"],))
                    st.rerun()

