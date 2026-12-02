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

  <img width="1469" height="831" alt="Screenshot 2026-12-02 at 6 29 23 AM" src="https://github.com/user-attachments/assets/cd6ca1d6-aef4-4790-b4df-59933f8b9146" />
<img width="1469" height="831" alt="Screenshot 2026-12-02 at 6 29 54 AM" src="https://github.com/user-attachments/assets/fb3d0109-fd23-4fdd-9b48-efd31d1ab1a8" />
<img width="1469" height="831" alt="Screenshot 2026-12-02 at 6 30 23 AM" src="https://github.com/user-attachments/assets/e3024eee-7248-4683-9ed2-d5e9f8183372" />
<img width="1469" height="831" alt="Screenshot 2026-12-02 at 6 30 45 AM" src="https://github.com/user-attachments/assets/9731f7e9-0870-403e-973d-a55297d2cf84" />
<img width="1469" height="831" alt="Screenshot 2026-12-02 at 6 31 03 AM" src="https://github.com/user-attachments/assets/8ad7c782-ca15-43d0-a247-d3c3f0134ab1" />
<img width="1469" height="831" alt="Screenshot 2026-12-02 at 6 31 17 AM" src="https://github.com/user-attachments/assets/3eb81cc2-a9ed-4875-bfa0-c940763fb8e3" />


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
