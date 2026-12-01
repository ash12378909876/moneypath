# Moneypath

Moneypath is a local personal finance tracker built with Streamlit, Python, and SQLite. It keeps data in a SQLite file on the computer running the app and does not require an account.

## Features

- Track dated income and expenses, with category and description.
- Review monthly totals, category spending, trends, and recent transactions.
- Create monthly category budgets and savings goals.
- Track recurring income and expenses, with a review before each item enters the ledger.
- Split group expenses equally, by exact amount, percentage, or shares; review balances and record settlements.
- Export transactions to CSV.
- Switch between light and dark themes.

## Run locally

You need Python 3.10 or newer. From the project directory, run:

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m streamlit run app.py
```

On Windows PowerShell, activate the environment with `.venv\\Scripts\\Activate.ps1` instead. Streamlit will show the local address to open in your browser, usually http://localhost:8501.

## Your data

By default, the app creates `finance.db` beside `app.py`. Git ignores this file and SQLite's temporary journal files so personal records are not committed by accident. Back up the database file somewhere private.

To store the database elsewhere, set `MONEYPATH_DB_PATH` before starting Streamlit:

```sh
export MONEYPATH_DB_PATH="$HOME/Documents/moneypath/finance.db"
python -m streamlit run app.py
```

The app is designed for local use. It has no login or access controls, so do not expose it to the public internet or use it as a hosted multi-user service. Shared expense groups are stored in the same local database and do not sync between devices.

## Notes

Amounts are entered as positive values; the transaction type identifies income or expense. Currency display defaults to Indian rupees (₹). Savings completion dates are estimates based on the planned contribution or recent recorded surplus; they are not guarantees.
