"""Data usage records, sample data, usage summaries and the churn-risk score."""

from datetime import date, timedelta

from ai import churn_risk


def day(days_ago: int) -> str:
    return (date.today() - timedelta(days=days_ago)).isoformat()


def add_usage(client, headers, sim_id, days_ago, mb, minutes=10, sms=1):
    response = client.post("/usage", json={
        "SIMID": sim_id, "UsageDate": day(days_ago), "DataUsedMB": mb, "VoiceMinutes": minutes, "SMSCount": sms
    }, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["UsageID"]


def scored(report, customer_id):
    return next(c for c in report["customers"] if c["CustomerID"] == customer_id)


# ---------------- recording usage ----------------

def test_usage_validation(client, admin_headers):
    good = {"SIMID": 1, "UsageDate": day(1), "DataUsedMB": 500, "VoiceMinutes": 30, "SMSCount": 2}

    assert client.post("/usage", json={**good, "UsageDate": day(-1)}, headers=admin_headers).status_code == 400      # future
    assert client.post("/usage", json={**good, "UsageDate": "2025-01-01"}, headers=admin_headers).status_code == 400 # before activation
    assert client.post("/usage", json={**good, "UsageDate": "20-10-2026"}, headers=admin_headers).status_code == 400 # bad format
    assert client.post("/usage", json={**good, "DataUsedMB": -1}, headers=admin_headers).status_code == 400
    assert client.post("/usage", json={**good, "VoiceMinutes": 2000}, headers=admin_headers).status_code == 400      # > 24 hours
    assert client.post("/usage", json={**good, "SIMID": 99}, headers=admin_headers).status_code == 404

    assert client.post("/usage", json=good, headers=admin_headers).status_code == 200
    assert client.post("/usage", json=good, headers=admin_headers).status_code == 409                                # same SIM + day


def test_usage_list_and_delete(client, admin_headers):
    usage_id = add_usage(client, admin_headers, 1, 2, 1024)
    add_usage(client, admin_headers, 3, 2, 300)

    records = client.get("/usage?sim_id=1", headers=admin_headers).json()
    assert [r["UsageID"] for r in records] == [usage_id]
    assert records[0]["DataUsedGB"] == 1.0 and records[0]["Source"] == "Manual"
    assert records[0]["CustomerName"] == "Aditya Pawale"

    assert client.delete(f"/usage/{usage_id}", headers=admin_headers).status_code == 200
    assert client.delete(f"/usage/{usage_id}", headers=admin_headers).status_code == 404
    assert len(client.get("/usage", headers=admin_headers).json()) == 1


def test_usage_is_admin_only_and_customers_see_only_their_own(client, admin_headers, customer_headers):
    add_usage(client, admin_headers, 1, 1, 800)    # Aditya's SIM
    add_usage(client, admin_headers, 3, 1, 200)    # Neha's SIM

    assert client.get("/usage", headers=customer_headers).status_code == 403
    assert client.post("/usage/demo", headers=customer_headers).status_code == 403
    assert client.get("/churn-risk", headers=customer_headers).status_code == 403

    mine = client.get("/me/usage", headers=customer_headers).json()
    assert {s["SIMID"] for s in mine["sims"]} == {2, 3}
    assert [r["SIMID"] for r in mine["records"]] == [3]
    assert sum(d["DataGB"] for d in mine["daily"]) == round(200 / 1024, 2)


# ---------------- summary ----------------

def test_summary_compares_with_plan_and_previous_period(client, admin_headers):
    # SIM 1 is on "Smart 199" (1.5 GB). 1.5 GB used 31-60 days ago, 0.375 GB in the last 30 days.
    add_usage(client, admin_headers, 1, 40, 1536)
    add_usage(client, admin_headers, 1, 5, 384, minutes=100, sms=10)

    body = client.get("/usage/summary", headers=admin_headers).json()
    sim = next(s for s in body["sims"] if s["SIMID"] == 1)

    assert sim["DataUsedGB"] == 0.38 and sim["PrevDataGB"] == 1.5
    assert sim["DataPct"] == 25 and sim["VoicePct"] == 10 and sim["SMSPct"] == 10
    assert sim["DataChangePct"] == -75
    assert sim["LastUsageDate"] == day(5)

    assert body["totals"]["SIMsWithUsage"] == 1 and len(body["daily"]) == 30
    assert next(s for s in body["sims"] if s["SIMID"] == 2)["HasData"] is False


def test_demo_data_can_be_added_and_removed(client, admin_headers):
    manual_id = add_usage(client, admin_headers, 1, 3, 100)

    added = client.post("/usage/demo", headers=admin_headers).json()
    assert added["RecordsAdded"] > 50

    # Running it again never duplicates a SIM + day (would break the unique rule)
    assert client.post("/usage/demo", headers=admin_headers).status_code == 200

    records = client.get("/usage?days=60", headers=admin_headers).json()
    assert len({(r["SIMID"], r["UsageDate"]) for r in records}) == len(records)

    # Suspended SIM 2: no usage in the last 20 days
    assert all(r["UsageDate"] < day(19) for r in records if r["SIMID"] == 2)

    removed = client.delete("/usage/demo", headers=admin_headers).json()
    assert removed["RecordsDeleted"] == len(records) - 1

    left = client.get("/usage?days=60", headers=admin_headers).json()
    assert [r["UsageID"] for r in left] == [manual_id]


# ---------------- churn risk ----------------

def test_churn_risk_without_usage_data(client, admin_headers):
    report = client.get("/churn-risk", headers=admin_headers).json()

    assert report["usageDataAvailable"] is False
    assert report["summary"]["NotScored"] == 1           # Rahul has no SIM card

    neha = scored(report, 2)                             # suspended SIM + overdue bill + prepaid SIM never recharged
    assert {r["signal"] for r in neha["Reasons"]} == {"some_suspended", "overdue_bill", "no_recharge"}
    assert neha["Score"] == 40 and neha["Level"] == "Medium"

    aditya = scored(report, 1)                           # open High ticket + no recharge since February
    assert {r["signal"] for r in aditya["Reasons"]} == {"high_ticket", "no_recharge"}
    assert aditya["Score"] == 25 and aditya["Level"] == "Low"

    assert report["customers"][0]["CustomerID"] == 2     # highest risk first


def test_churn_risk_uses_usage_drop_and_silent_sims(client, admin_headers):
    # Neha's active SIM 3: heavy use 31-60 days ago, nothing for the last 20 days
    for days_ago in range(35, 55, 2):
        add_usage(client, admin_headers, 3, days_ago, 150)
    add_usage(client, admin_headers, 3, 20, 30)

    neha = scored(client.get("/churn-risk", headers=admin_headers).json(), 2)
    signals = {r["signal"] for r in neha["Reasons"]}

    assert {"big_usage_drop", "silent_sim"} <= signals
    # 40 (as before) + 25 (drop) + 15 (silent) + 8 (uses 2% of a 1.5 GB plan)
    assert neha["Score"] == 88 and neha["Level"] == "High"
    assert any("network quality in Mumbai" in a for a in neha["Actions"])


def test_score_is_capped_and_levels():
    assert churn_risk.level_for(60) == "High"
    assert churn_risk.level_for(59) == "Medium"
    assert churn_risk.level_for(29) == "Low"


def test_low_use_suggests_a_cheaper_plan_that_still_fits():
    plans = [
        {"PlanID": 1, "PlanName": "Big", "PlanType": "Prepaid", "MonthlyPrice": 499, "DataAllowanceGB": 50, "VoiceMinutes": 3000, "SMSCount": 100},
        {"PlanID": 2, "PlanName": "Small", "PlanType": "Prepaid", "MonthlyPrice": 149, "DataAllowanceGB": 5, "VoiceMinutes": 500, "SMSCount": 100},
        {"PlanID": 3, "PlanName": "Tiny", "PlanType": "Prepaid", "MonthlyPrice": 99, "DataAllowanceGB": 1, "VoiceMinutes": 100, "SMSCount": 50},
    ]
    customer = {"CustomerID": 9, "FirstName": "Test", "LastName": "User", "City": "Pune"}
    sim = {"SIMID": 5, "SIMNumber": "S5", "CustomerID": 9, "PlanID": 1, "Status": "Active", "ActivationDate": "2026-01-01"}
    usage = {5: {"curMB": 3 * 1024, "curMinutes": 200, "prevMB": 3 * 1024, "lastDate": date.today().isoformat(), "hasData": True}}
    recharge = [{"SIMID": 5, "RechargeDate": date.today().isoformat()}]

    result = churn_risk.score_customer(customer, [sim], {p["PlanID"]: p for p in plans}, plans, [], [], recharge, usage, date.today())

    assert [r["signal"] for r in result["Reasons"]] == ["low_utilisation"]
    assert result["Score"] == 8
    assert "Offer Small" in result["Actions"][0]          # Tiny is cheaper but too small for 3 GB


# ---------------- AI assistant ----------------

def ask(client, headers, question):
    return client.post("/ai/ask", json={"Question": question}, headers=headers).json()


def test_assistant_answers_churn_and_usage_questions(client, admin_headers, customer_headers):
    add_usage(client, admin_headers, 3, 1, 512)

    churn = ask(client, admin_headers, "which customers might leave?")
    assert churn["intent"] == "churn_risk" and "not a trained model" in churn["answer"]
    assert churn["table"]["rows"][0][0] == "Neha Kulkarni (#2)"

    assert ask(client, admin_headers, "who uses the most data")["intent"] == "data_usage"

    mine = ask(client, customer_headers, "how much data have I used")
    assert mine["intent"] == "my_usage" and "0.50 GB" in mine["answer"]

    # Customers cannot ask about other customers' churn risk
    assert ask(client, customer_headers, "churn risk")["intent"] in ("unknown", "help")
