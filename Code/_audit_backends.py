"""Compare the two skill-similarity engines on the same skill pairs.

Run twice, once per engine:

    py _audit_backends.py
    SKILLMATCH_BACKEND=tfidf py _audit_backends.py

It prints which engine actually answers, the installed packages, the threshold
and the similarity of pairs that tell the engines apart.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import skillmatch

print("SKILLMATCH_BACKEND env:", os.environ.get("SKILLMATCH_BACKEND"))

for package in ("sentence_transformers", "torch"):
    try:
        module = __import__(package)
        print("%s: %s" % (package, getattr(module, "__version__", "installed")))
    except Exception as exc:
        print("%s: NOT USABLE (%s: %s)" % (package, type(exc).__name__, exc))

print("engine in use:", skillmatch.backend())
print("engine note:", skillmatch.engine_note())
print("model:", skillmatch.MODEL_NAME)
print("threshold:", skillmatch.min_similarity())

cat = skillmatch.catalogue()
ids = {entry["name"]: skill_id for skill_id, entry in cat.items()}
print("catalogue skills:", len(cat))

PAIRS = [
    ("Java", "Kotlin"),              # no shared word at all
    ("Laravel", "Django"),           # different frameworks, same job
    ("React", "Vue.js"),             # front-end frameworks
    ("Python", "Cooking"),           # should be far apart
    ("SQL", "PostgreSQL"),           # same family
]

print("\n%-28s %8s  %s" % ("pair", "score", "counts as a match"))
for left, right in PAIRS:
    if left not in ids or right not in ids:
        print("%-28s %8s  (skill missing from the catalogue)" % ("%s / %s" % (left, right), "-"))
        continue
    value = skillmatch.similarity(ids[left], ids[right])
    print("%-28s %8.3f  %s" % ("%s / %s" % (left, right), value,
                               "yes" if value >= skillmatch.min_similarity() else "no"))

print("\nclosest catalogue skills to 'React':")
react_id = ids.get("React")
scored = []
for skill_id, entry in cat.items():
    if skill_id == react_id:
        continue
    scored.append((skillmatch.similarity(react_id, skill_id), entry["name"]))
for value, name in sorted(scored, reverse=True)[:5]:
    print("  %-30s %.3f" % (name, value))
