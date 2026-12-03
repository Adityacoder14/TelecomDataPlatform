"""
AI SUPPORT-TICKET ASSISTANT
===========================

1. CATEGORY  - a small machine-learning model reads the ticket's subject
               and description and predicts one of 6 categories.
2. PRIORITY  - clear, explainable rules suggest Low / Medium / High.
3. REPLY     - a draft answer for the support agent, filled in with the
               customer's REAL data from the database (bills, SIMs, plans).
               An agent should always read and edit it before sending.

The model
---------
- Text -> numbers with TF-IDF (word pairs + character pieces, so small
  typos like "netwrok" still work).
- Numbers -> category with Logistic Regression.
- Trained on ai/ticket_examples.csv: 150 hand-written example tickets
  (25 per category). These are EXAMPLES, not real customer tickets,
  so the accuracy printed by evaluate_ticket_model.py only shows how
  well the model separates these examples. Real-world accuracy can only
  be measured after real tickets have been labelled.

Training takes well under a second, so the model is trained once when it
is first needed and then kept in memory.
"""

import csv
import re
from functools import lru_cache
from pathlib import Path

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import FeatureUnion, Pipeline


EXAMPLES_FILE = Path(__file__).with_name("ticket_examples.csv")

CATEGORIES = (
    "Network",
    "Billing",
    "Recharge",
    "SIM & Activation",
    "Plan Change",
    "Account & Other",
)

# Below this confidence the assistant says it is unsure
LOW_CONFIDENCE = 0.40


# ============================================================
# TRAINING DATA AND MODEL
# ============================================================

def load_examples() -> tuple[list[str], list[str]]:

    texts, labels = [], []

    with EXAMPLES_FILE.open(encoding="utf-8", newline="") as file:
        for row in csv.DictReader(file):
            texts.append(row["text"])
            labels.append(row["category"])

    return texts, labels


def build_model() -> Pipeline:
    """An untrained model. Also used by the evaluation script."""

    features = FeatureUnion([
        # whole words and word pairs: "no signal", "charged twice"
        ("words", TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True, min_df=1)),
        # 3-5 letter pieces: copes with typos and word endings
        ("chars", TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), sublinear_tf=True, min_df=1)),
    ])

    return Pipeline([
        ("features", features),
        ("classifier", LogisticRegression(max_iter=2000, C=5.0)),
    ])


@lru_cache(maxsize=1)
def trained_model() -> Pipeline:

    texts, labels = load_examples()
    model = build_model()
    model.fit(texts, labels)
    return model


def ticket_text(subject: str, description: str) -> str:
    return f"{subject or ''}. {description or ''}".strip(" .")


# ============================================================
# 1. CATEGORY
# ============================================================

def classify(subject: str, description: str = "") -> dict:
    """
    Returns e.g.
    {"category": "Billing", "confidence": 0.82,
     "alternatives": [{"category": "Recharge", "confidence": 0.09}, ...],
     "lowConfidence": False}
    """

    text = ticket_text(subject, description)

    if not text:
        return {"category": "Account & Other", "confidence": 0.0, "alternatives": [], "lowConfidence": True}

    model = trained_model()
    probabilities = model.predict_proba([text])[0]

    ranked = sorted(zip(model.classes_, probabilities), key=lambda pair: pair[1], reverse=True)
    best_category, best_probability = ranked[0]

    return {
        "category": str(best_category),
        "confidence": round(float(best_probability), 2),
        "alternatives": [
            {"category": str(category), "confidence": round(float(probability), 2)}
            for category, probability in ranked[1:3]
        ],
        "lowConfidence": float(best_probability) < LOW_CONFIDENCE,
    }


# ============================================================
# 2. PRIORITY (rules, so every suggestion can be explained)
# ============================================================

HIGH_PRIORITY_PHRASES = [
    "no network", "no signal", "no service", "not working", "outage", "emergency",
    "urgent", "immediately", "stolen", "lost my phone", "block my sim", "fraud",
    "charged twice", "double", "debited", "deducted", "money gone", "cannot make",
    "unable to make", "emergency calls only", "completely", "suspended",
]

LOW_PRIORITY_PHRASES = [
    "suggest", "recommend", "which plan", "enquiry", "inquiry", "how do i", "how to",
    "information", "feedback", "thank you", "compare", "timings", "know my",
]


def suggest_priority(subject: str, description: str, category: str) -> dict:

    text = ticket_text(subject, description).lower()

    for phrase in HIGH_PRIORITY_PHRASES:
        if phrase in text:
            return {
                "priority": "High",
                "reason": f'Mentions "{phrase}" — the customer may be without service or has lost money.'
            }

    for phrase in LOW_PRIORITY_PHRASES:
        if phrase in text:
            return {
                "priority": "Low",
                "reason": f'Looks like a question or request ("{phrase}"), not a fault.'
            }

    if category in ("Billing", "Recharge", "SIM & Activation", "Network"):
        return {"priority": "Medium", "reason": f"{category} problems affect the customer's service or money."}

    return {"priority": "Low", "reason": "General request with no sign of a service outage."}


# ============================================================
# 3. REPLY DRAFT (uses verified database data only)
# ============================================================

def _money(value) -> str:
    return f"₹{float(value or 0):,.2f}"


def draft_reply(ticket: dict, category: str, context: dict) -> str:
    """
    ticket  : the ticket (Subject, CustomerName, ...)
    context : the customer's own data from the database:
              {"sims": [...], "bills": [...], "recharges": [...], "plans": [...]}
    """

    name = (ticket.get("CustomerName") or "Customer").split(" ")[0]
    sims = context.get("sims", [])
    bills = context.get("bills", [])
    recharges = context.get("recharges", [])
    plans = context.get("plans", [])

    greeting = f"Dear {name},\n\nThank you for contacting us about \"{ticket.get('Subject', 'your request')}\"."
    sign_off = "\n\nRegards,\nCustomer Support Team"

    sim_lines = "\n".join(
        f"  • {s.get('SIMNumber')}: {s.get('Status')} — plan {s.get('PlanName') or '#' + str(s.get('PlanID'))}"
        for s in sims
    ) or "  • (no SIM cards found on your account)"

    if category == "Network":
        body = (
            "\n\nWe are sorry for the trouble with your network. Our records show these SIM cards on your account:\n"
            f"{sim_lines}\n\n"
            "While we check the network in your area, please try:\n"
            "  1. Restart your phone.\n"
            "  2. Turn Airplane mode on for 10 seconds, then off.\n"
            "  3. Make sure Mobile Data and VoLTE are switched on.\n\n"
            "Please reply with your area / PIN code and the time the problem started, "
            "so our network team can investigate."
        )

    elif category == "Billing":
        open_bills = [b for b in bills if b.get("Status") != "Paid"]
        latest = bills[0] if bills else None

        if latest:
            body = (
                f"\n\nHere is your latest bill (#{latest['BillID']}, dated {latest['BillDate']}):\n"
                f"  • Base amount: {_money(latest['BaseAmount'])}\n"
                f"  • GST (18%): {_money(latest['GSTAmount'])}\n"
                f"  • Total: {_money(latest['TotalAmount'])}\n"
                f"  • Paid so far: {_money(latest.get('PaidAmount'))}\n"
                f"  • Balance: {_money(latest.get('Balance'))} (status: {latest['Status']}, due {latest['DueDate']})\n"
            )
            if open_bills:
                total_due = sum(float(b.get("Balance") or 0) for b in open_bills)
                body += f"\nIn total, {_money(total_due)} is currently due across {len(open_bills)} bill(s)."
            else:
                body += "\nAll your bills are fully paid."
            body += (
                "\n\nIf you believe a charge is wrong or a payment is missing, please reply with the "
                "payment date and transaction ID and we will check it right away."
            )
        else:
            body = "\n\nWe could not find any bills on your account. Please share the bill number you are asking about."

    elif category == "Recharge":
        last = recharges[0] if recharges else None
        body = "\n\n"
        if last:
            body += (
                f"Our records show your most recent recharge: {_money(last['Amount'])} on {last['RechargeDate']} "
                f"for SIM {last.get('SIMNumber') or last.get('SIMID')} via {last['PaymentMode']}.\n\n"
            )
        else:
            body += "We could not find a recent recharge on your account.\n\n"
        body += (
            f"Your SIM cards:\n{sim_lines}\n\n"
            "If money was deducted but the recharge is not showing, please reply with the transaction ID, "
            "date and amount. Failed payments are normally reversed by the bank within 5–7 working days."
        )

    elif category == "SIM & Activation":
        body = (
            f"\n\nThese are the SIM cards on your account and their current status:\n{sim_lines}\n\n"
            "For your security, SIM replacement, blocking and reactivation need identity verification. "
            "Please visit your nearest store with a valid photo ID, or reply here and we will guide you. "
            "If your phone was lost or stolen, we can block the SIM immediately — just confirm the number."
        )

    elif category == "Plan Change":
        current = ", ".join(sorted({s.get("PlanName") for s in sims if s.get("PlanName")})) or "no active plan"
        options = "\n".join(
            f"  • {p['PlanName']} ({p['PlanType']}) — {_money(p['MonthlyPrice'])}/month, "
            f"{p['DataAllowanceGB']} GB data, {p['VoiceMinutes']} minutes, {p['SMSCount']} SMS"
            for p in plans[:3]
        )
        body = (
            f"\n\nYou are currently on: {current}.\n"
            + (f"Plans you may like:\n{options}\n\n" if options else "\n")
            + "You can also use the Plan Recommender in your account to compare plans for your usage. "
            "Reply with the plan you would like and we will switch it for you."
        )

    else:
        body = (
            "\n\nWe have received your request and a member of our team will look into it. "
            "If it concerns your personal details, please be ready to verify your identity."
        )

    return greeting + body + sign_off


# ============================================================
# Words used to help check a classification (shown in the UI)
# ============================================================

def key_words(subject: str, description: str, category: str, limit: int = 5) -> list[str]:
    """The words in this ticket that pushed the model most towards its category."""

    model = trained_model()
    word_vectorizer = model.named_steps["features"].transformer_list[0][1]
    classifier = model.named_steps["classifier"]

    class_index = list(classifier.classes_).index(category)
    vocabulary = word_vectorizer.vocabulary_
    word_count = len(vocabulary)
    weights = classifier.coef_[class_index][:word_count]

    tokens = re.findall(r"\b\w\w+\b", ticket_text(subject, description).lower())
    candidates = set(tokens) | {f"{a} {b}" for a, b in zip(tokens, tokens[1:])}

    scored = [(term, weights[vocabulary[term]]) for term in candidates if term in vocabulary]
    scored = [pair for pair in scored if pair[1] > 0]
    scored.sort(key=lambda pair: pair[1], reverse=True)

    return [term for term, _ in scored[:limit]]
