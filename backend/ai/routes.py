"""
AI API ENDPOINTS
================

  GET  /ai/status                 is AI available? (logged in)
  POST /ai/tickets/classify       category + suggested priority for any text (logged in)
  GET  /ai/tickets/{id}/assist    category, priority and a drafted reply (admin)
  POST /ai/recommend-plans        rank plans for a customer's needs (logged in)
  POST /ai/ask                    answer a question (admin: business, customer: own account)

If scikit-learn is not installed, the rest of the API still works and
these endpoints explain how to install it.
"""

import logging

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ai import plan_recommender            # plain Python, always available
from auth import get_current_user, require_admin

logger = logging.getLogger("telecom_api.ai")

# The ticket model and the question assistant need scikit-learn
try:
    import sklearn  # noqa: F401
    AI_ERROR = None
except ImportError as exc:
    AI_ERROR = str(exc)
    logger.warning("AI features are off: %s. Run: python -m pip install -r requirements.txt", exc)


def ai_available() -> bool:
    return AI_ERROR is None


def require_ai() -> None:
    if not ai_available():
        raise HTTPException(
            status_code=503,
            detail="AI features need scikit-learn. In the backend folder run "
                   "'python -m pip install -r requirements.txt', then restart the server."
        )


def _ticket_ai():
    """The ticket assistant module (only imported when scikit-learn is installed)."""
    require_ai()
    from ai import ticket_assistant
    return ticket_assistant


def _question_ai():
    """The question assistant module (only imported when scikit-learn is installed)."""
    require_ai()
    from ai import assistant
    return assistant


def warm_up() -> None:
    """Trains the ticket model once at startup so the first request is fast."""
    if ai_available():
        _ticket_ai().trained_model()


def ai_category(subject: str, description: str):
    """Category for the ticket list. Returns None when AI is not available."""

    if not ai_available():
        return None

    try:
        return _ticket_ai().classify(subject, description)["category"]
    except Exception:                            # never break the ticket list because of AI
        logger.exception("Ticket classification failed")
        return None


# ============================================================
# REQUEST MODELS
# ============================================================

class TicketText(BaseModel):
    Subject: str = ""
    Description: str = ""


class PlanNeeds(BaseModel):
    DataGB: float = Field(0, ge=0, le=10000)
    VoiceMinutes: float = Field(0, ge=0, le=100000)
    SMS: float = Field(0, ge=0, le=100000)
    Budget: float | None = Field(None, ge=0)
    PlanType: str | None = None


class Question(BaseModel):
    Question: str = Field("", max_length=300)


# ============================================================
# ROUTER
# ------------------------------------------------------------
# main.py passes in its data functions (get_bills, ...), so this
# file never runs its own SQL.
# ============================================================

def build_router(api: dict) -> APIRouter:

    router = APIRouter(prefix="/ai", tags=["AI"])

    def mine(records: list, customer_id: int) -> list:
        return [r for r in records if r.get("CustomerID") == customer_id]

    def customer_context(customer_id: int) -> dict:
        return {
            "sims": mine(api["get_simcards"](), customer_id),
            "bills": mine(api["get_bills"](), customer_id),
            "recharges": mine(api["get_recharges"](), customer_id),
        }

    # ---------------- status ----------------

    @router.get("/status")
    def ai_status(user: dict = Depends(get_current_user)):

        if not ai_available():
            return {"available": False, "message": "Run 'python -m pip install -r requirements.txt' in the backend folder, then restart the server."}

        ticket_assistant = _ticket_ai()
        assistant = _question_ai()
        texts, _ = ticket_assistant.load_examples()

        return {
            "available": True,
            "ticketModel": {
                "type": "TF-IDF + Logistic Regression",
                "trainingExamples": len(texts),
                "categories": list(ticket_assistant.CATEGORIES),
            },
            "suggestions": assistant.ADMIN_SUGGESTIONS if user["Role"] == "Admin" else assistant.CUSTOMER_SUGGESTIONS,
        }

    # ---------------- tickets ----------------

    @router.post("/tickets/classify")
    def classify_ticket(ticket: TicketText, user: dict = Depends(get_current_user)):

        ticket_assistant = _ticket_ai()

        classification = ticket_assistant.classify(ticket.Subject, ticket.Description)
        priority = ticket_assistant.suggest_priority(ticket.Subject, ticket.Description, classification["category"])

        return {**classification, "suggestedPriority": priority["priority"], "priorityReason": priority["reason"]}

    @router.get("/tickets/{ticket_id}/assist", dependencies=[Depends(require_admin)])
    def assist_ticket(ticket_id: int):

        ticket_assistant = _ticket_ai()

        ticket = next((t for t in api["get_support_tickets"]() if t["TicketID"] == ticket_id), None)

        if ticket is None:
            raise HTTPException(status_code=404, detail="Support ticket not found")

        classification = ticket_assistant.classify(ticket["Subject"], ticket["Description"])
        category = classification["category"]
        priority = ticket_assistant.suggest_priority(ticket["Subject"], ticket["Description"], category)

        context = customer_context(ticket["CustomerID"])

        # For plan questions: suggest plans the customer is not already on, cheapest first
        current_plan_ids = {s["PlanID"] for s in context["sims"]}
        context["plans"] = sorted(
            (p for p in api["get_plans"]() if p["PlanID"] not in current_plan_ids),
            key=lambda p: p["MonthlyPrice"]
        )

        return {
            "TicketID": ticket_id,
            "Subject": ticket["Subject"],
            "CustomerName": ticket.get("CustomerName"),
            "CurrentPriority": ticket["Priority"],
            **classification,
            "keyWords": ticket_assistant.key_words(ticket["Subject"], ticket["Description"], category),
            "suggestedPriority": priority["priority"],
            "priorityReason": priority["reason"],
            "draftReply": ticket_assistant.draft_reply(ticket, category, context),
        }

    # ---------------- plans ----------------

    @router.post("/recommend-plans")
    def recommend_plans(needs: PlanNeeds, user: dict = Depends(get_current_user)):

        if needs.PlanType not in (None, "", "Prepaid", "Postpaid"):
            raise HTTPException(status_code=400, detail="Plan type must be Prepaid or Postpaid")

        plans = api["get_plans"]()
        current_ids = set()

        if user["Role"] == "Customer" and user["CustomerID"] is not None:
            current_ids = {s["PlanID"] for s in mine(api["get_simcards"](), user["CustomerID"])}

        return {
            "recommendations": plan_recommender.recommend(plans, needs.model_dump(), current_ids),
            "currentPlans": [p["PlanName"] for p in plans if p["PlanID"] in current_ids],
        }

    # ---------------- questions ----------------

    @router.post("/ask")
    def ask(question: Question, user: dict = Depends(get_current_user)):

        assistant = _question_ai()

        if user["Role"] == "Admin":
            data = {
                "summary": api["dashboard_summary"],
                "customers": api["get_customers"],
                "sims": api["get_simcards"],
                "plans": api["get_plans"],
                "recharges": api["get_recharges"],
                "bills": api["get_bills"],
                "payments": api["get_payments"],
                "tickets": api["get_support_tickets"],
                "churn": api["churn_report"],
                "usage": api["usage_summary"],
            }
        else:
            cid = user["CustomerID"]
            if cid is None:
                raise HTTPException(status_code=403, detail="This account is not linked to a customer")

            # A customer's assistant only ever sees that customer's records
            data = {
                "sims": lambda: mine(api["get_simcards"](), cid),
                "plans": api["get_plans"],
                "recharges": lambda: mine(api["get_recharges"](), cid),
                "bills": lambda: mine(api["get_bills"](), cid),
                "payments": lambda: mine(api["get_payments"](), cid),
                "tickets": lambda: mine(api["get_support_tickets"](), cid),
                "usage": lambda: {"sims": mine(api["usage_summary"]()["sims"], cid)},
            }

        return assistant.answer(question.Question, user["Role"], data)

    return router
