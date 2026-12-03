"""AI features: ticket classifier, priority, reply drafts, plan recommender, question assistant."""

from ai import plan_recommender, ticket_assistant


# ---------------- ticket classifier ----------------

def test_classifier_on_clear_examples():
    cases = {
        "No signal at home and calls drop": "Network",
        "I was charged twice on my bill": "Billing",
        "Recharge money deducted but plan not activated": "Recharge",
        "Lost my phone please block my SIM": "SIM & Activation",
        "Want to upgrade to a plan with more data": "Plan Change",
    }
    for text, expected in cases.items():
        assert ticket_assistant.classify(text)["category"] == expected, text


def test_classifier_handles_typos_and_empty_text():
    assert ticket_assistant.classify("netwrok very slow internt")["category"] == "Network"
    assert ticket_assistant.classify("", "")["lowConfidence"] is True


def test_priority_rules():
    assert ticket_assistant.suggest_priority("No service at all", "", "Network")["priority"] == "High"
    assert ticket_assistant.suggest_priority("Which plan is best for me", "", "Plan Change")["priority"] == "Low"
    assert ticket_assistant.suggest_priority("Bill amount looks wrong", "", "Billing")["priority"] == "Medium"


def test_classify_endpoint_needs_login(client, admin_headers):
    assert client.post("/ai/tickets/classify", json={"Subject": "No signal"}).status_code == 401

    body = client.post("/ai/tickets/classify", json={"Subject": "No signal", "Description": "since morning"},
                       headers=admin_headers).json()
    assert body["category"] == "Network" and body["suggestedPriority"] == "High"


def test_ticket_list_includes_ai_category(client, admin_headers):
    tickets = client.get("/supporttickets", headers=admin_headers).json()
    assert all("AICategory" in t for t in tickets)


def test_ticket_assist_uses_real_customer_data(client, admin_headers):
    # Ticket 2 belongs to customer 2 (Neha), whose bill #2 has a balance of 236.00
    body = client.get("/ai/tickets/2/assist", headers=admin_headers).json()
    assert body["category"] == "Billing"
    assert "Dear Neha" in body["draftReply"]
    assert "₹236.00" in body["draftReply"]

    assert client.get("/ai/tickets/999/assist", headers=admin_headers).status_code == 404


def test_ticket_assist_is_admin_only(client, customer_headers):
    assert client.get("/ai/tickets/2/assist", headers=customer_headers).status_code == 403


# ---------------- plan recommender ----------------

PLANS = [
    {"PlanID": 1, "PlanName": "Basic", "PlanType": "Prepaid", "MonthlyPrice": 199, "DataAllowanceGB": 1.5, "VoiceMinutes": 1000, "SMSCount": 100},
    {"PlanID": 2, "PlanName": "Smart", "PlanType": "Prepaid", "MonthlyPrice": 299, "DataAllowanceGB": 2, "VoiceMinutes": 3000, "SMSCount": 100},
    {"PlanID": 3, "PlanName": "Max", "PlanType": "Postpaid", "MonthlyPrice": 599, "DataAllowanceGB": 3, "VoiceMinutes": 5000, "SMSCount": 300},
]


def test_recommender_picks_cheapest_plan_that_fits():
    best = plan_recommender.recommend(PLANS, {"DataGB": 2, "VoiceMinutes": 2000, "SMS": 50, "Budget": 400})
    assert best[0]["PlanName"] == "Smart"
    assert best[0]["MeetsAllNeeds"] and best[0]["BestValue"]


def test_recommender_respects_plan_type_and_budget():
    best = plan_recommender.recommend(PLANS, {"DataGB": 1, "PlanType": "Postpaid"})
    assert best[0]["PlanName"] == "Max"

    tight = plan_recommender.recommend(PLANS, {"DataGB": 3, "Budget": 250})
    assert any("over your budget" in w for r in tight for w in r["Warnings"])


def test_recommend_endpoint_marks_customers_current_plan(client, customer_headers):
    body = client.post("/ai/recommend-plans", json={"DataGB": 1, "VoiceMinutes": 500}, headers=customer_headers).json()
    assert body["currentPlans"] == ["Smart 199"]
    assert body["recommendations"][0]["IsCurrentPlan"] is True


# ---------------- question assistant ----------------

def ask(client, headers, question):
    return client.post("/ai/ask", json={"Question": question}, headers=headers).json()


def test_admin_questions(client, admin_headers):
    assert ask(client, admin_headers, "show me unpaid bills")["intent"] == "unpaid_bills"
    assert ask(client, admin_headers, "top 3 customers")["intent"] == "top_customers"
    assert ask(client, admin_headers, "how many customers in pune")["table"]["rows"][0][1] == "Aditya Pawale"

    summary = ask(client, admin_headers, "give me a business summary")
    assert summary["intent"] == "business_summary" and "3 customers" in summary["answer"]


def test_assistant_rejects_unknown_and_change_requests(client, admin_headers):
    assert ask(client, admin_headers, "what is the weather today")["intent"] == "unknown"
    assert ask(client, admin_headers, "delete all customers")["intent"] == "read_only"


def test_customer_questions_only_show_their_data(client, customer_headers):
    balance = ask(client, customer_headers, "how much do I owe")
    assert balance["intent"] == "my_balance" and "₹236.00" in balance["answer"]

    # Admin-only questions are not available to customers
    assert ask(client, customer_headers, "top customers")["intent"] == "unknown"

    tickets = ask(client, customer_headers, "status of my complaint")
    assert all(row[0] in ("#2", "#3") for row in tickets["table"]["rows"])
