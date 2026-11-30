"""Seed an MLflow experiment for the spend-classification demo with real (small) training runs.

Run with an interpreter that has mlflow + scikit-learn, e.g.
    .tools/mlflow-mcp/bin/python vengine/workforce/demo/mlflow_seed.py sqlite:///runs/mlflow/mlflow.db
"""

import random
import sys

import mlflow
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, f1_score
from sklearn.model_selection import train_test_split
from sklearn.naive_bayes import MultinomialNB
from sklearn.pipeline import make_pipeline
from sklearn.svm import LinearSVC

VENDORS = {
    "Travel": ["Uber", "Lyft", "Delta Air Lines", "United Airlines", "Marriott", "Hilton", "Amtrak", "Hertz", "Airbnb"],
    "Software": ["GitHub", "Atlassian", "Slack", "Figma", "JetBrains", "Notion", "Zoom", "Adobe"],
    "Cloud": ["AWS", "Amazon Web Services", "Google Cloud", "GCP", "Microsoft Azure", "DigitalOcean", "Cloudflare"],
    "Office": ["Staples", "Office Depot", "IKEA", "Amazon Business", "WeWork"],
    "Meals": ["Starbucks", "DoorDash", "Uber Eats", "Chipotle", "Sweetgreen", "Grubhub"],
}
WORDS = {
    "Travel": ["flight", "hotel", "ride", "trip", "airfare", "lodging", "car rental", "train"],
    "Software": ["subscription", "license", "seats", "annual plan", "pro plan"],
    "Cloud": ["compute", "storage", "egress", "EC2", "S3", "BigQuery", "instances", "usage"],
    "Office": ["supplies", "desk", "chairs", "printer paper", "coworking"],
    "Meals": ["lunch", "team dinner", "coffee", "catering", "breakfast"],
}


def make_data(n=1600, seed=7, noise=0.12):
    rng = random.Random(seed)
    X, y = [], []
    cats = list(VENDORS)
    for _ in range(n):
        c = rng.choice(cats)
        v = rng.choice(VENDORS[c])
        w = rng.choice(WORDS[c])
        if rng.random() < noise:  # realistic confusion: words from another category
            w = rng.choice(WORDS[rng.choice(cats)])
        X.append(f"{v} {w} #{rng.randint(1000, 9999)}")
        y.append(c)
    return X, y


def rules(x):
    s = x.lower()
    for c, vs in VENDORS.items():
        if any(v.lower() in s for v in vs[: len(vs) // 2]):  # baseline knows only half the vendors
            return c
    return "Other"


def main(uri):
    mlflow.set_tracking_uri(uri)
    mlflow.set_experiment("spend-classification")
    X, y = make_data()
    Xtr, Xte, ytr, yte = train_test_split(X, y, test_size=0.25, random_state=0, stratify=y)
    cats = sorted(set(y))

    def log(name, pred, params, tags):
        with mlflow.start_run(run_name=name):
            mlflow.log_params(params)
            mlflow.set_tags(tags)
            mlflow.log_metric("accuracy", accuracy_score(yte, pred))
            mlflow.log_metric("macro_f1", f1_score(yte, pred, average="macro", labels=cats))
            for c, f in zip(cats, f1_score(yte, pred, average=None, labels=cats)):
                mlflow.log_metric(f"f1_{c.lower()}", float(f))
            mlflow.log_metric("test_size", len(yte))

    log("rules-baseline", [rules(x) for x in Xte], {"model": "rules", "vendors_known": "half"},
        {"stage": "production", "owner": "finance-eng"})
    for name, clf, params in [
        ("tfidf-nb", MultinomialNB(alpha=0.5), {"model": "MultinomialNB", "alpha": 0.5}),
        ("tfidf-logreg", LogisticRegression(C=4.0, max_iter=2000), {"model": "LogisticRegression", "C": 4.0}),
        ("tfidf-svm", LinearSVC(C=0.5), {"model": "LinearSVC", "C": 0.5}),
    ]:
        pipe = make_pipeline(TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True), clf)
        pipe.fit(Xtr, ytr)
        log(name, pipe.predict(Xte), {**params, "features": "tfidf-1-2gram"}, {"stage": "candidate", "owner": "ml-team"})
    print("seeded experiment spend-classification at", uri)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "sqlite:///runs/mlflow/mlflow.db")
