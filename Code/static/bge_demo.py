"""LI-Match AI: skill-similarity demonstration (BGE-small and TF-IDF).

Run this from the project folder (the one that contains skillmatch.py and the
.env file), with the same Python environment you use for the app:

    python bge_demo.py

It uses the project's own skillmatch.py and the real `skill` table, so the
numbers are exactly what the matching engine would use. Nothing is written to
the database. Copy the printed output into the report; do not estimate it.

Edit PAIRS below to try other skills. Names must match the skill names in the
`skill` table exactly (case is ignored).
"""
import importlib
import os
import sys

sys.path.insert(0, os.getcwd())

# (skill the vacancy asks for, skill the student has)
PAIRS = [
    ("Python", "Pandas & NumPy"),
    ("Python", "Flask"),
    ("SQL", "PostgreSQL"),
    ("SQL", "MySQL"),
    ("JavaScript", "TypeScript"),
    ("React", "Vue.js"),
    ("Machine Learning", "Deep Learning"),
    ("Machine Learning", "Natural Language Processing"),
    ("Data Analysis", "Data Visualization"),
    ("Network Security", "Cybersecurity Fundamentals"),
    ("Python", "Graphic Design"),          # expected to be unrelated
    ("Software Testing", "Project Management"),  # expected to be unrelated
]


def load(backend):
    """Load skillmatch with one engine forced, and return the module."""
    os.environ["SKILLMATCH_BACKEND"] = backend
    os.environ.pop("SKILLMATCH_MIN", None)
    sm = importlib.import_module("skillmatch")
    sm._BACKEND = None          # forget the engine chosen earlier
    sm.clear_cache()
    return sm


def run(backend):
    sm = load(backend)
    actual = sm.backend()
    if actual != backend:
        note = sm.engine_note() or "unknown reason"
        print("  %s engine is not available here (%s)" % (backend, note))
        return None, actual, None
    cat = sm.catalogue()
    ids = {s["name"].lower(): sid for sid, s in cat.items()}
    bar = sm.min_similarity()
    out = {}
    for wanted, have in PAIRS:
        a, b = ids.get(wanted.lower()), ids.get(have.lower())
        out[(wanted, have)] = sm.similarity(a, b) if a and b else None
    return out, actual, bar


def main():
    print("LI-Match AI skill similarity demonstration")
    try:
        import sentence_transformers, torch
        print("sentence-transformers", sentence_transformers.__version__,
              "| torch", torch.__version__)
    except Exception as exc:
        print("sentence-transformers / torch not importable:", exc)

    print("\nTF-IDF engine")
    tfidf, _, tf_bar = run("tfidf")
    print("\nBGE engine (BAAI/bge-small-en-v1.5)")
    bge, _, bge_bar = run("embedding")

    print("\n%-26s %-28s %8s %8s" % ("Vacancy asks for", "Student has", "TF-IDF", "BGE"))
    print("-" * 74)
    for pair in PAIRS:
        def fmt(table, bar):
            if table is None:
                return "n/a"
            v = table[pair]
            if v is None:
                return "no skill"
            return "%.3f%s" % (v, "*" if v >= bar else "")
        print("%-26s %-28s %8s %8s" % (pair[0], pair[1], fmt(tfidf, tf_bar), fmt(bge, bge_bar)))
    print("\n* = at or above the engine's bar (TF-IDF %s, BGE %s), so the skill would count as similar."
          % (tf_bar, bge_bar))
    print("A similar skill earns: skill weight x similarity x proficiency credit.")


if __name__ == "__main__":
    main()