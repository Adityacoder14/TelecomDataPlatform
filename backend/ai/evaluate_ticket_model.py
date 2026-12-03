"""
Measures how well the ticket classifier works.

Run from the backend folder:

    python -m ai.evaluate_ticket_model

Method: 5-fold stratified cross-validation. The 150 examples are split
into 5 groups; the model is trained on 4 groups and tested on the 5th,
five times, so every example is tested by a model that never saw it.

IMPORTANT for reports: these are hand-written example tickets, not real
customer tickets. The result shows how well the model separates these
examples. To measure real-world accuracy, label real tickets and add them
to ticket_examples.csv, then run this again.
"""

from sklearn.metrics import classification_report, confusion_matrix
from sklearn.model_selection import StratifiedKFold, cross_val_predict

from ai.ticket_assistant import CATEGORIES, build_model, load_examples


def main() -> None:

    texts, labels = load_examples()

    folds = StratifiedKFold(n_splits=5, shuffle=True, random_state=42)
    predicted = cross_val_predict(build_model(), texts, labels, cv=folds)

    correct = sum(p == t for p, t in zip(predicted, labels))

    print(f"Examples: {len(texts)}  ({len(set(labels))} categories)")
    print(f"Cross-validated accuracy: {correct}/{len(texts)} = {correct / len(texts):.1%}\n")

    print(classification_report(labels, predicted, labels=list(CATEGORIES), digits=2))

    print("Confusion matrix (rows = true category, columns = predicted):")
    short = [c[:8] for c in CATEGORIES]
    print(" " * 18 + " ".join(f"{s:>8}" for s in short))

    for name, row in zip(CATEGORIES, confusion_matrix(labels, predicted, labels=list(CATEGORIES))):
        print(f"{name:>17} " + " ".join(f"{n:>8}" for n in row))

    print("\nMistakes:")
    for text, true, guess in zip(texts, labels, predicted):
        if true != guess:
            print(f"  [{true} -> {guess}] {text}")


if __name__ == "__main__":
    main()
