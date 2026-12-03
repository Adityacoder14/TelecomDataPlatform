# Telecom Management System - application guide

The operational web app that is the **source system** of the [Telecom Data Platform](../README.md). A full-stack telecom administration dashboard.

| Part      | Technology                                   | Folder      |
|-----------|----------------------------------------------|-------------|
| Database  | Microsoft SQL Server (`TelecomManagementSystem`) | —       |
| Backend   | Python, FastAPI, SQLAlchemy, pyodbc          | `backend/`  |
| Frontend  | HTML, CSS, vanilla JavaScript                | `frontend/` |
| AI        | scikit-learn (runs locally, free, no GPU)    | `backend/ai/` |
| Tests     | pytest (runs on a temporary SQLite copy)     | `backend/tests/` |

---

## How to run (every day)

**1. SQL Server must be running** (Windows Services → `SQL Server (MSSQLSERVER)` → Running).

**2. Start the backend** — open a terminal in VS Code (Ctrl+`):

```powershell
cd backend
.\venv\Scripts\Activate.ps1
python -m uvicorn main:app --host 127.0.0.1 --port 8001 --reload
```

Keep this terminal open. `--reload` restarts the server automatically when `main.py` is saved.

**3. Open the frontend** — click **Go Live** in the VS Code status bar
(or right-click `frontend/index.html` → **Open with Live Server**).
Press **Ctrl+F5** once after updating files.

**4. Log in.** The very first time, the page asks you to **create the administrator account**
(choose your own username and password — there is no default password).

### Check that everything works

| URL | Expected |
|-----|----------|
| http://127.0.0.1:8001/health | `"database":"connected"` |
| http://127.0.0.1:8001/docs | Interactive list of all API endpoints |
| http://127.0.0.1:5500/ | Login page, then the dashboard with green **API Connected** |

### After updating: install new packages

```powershell
cd backend
.\venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

### First-time setup (only if `backend/venv` does not exist)

```powershell
cd backend
python -m venv venv
.\venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

### Run with Docker or deploy to AWS

See **[DEPLOYMENT.md](DEPLOYMENT.md)**: Docker on your laptop (free, `docker compose up --build`,
then http://localhost:8080) and AWS options with monthly costs.

---

## Logins and roles

| Role | Can do |
|------|--------|
| **Admin** | Everything: all pages below, plus **Users & Logins** (create logins, reset passwords, delete logins) |
| **Customer** | Only their own data: **My Account**, My SIM Cards (with Recharge button), Plans (view), My Recharges, My Bills (Pay), My Payments, My Tickets (raise a ticket) |

**Give a customer a login:** log in as admin → **Users & Logins** → **+ Add User** → Role *Customer* →
pick the customer → choose a username and a starting password → give it to them privately.
Each customer can have one login. Everyone can change their own password (top right).

**Forgot password:** an admin resets it on the Users & Logins page.

How it is protected:
- Passwords are stored only as salted **PBKDF2-SHA256** hashes (never the real password).
- After login the API gives the browser a **signed token** valid for 8 hours; every request sends it.
- Every API endpoint checks the token and the role. Customers can only reach `/me/...` endpoints,
  and their customer ID comes from the token, so they cannot see other customers' data.
- 5 wrong passwords lock that username for 5 minutes.
- The token-signing key is created once in `backend/.secret_key` (or set a `SECRET_KEY`
  environment variable). Never share or commit this file — it is in `.gitignore`.

The login accounts live in a **new `Users` table**. The API creates it automatically on start;
`sql/create_users_table.sql` shows exactly what it creates. No existing table is changed.

---

## AI features

All AI runs **on your own computer** with scikit-learn — no paid API, no GPU, no data leaves the machine.
Open **AI Assistant** in the menu (admins and customers), or **✨ AI Assist** on any support ticket (admins).

| Feature | Who | How it works |
|---------|-----|--------------|
| **Ticket category** | Admin (Tickets page, "AI Category" column) | Machine learning: TF-IDF text features + Logistic Regression, 6 categories: Network, Billing, Recharge, SIM & Activation, Plan Change, Account & Other |
| **Suggested priority** | Admin (✨ AI Assist) | Clear rules, e.g. "no signal", "charged twice", "stolen" → High; questions like "which plan" → Low. Shows the reason. One click applies it. |
| **Draft reply** | Admin (✨ AI Assist) | A reply template for the category, filled with the customer's **real** bills, SIMs, recharges and plans from the database. Always read and edit before sending. |
| **Ask a question** | Admin: business questions · Customer: own account | The question is matched to one of a fixed set of question types by text similarity; that type runs a pre-written calculation. **The AI never writes SQL** and never changes data. Unrelated questions are refused. |
| **Plan recommender** | Admin and customer | Transparent scoring (out of 100) of the real plans: data 35, calls 20, SMS 15, price vs budget 30, minus 40 for the wrong plan type. Shows reasons and warnings; marks "Best value" and the customer's current plan. |
| **Churn risk** | Admin (Churn Risk page) | Rule-based score 0–100 per customer from warning signs (falling data use, silent SIM, suspended SIMs, overdue bills, open High tickets, many tickets, no prepaid recharge, low use of an expensive plan). Every point shows its reason and a suggested action. See "Data usage and churn risk" below. |

### Honest evaluation of the ticket classifier

There are too few real tickets in the database to train on, so the model learns from
`backend/ai/ticket_examples.csv`: **150 hand-written example tickets (25 per category)**.

```powershell
cd backend
python -m ai.evaluate_ticket_model
```

5-fold stratified cross-validation (every example is tested by a model that did not see it):

| Category | Precision | Recall | F1 |
|---|---|---|---|
| Network | 0.88 | 0.88 | 0.88 |
| Billing | 0.96 | 0.88 | 0.92 |
| Recharge | 0.96 | 0.92 | 0.94 |
| SIM & Activation | 0.92 | 0.92 | 0.92 |
| Plan Change | 0.86 | 0.96 | 0.91 |
| Account & Other | 0.72 | 0.72 | 0.72 |
| **Overall accuracy** | | | **88.0% (132/150)** |

**Limitation (state this in any report):** these numbers show how well the model separates
hand-written examples. They are **not** a measure of accuracy on real customer tickets.
To measure that, label real tickets, add them to `ticket_examples.csv`, and run the script again.
"Account & Other" is the weakest category because it is a mix of unrelated requests.

**Churn is a rule-based score, not a trained model.** The database has no record of which
customers actually left, so a churn model could not be trained or its accuracy measured honestly.
The rules are the warning signs telecom companies commonly watch (details below).

If scikit-learn is not installed, everything else still works and the AI pages explain what to install.

---

## Data usage and churn risk

A new table, **DataUsage**, stores one row per SIM card per day: data used (MB), call minutes and SMS
(like the daily usage summary an operator builds from call records). The API creates it automatically
on start; `sql/create_usage_table.sql` shows exactly what it creates. No existing table is changed.

**Data Usage page** (admin; customers see **My Usage** for their own SIMs only):
- Totals for the last 30 days, a daily data-use chart (hover a day for its values)
- Per SIM: data, minutes and SMS used vs the plan allowance, and the change vs the 30 days before
- Daily records, with **+ Record Usage** (one record per SIM per day; no future dates or dates before activation)
- **Generate sample data** adds realistic usage for the last 60 days, marked as samples (`Source = 'Demo'`).
  **Remove sample data** deletes only those rows. Remove them before recording real usage.

**Churn Risk page** (admin only). Each warning sign adds points, capped at 100:

| Warning sign | Points |
|---|---|
| No active SIM left (all suspended / inactive) | 25 |
| Some SIM cards suspended or inactive | 10 |
| Data use fell 60%+ (last 30 days vs the 30 before) | 25 |
| Data use fell 30–60% | 12 |
| Active SIM with no usage for 14+ days | 15 |
| Uses under 20% of the plan's data (suggests a cheaper plan that still fits, if one exists) | 8 |
| Overdue bill | 20 |
| Open High-priority ticket | 15 |
| 3+ tickets in the last 90 days | 10 |
| Prepaid SIM not recharged for 35+ days | 10 |

Levels: **60+ High, 30–59 Medium, under 30 Low**. Usage signs only count when usage is recorded.
Customers without a SIM card are not scored. The rules are in `backend/ai/churn_risk.py`.

**Limitation (state this in any report):** these weights are chosen by hand, not learned from data.
To check them, record which customers actually leave; then the score can be compared with what
really happened, or a model can be trained on it.

The AI Assistant also answers "Which customers might leave?", "Top data users", "Whose usage dropped?"
and, for customers, "How much data have I used?".

---

## Features

| Page | What you can do |
|------|-----------------|
| Dashboard | 8 live KPIs, recent customers, live API/database status |
| Customers | Add, edit, delete (blocked if the customer has SIMs, bills or tickets), search |
| SIM Cards | Add (pick customer + plan), change customer/plan/status, delete (blocked if it has recharges or bills) |
| Plans | Add, edit, delete (blocked if any SIM uses the plan); shows how many SIMs use each plan |
| Recharges | New recharge for **active** SIMs (amount pre-filled from the plan price); history |
| Bills | New bill (SQL Server adds 18% GST), paid/balance per bill, **Pay** button, mark overdue bills |
| Payments | Record full or partial payments; overpayment is refused; bill turns **Paid** automatically |
| Support Tickets | New ticket, change status/priority; hover the subject to read the description |
| Data Usage | Daily usage per SIM, chart, usage vs plan, record usage, sample data on/off |
| Churn Risk | Customers ranked by risk with reasons and suggested actions; filter by level |

Every table has a search box. Money records (recharges, payments) are not edited or
deleted from the dashboard, so the history stays trustworthy.

---

## Business rules enforced by the API

- Phone must be 10 digits and unique; email must be valid and unique (HTTP 409 on duplicates).
- Allowed values match the database CHECK constraints:
  - SIM status: Active, Suspended, Inactive
  - Plan type: Prepaid, Postpaid
  - Payment mode: UPI, Card, Cash, NetBanking
  - Bill status: Paid, Unpaid, Overdue
  - Ticket status: Open, In Progress, Resolved, Closed · Priority: Low, Medium, High
- `GSTAmount` and `TotalAmount` are **computed columns** — the API only ever writes `BaseAmount`.
- A bill's SIM must belong to the bill's customer; due date cannot be before the bill date.
- A payment cannot exceed the bill's remaining balance; when the balance reaches 0 the bill becomes Paid.
- "Open tickets" on the dashboard = Open + In Progress.
- Database errors are returned as short JSON messages (no raw SQL errors in the browser).

---

## API endpoints

Everything except `/`, `/health`, `/auth/status`, `/auth/setup` and `/auth/login` needs a login.
To try endpoints in http://127.0.0.1:8001/docs: call `POST /auth/login`, copy the `token`,
click **Authorize** and paste it.

| Method | Endpoint | Purpose |
|--------|----------|---------|
| GET | `/health` | API + database status |
| GET | `/auth/status` | Does the first admin still need to be created? |
| POST | `/auth/setup` | Create the first admin (only works when there are no users) |
| POST | `/auth/login` | Log in → token |
| GET | `/auth/me` | Who am I? |
| POST | `/auth/change-password` | Change my own password |
| GET, POST | `/users` | List / create logins (admin) |
| PUT | `/users/{id}/password` | Reset a password (admin) |
| DELETE | `/users/{id}` | Delete a login (admin) |
| GET | `/ai/status` | Is AI available? Example questions |
| POST | `/ai/tickets/classify` | Category + suggested priority for any ticket text |
| GET | `/ai/tickets/{id}/assist` | Category, priority, key words and a drafted reply (admin) |
| POST | `/ai/recommend-plans` | Ranked plans for given data / minutes / SMS / budget / type |
| POST | `/ai/ask` | Answer a question (admin: business; customer: own account) |
| GET | `/me/profile`, `/me/simcards`, `/me/recharges`, `/me/bills`, `/me/payments`, `/me/supporttickets` | Customer's own data |
| POST | `/me/recharges`, `/me/payments`, `/me/supporttickets` | Customer recharges own SIM, pays own bill, raises a ticket |
| GET | `/dashboard/summary` | KPI numbers |
| GET, POST | `/usage` | List daily usage (`?sim_id=`, `?days=`) / record one day for a SIM (admin) |
| DELETE | `/usage/{id}` | Delete a usage record (admin) |
| GET | `/usage/summary` | Per-SIM usage vs plan and vs the 30 days before, daily totals (admin) |
| POST, DELETE | `/usage/demo` | Add / remove sample usage (admin) |
| GET | `/churn-risk` | Churn-risk score, reasons and actions for every customer (admin) |
| GET | `/me/usage` | Customer's own usage |
| GET, POST | `/customers` | List / add customers |
| GET, PUT, DELETE | `/customers/{id}` | View / edit / delete a customer |
| GET, POST | `/plans` | List / add plans |
| PUT, DELETE | `/plans/{id}` | Edit / delete a plan |
| GET, POST | `/simcards` | List / add SIM cards |
| PUT, DELETE | `/simcards/{id}` | Edit / delete a SIM card |
| GET, POST | `/recharges` | List / add recharges |
| GET, POST | `/bills` | List / add bills |
| POST | `/bills/update-overdue` | Mark past-due unpaid bills as Overdue |
| GET, POST | `/payments` | List / record payments |
| GET, POST | `/supporttickets` | List / add tickets |
| PUT | `/supporttickets/{id}` | Change ticket status and priority |

---

## Automated tests

The tests check login, roles, passwords, the business rules, usage records and the churn score. They use a temporary
SQLite database, so **your SQL Server data is never touched**.

```powershell
cd backend
.\venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
python -m pytest
```

Expected: `47 passed`.

---

## Troubleshooting

| Problem | Fix |
|---------|-----|
| Dashboard shows **API Offline** | Uvicorn is not running — start it (step 2). Open the page via Live Server, not `file:///`. |
| Dashboard shows **Database Unavailable** | Start SQL Server; read the error printed in the Uvicorn terminal. |
| `running scripts is disabled` | Run `.\venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8001` |
| Port 8001 already in use | `netstat -ano \| findstr :8001` then `Stop-Process -Id <PID>` |
| Page looks old after updating files | Press Ctrl+F5 |
| "Wrong username or password" for the admin | Check Caps Lock. If it is truly lost, see below. |
| "Too many wrong passwords" | Wait 5 minutes, or restart Uvicorn. |
| Logged out unexpectedly | Logins last 8 hours, and restarting with a new `.secret_key` ends all sessions. |

**Lost the only admin password?** In SSMS run `DELETE FROM dbo.Users WHERE Role = 'Admin';`
(this deletes only login accounts, no customer data). If no users remain, the login page
offers to create a new administrator.

## Configuration

`backend/database.py` uses Windows Authentication to `localhost`. To use a different database
without editing code, set an environment variable named `DATABASE_URL` before starting Uvicorn.
