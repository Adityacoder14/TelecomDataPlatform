"""Business rules: customers, SIMs, plans, recharges, bills, payments, tickets, customer portal."""


def test_health_reports_database(client):
    body = client.get("/health").json()
    assert body["database"] == "connected"


def test_customer_validation_and_duplicates(client, admin_headers):
    new = {"FirstName": "Riya", "LastName": "Shah", "Phone": "9811122233", "Email": "riya@example.com", "City": "Pune"}

    assert client.post("/customers", json={**new, "Phone": "12345"}, headers=admin_headers).status_code == 400
    assert client.post("/customers", json={**new, "Email": "not-an-email"}, headers=admin_headers).status_code == 400

    assert client.post("/customers", json=new, headers=admin_headers).status_code == 200
    assert client.post("/customers", json={**new, "Email": "other@example.com"}, headers=admin_headers).status_code == 409


def test_customer_with_sim_cannot_be_deleted(client, admin_headers):
    response = client.delete("/customers/1", headers=admin_headers)
    assert response.status_code == 409
    assert "SIM" in response.json()["detail"]


def test_sim_rules(client, admin_headers):
    sim = {"SIMNumber": "SIM900", "CustomerID": 3, "PlanID": 1, "ActivationDate": "2026-10-16", "Status": "Active"}

    assert client.post("/simcards", json={**sim, "Status": "Blocked"}, headers=admin_headers).status_code == 400
    assert client.post("/simcards", json=sim, headers=admin_headers).status_code == 200
    assert client.post("/simcards", json=sim, headers=admin_headers).status_code == 409   # duplicate number

    blocked = client.delete("/simcards/1", headers=admin_headers)   # has recharges
    assert blocked.status_code == 409


def test_plan_in_use_cannot_be_deleted(client, admin_headers):
    assert client.delete("/plans/1", headers=admin_headers).status_code == 409


def test_recharge_only_for_active_sim(client, admin_headers):
    recharge = {"SIMID": 2, "RechargeDate": "2026-10-16", "Amount": 199, "PaymentMode": "UPI"}
    assert client.post("/recharges", json=recharge, headers=admin_headers).status_code == 400   # suspended
    assert client.post("/recharges", json={**recharge, "SIMID": 1, "PaymentMode": "Bitcoin"}, headers=admin_headers).status_code == 400
    assert client.post("/recharges", json={**recharge, "SIMID": 1}, headers=admin_headers).status_code == 200


def test_bill_gst_and_payment_flow(client, admin_headers):
    bill = {"CustomerID": 1, "SIMID": 1, "BillDate": "2026-10-16", "DueDate": "2026-10-31", "BaseAmount": 500, "Status": "Unpaid"}

    assert client.post("/bills", json={**bill, "SIMID": 2}, headers=admin_headers).status_code == 400       # not their SIM
    assert client.post("/bills", json={**bill, "DueDate": "2026-10-01"}, headers=admin_headers).status_code == 400

    created = client.post("/bills", json=bill, headers=admin_headers).json()
    assert created["TotalAmount"] == 590.0                # 18% GST calculated by the database

    pay = {"BillID": created["BillID"], "PaymentDate": "2026-10-16", "Amount": 200, "PaymentMode": "Card"}
    first = client.post("/payments", json=pay, headers=admin_headers).json()
    assert first["Balance"] == 390.0 and first["BillStatus"] == "Unpaid"

    too_much = client.post("/payments", json={**pay, "Amount": 1000}, headers=admin_headers)
    assert too_much.status_code == 400

    final = client.post("/payments", json={**pay, "Amount": 390}, headers=admin_headers).json()
    assert final["BillStatus"] == "Paid"


def test_dashboard_numbers(client, admin_headers):
    summary = client.get("/dashboard/summary", headers=admin_headers).json()
    assert summary["TotalCustomers"] == 3
    assert summary["ActiveSIMCards"] == 2
    assert summary["OpenSupportTickets"] == 2          # Open + In Progress
    assert summary["OutstandingAmount"] == 236.0


def test_customer_sees_only_own_records(client, customer_headers):
    sims = client.get("/me/simcards", headers=customer_headers).json()
    assert {s["SIMID"] for s in sims} == {2, 3}

    bills = client.get("/me/bills", headers=customer_headers).json()
    assert {b["CustomerID"] for b in bills} == {2}

    tickets = client.get("/me/supporttickets", headers=customer_headers).json()
    assert len(tickets) == 2

    profile = client.get("/me/profile", headers=customer_headers).json()
    assert profile["FirstName"] == "Neha"


def test_customer_cannot_touch_other_customers_records(client, customer_headers):
    other_sim = client.post("/me/recharges", json={"SIMID": 1, "Amount": 199, "PaymentMode": "UPI"}, headers=customer_headers)
    assert other_sim.status_code == 404

    other_bill = client.post("/me/payments", json={"BillID": 1, "Amount": 10, "PaymentMode": "UPI"}, headers=customer_headers)
    assert other_bill.status_code == 404


def test_customer_recharges_pays_and_opens_ticket(client, customer_headers):
    recharge = client.post("/me/recharges", json={"SIMID": 3, "Amount": 199, "PaymentMode": "UPI"}, headers=customer_headers)
    assert recharge.status_code == 200

    payment = client.post("/me/payments", json={"BillID": 2, "Amount": 236, "PaymentMode": "UPI"}, headers=customer_headers)
    assert payment.status_code == 200 and payment.json()["BillStatus"] == "Paid"

    ticket = client.post("/me/supporttickets", json={"Subject": "Slow data", "Description": "Since Monday", "Priority": "High"},
                         headers=customer_headers)
    assert ticket.status_code == 200

    newest = client.get("/me/supporttickets", headers=customer_headers).json()[0]
    assert newest["Subject"] == "Slow data" and newest["Status"] == "Open" and newest["CustomerID"] == 2


def test_admin_cannot_use_customer_portal(client, admin_headers):
    assert client.get("/me/bills", headers=admin_headers).status_code == 403
