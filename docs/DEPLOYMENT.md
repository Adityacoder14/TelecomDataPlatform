# Deployment Guide — Docker and AWS

Three ways to run the Telecom Management System:

| | Where | Cost | Who can open it |
|---|---|---|---|
| **Development** | Laptop: Uvicorn + Live Server (as now) | Free | Only you |
| **Docker** | Laptop: two containers (website + API) | Free | Only you (or your Wi-Fi network) |
| **AWS** | Amazon's cloud | Paid — see options below | Anyone with the link |

The database is always your **existing** SQL Server data. Nothing is recreated or deleted.

---

## Part 1 — Run with Docker on your laptop (free)

### What runs where

```
Browser ──► http://localhost:8080
              │
     ┌────────┴─────────┐
     │ frontend (nginx) │  website files
     │  /api/... ───────┼──► backend (FastAPI) ──► SQL Server on your Windows PC
     └──────────────────┘                          (host.docker.internal:1433)
```

The website and the API share one address, so no CORS setup is needed.

### Why a SQL Server login is needed

Your SQL Server uses **Windows Authentication**. The backend container runs **Linux**,
which cannot use Windows Authentication. So the container logs in with a SQL Server
username and password instead. `sql/create_app_login.sql` creates a login called `tms_app`
that can only read and write data in `TelecomManagementSystem` — nothing else.

### One-time setup

**1. Install Docker Desktop** — https://www.docker.com/products/docker-desktop/
(free for personal and education use; it uses WSL 2 and asks to restart Windows).
Check it works: open PowerShell and run `docker --version`.

**2. Allow SQL Server logins (Mixed Mode)**
SSMS → right-click your server → **Properties** → **Security** →
select **SQL Server and Windows Authentication mode** → OK.

**3. Turn on TCP/IP** (containers connect over the network)
Start menu → **SQL Server Configuration Manager** → *SQL Server Network Configuration* →
*Protocols for MSSQLSERVER* → right-click **TCP/IP** → **Enable**.

**4. Restart SQL Server** — Win+R → `services.msc` → **SQL Server (MSSQLSERVER)** → **Restart**.

**5. Create the app login** — open `sql/create_app_login.sql` in SSMS, replace
`CHANGE_THIS_PASSWORD` with a strong password, and press **Execute**.

**6. Create the `.env` file** in the project folder (next to `docker-compose.yml`):

```powershell
Copy-Item .env.example .env
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Open `.env` and set:
- `DATABASE_URL` → replace `CHANGE_THIS_PASSWORD` with the same password as step 5
  (if it contains `@ : / ? # & %`, encode them as shown in the file)
- `SECRET_KEY` → paste the random value printed above

`.env` holds passwords: never share it or upload it anywhere (it is in `.gitignore`).

### Start

From the project folder (the one with `docker-compose.yml`):

```powershell
docker compose up --build
```

The first build downloads Python, nginx and the SQL Server driver (a few minutes).
Then open **http://localhost:8080** and log in with your usual accounts.
API documentation: **http://localhost:8080/api/docs**.

| Task | Command |
|---|---|
| Start in the background | `docker compose up -d --build` |
| See the API's messages | `docker compose logs -f backend` |
| Stop | `docker compose down` (or Ctrl+C) |
| Rebuild after code changes | `docker compose up --build` |

Your normal development setup (Uvicorn on 8001 + Live Server) keeps working; Docker uses port 8080.

### Troubleshooting

| You see | Fix |
|---|---|
| `required variable SECRET_KEY is missing` | The `.env` file is missing or not next to `docker-compose.yml` (step 6). |
| Dashboard says **Database Unavailable** | Run `docker compose logs backend` and read the database error. Check steps 2–4. |
| `Login failed for user 'tms_app'` | Wrong password in `.env`, or Mixed Mode not enabled / SQL Server not restarted. |
| `Login timeout expired` / cannot connect | TCP/IP not enabled, or Windows Firewall blocks Docker. Run PowerShell **as administrator**: `New-NetFirewallRule -DisplayName "SQL Server for Docker" -Direction Inbound -Protocol TCP -LocalPort 1433 -RemoteAddress 172.16.0.0/12,192.168.65.0/24 -Action Allow` (only Docker's internal addresses are allowed, not the internet). |
| Port 8080 already in use | In `docker-compose.yml` change `"8080:80"` to e.g. `"8090:80"`. |

---

## Part 2 — AWS options and costs

Prices checked October 2026 (US dollars, plus taxes). AWS bills by the hour, so
**deleting the resources after a demo stops the charges**. Always set an
**AWS Budgets** alert (e.g. $5) before creating anything.

| Option | What you get | Monthly cost | Good for |
|---|---|---|---|
| **A. Docker on laptop** | Part 1 above | **$0** | Development, viva/presentation from your laptop |
| **B. Lightsail all-in-one** | One Lightsail Linux server (4 GB RAM) running the two app containers **and** SQL Server 2022 Express in a container (Express licence is free). Data copied over with a database backup. | **$24/month** (no free trial at this size) | A public link for a few weeks for evaluation; delete afterwards |
| **C. Lightsail + RDS** | App containers on a Lightsail 2 GB server; database on **Amazon RDS for SQL Server Express** (managed, automatic backups) | Lightsail **$12** (free for the first 3 months) + RDS db.t3.micro in Mumbai about **$21** + storage (20 GB ≈ $2.60) → about **$24/month** in months 1–3, **$36/month** after | The most "professional" setup for a portfolio |

Why not the cheapest $5–$12 server for everything? SQL Server on Linux needs at least
2 GB of memory for itself, so it doesn't fit alongside the app on a 2 GB server.

### Credits for new AWS accounts

Accounts created after 15 July 2025 start with **$100 in credits**, plus up to **$100 more**
for completing five onboarding tasks (max $200), usable for up to 6 months.
- **Free plan:** only selected services; the account **closes after 6 months or when credits
  run out**, and data is deleted 90 days later.
- **Paid plan:** all services; normal billing starts when credits run out.

Check in the AWS console whether Lightsail and RDS for SQL Server are covered by your plan
before relying on the credits.

### What deployment involves (for option B or C)

1. Create an AWS account and a $5 budget alert.
2. Back up the database in SSMS (**Tasks → Back Up…** → `.bak` file).
3. Create the server (and the RDS database for option C) in the Mumbai region.
4. Restore the backup into the cloud SQL Server.
5. Copy the project to the server, create `.env` with the cloud database address, run
   `docker compose up -d --build`.
6. Open port 80 (and 443 for HTTPS) in the Lightsail firewall; keep 1433 closed to the internet.
7. Optional: a domain name and a free HTTPS certificate (Let's Encrypt).

### Sources

- [Amazon Lightsail pricing guide (cloudburn.io)](https://cloudburn.io/blog/amazon-lightsail-pricing)
- [AWS Lightsail pricing breakdown (kuberns.com)](https://kuberns.com/blogs/aws-lightsail-pricing-your-comprehensive-guide/)
- [AWS RDS pricing 2026 — SQL Server Express (bminfotrade.com)](https://bminfotrade.com/blog/cloud-computing/aws-rds-pricing-2026-mysql-postgresql-and-sql-server-costs)
- [Amazon RDS for SQL Server pricing (AWS)](https://aws.amazon.com/rds/sqlserver/pricing)
- [AWS Free Tier explained 2026 (Rackspace Spot)](https://spot.rackspace.com/blog/aws-free-tier)

Prices change — confirm in the [AWS Pricing Calculator](https://calculator.aws) before deploying.
